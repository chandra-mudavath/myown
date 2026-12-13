"""Static file locations, and the asset() template helper that adds a cache-busting version.

Each module serves its own static/ folder. asset("admin", "css/admin.css") returns
"/static/admin/css/admin.css?v=<hash of the file>", so the URL changes whenever the file
does and nobody has to bump ?v= by hand.
"""
import hashlib
import json
from pathlib import Path

from markupsafe import Markup, escape

# (module, url prefix, directory). Order matters when mounting: the shared /static mount
# must come last or it would swallow the module paths.
STATIC_MOUNTS = [
    ("public", "/static/public", "app/public/static"),
    ("client", "/static/client", "app/modules/client/static"),
    ("staff", "/static/staff", "app/modules/staff/static"),
    ("admin", "/static/admin", "app/modules/admin/static"),
    ("hr", "/static/hr", "app/modules/hr/static"),
    ("platform", "/static", "app/platform/static"),
]
_LOCATIONS = {module: (prefix, Path(directory)) for module, prefix, directory in STATIC_MOUNTS}
_versions: dict[Path, tuple[float, str]] = {}


def mount_name(module: str) -> str:
    """Route name of a module's static mount, for url_for ("static" for the shared one)."""
    return "static" if module == "platform" else f"{module}_static"


def _version(file: Path) -> str:
    mtime = file.stat().st_mtime
    cached = _versions.get(file)
    if cached and cached[0] == mtime:
        return cached[1]
    digest = hashlib.md5(file.read_bytes()).hexdigest()[:8]
    _versions[file] = (mtime, digest)
    return digest


def asset(module: str, path: str) -> str:
    """URL of a static file in a module's static/ folder, with a content-hash version."""
    prefix, directory = _LOCATIONS[module]
    path = path.lstrip("/")
    return f"{prefix}/{path}?v={_version(directory / path)}"


# ── Responsive images (Dec 2026: production photos were 3 to 17 MB) ──
# scripts/optimize_images.py shrinks the photos and writes WebP copies (full size + 800px for phones) and their sizes
# to app/public/static/img/responsive.json. picture() turns that into a <picture> tag: browsers that read WebP take the
# smallest copy that fits, others take the JPG/PNG. width/height stop the page jumping while images load.
_MANIFEST = Path("app/public/static/img/responsive.json")
_manifest_cache: tuple[float, dict] | None = None


def _manifest() -> dict:
    global _manifest_cache
    try:
        mtime = _MANIFEST.stat().st_mtime
    except OSError:
        return {}
    if not _manifest_cache or _manifest_cache[0] != mtime:
        _manifest_cache = (mtime, json.loads(_MANIFEST.read_text(encoding="utf-8")))
    return _manifest_cache[1]


def picture(module: str, path: str, alt: str = "", *, sizes: str = "100vw", lazy: bool = True,
            priority: bool = False, cls: str = "") -> Markup:
    """<picture> for a photo in a module's static folder. lazy: load when scrolled near (below the fold);
    priority: the page's main image, fetched first. Falls back to a plain <img> for images not in the manifest."""
    path = path.lstrip("/")
    info = _manifest().get(path)
    attrs = [f'src="{asset(module, path)}"', f'alt="{escape(alt)}"', 'decoding="async"']
    if cls:
        attrs.append(f'class="{escape(cls)}"')
    if info:
        attrs.append(f'width="{info["width"]}" height="{info["height"]}"')
    if priority:
        attrs.append('fetchpriority="high"')
    elif lazy:
        attrs.append('loading="lazy"')
    img = f"<img {' '.join(attrs)} />"
    if not info or not info.get("webp"):
        return Markup(img)
    folder = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
    srcset = ", ".join(f"{asset(module, folder + name)} {w}w" for name, w in info["webp"])
    return Markup(f'<picture><source type="image/webp" srcset="{srcset}" sizes="{escape(sizes)}" />{img}</picture>')
