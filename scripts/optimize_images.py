"""Shrink the website's photos so pages load fast (Dec 2026: production images were 3 to 17 MB each).

For each image listed in TARGETS:
  - the original is copied once to image_originals/<same path> (outside static/, so it is never served or deployed);
  - the file is resized to at most its max width and re-saved in place (same name and format, so every
    template and CSS reference keeps working; asset() gives it a new ?v= hash);
  - a WebP copy (<name>.webp) and, for wide photos, a phone-size copy (<name>-800.webp) are written next to it;
  - sizes and copies are recorded in app/public/static/img/responsive.json, which picture() in app/core/assets.py reads.

Run from the repo root (needs Pillow, which the app itself does not):
    python scripts/optimize_images.py            # optimise
    python scripts/optimize_images.py --restore  # put every original back
Running it again starts from the saved originals, so quality never degrades over repeated runs.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
BACKUP = ROOT / "image_originals"
MANIFEST = ROOT / "app/public/static/img/responsive.json"
JPEG_QUALITY = 82   # visually the same as the original on screen
WEBP_QUALITY = 80
PHONE_WIDTH = 800

# path (from the repo root) -> max width in pixels (about 2x the largest size it is shown at)
TARGETS = {
    # Home
    "app/public/static/img/landing_coin.jpg": 1600,
    "app/public/static/img/team-operations.jpg": 800,
    "app/public/static/img/team-preparer.jpg": 800,
    "app/public/static/img/team-compliance.jpg": 800,
    "app/public/static/img/team-client-service.jpg": 800,
    # Header logo (shown at most 220 x 68)
    "app/public/static/img/logos/CovrentTaxLogo3.png": 660,
    # About
    "app/public/static/img/aboutus/whoweare.jpg": 1600,
    "app/public/static/img/aboutus/taxhelp.jpg": 1600,
    "app/public/static/img/aboutus/CEO.jpg": 1200,
    "app/public/static/img/aboutus/CFO.jpg": 1200,
    # Services
    "app/public/static/img/Services/individual_tax.jpg": 1200,
    "app/public/static/img/Services/business_tax.jpg": 1200,
    "app/public/static/img/Services/tax_planning.jpg": 1200,
    "app/public/static/img/Services/internation_non_resident1.jpg": 1200,
    "app/public/static/img/Services/irs_amendment.jpg": 1200,
    "app/public/static/img/Services/itin_preparation.jpg": 1200,
    "app/public/static/img/Services/extensions_filing_v2.jpg": 1200,
    "app/public/static/img/Services/advanced_tax_planning.jpg": 1200,
    "app/public/static/img/Services/fbar_fatca.jpg": 1200,
    "app/public/static/img/landing3.jpg": 1200,
    # Refer & Earn
    "app/public/static/img/refer/hero-friends.jpg": 1400,
    "app/public/static/img/refer/refer-family.jpg": 800,
    "app/public/static/img/refer/refer-business.jpg": 800,
    "app/public/static/img/refer/refer-student.jpg": 800,
    "app/public/static/img/refer/refer-itin.jpg": 800,
    "app/public/static/img/refer/referral-desk.jpg": 900,
    "app/public/static/img/refer/cta-celebrate.jpg": 1600,   # CSS background
    # Sign-in / sign-up background (CSS)
    "app/platform/static/img/auth/auth-bg.jpg": 1920,
}


def _save_bytes(img: Image.Image, fmt: str, icc: bytes | None) -> bytes:
    out = io.BytesIO()
    if fmt == "JPEG":
        img.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True,
                                subsampling="4:2:0", icc_profile=icc)
    elif fmt == "PNG":
        img.save(out, "PNG", optimize=True)
    else:  # WEBP
        img.save(out, "WEBP", quality=WEBP_QUALITY, method=6, icc_profile=icc)
    return out.getvalue()


def _resized(img: Image.Image, width: int) -> Image.Image:
    if img.width <= width:
        return img
    return img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)


def optimise() -> None:
    manifest: dict[str, dict] = {}
    before = after = 0
    for rel, max_w in TARGETS.items():
        path, backup = ROOT / rel, BACKUP / rel
        if not backup.exists():
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
        src = Image.open(backup)
        icc = src.info.get("icc_profile")
        src = ImageOps.exif_transpose(src)  # keep photos the right way up once the EXIF data is gone
        fmt = "PNG" if path.suffix.lower() == ".png" else "JPEG"
        main = _resized(src, max_w)
        data = _save_bytes(main, fmt, icc)
        original = backup.read_bytes()
        if len(data) >= len(original) and main.size == src.size:
            data = original  # already small: keep it as it was
        path.write_bytes(data)
        before += len(original)
        after += len(data)

        # WebP copies for <picture> (the web path is what asset() takes)
        web = rel.split("/static/", 1)[1]
        module = "platform" if rel.startswith("app/platform/") else "public"
        entry = {"module": module, "width": main.width, "height": main.height, "webp": []}
        widths = sorted({main.width, *([PHONE_WIDTH] if main.width > PHONE_WIDTH + 200 else [])})
        for w in widths:
            name = path.with_suffix(".webp") if w == main.width else path.with_name(f"{path.stem}-{w}.webp")
            name.write_bytes(_save_bytes(_resized(main, w), "WEBP", icc))
            entry["webp"].append([name.name, w])  # file name, next to the image
        manifest[web] = entry
        print(f"{len(original) // 1024:>7} KB -> {len(data) // 1024:>5} KB  {main.width}x{main.height}  {rel}")
    MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    print(f"\nTotal {before / 1048576:.1f} MB -> {after / 1048576:.1f} MB (WebP copies are smaller still). Manifest: {MANIFEST.relative_to(ROOT)}")


def restore() -> None:
    for rel in TARGETS:
        backup = BACKUP / rel
        if backup.exists():
            shutil.copy2(backup, ROOT / rel)
            stem = (ROOT / rel).with_suffix("")
            for webp in (stem.with_suffix(".webp"), stem.with_name(f"{stem.name}-{PHONE_WIDTH}.webp")):
                webp.unlink(missing_ok=True)
    MANIFEST.unlink(missing_ok=True)
    print("Originals restored; WebP copies and the manifest removed.")


if __name__ == "__main__":
    restore() if "--restore" in sys.argv else optimise()
