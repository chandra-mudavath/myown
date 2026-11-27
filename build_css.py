"""Build app/platform/static/css/tailwind.css with the Tailwind v3 standalone CLI (FIX-29: no more play CDN).

    python build_css.py            # build (minified)
    python build_css.py --watch    # rebuild while editing templates

The CLI (one file, no Node.js) is downloaded to ../tools the first time. Run this before deploying whenever
templates or JS change, and commit the built tailwind.css.
"""
import platform
import subprocess
import sys
import urllib.request
from pathlib import Path

VERSION = "v3.4.17"
ROOT = Path(__file__).resolve().parent
TOOLS = ROOT.parent / "tools"
ASSETS = {("Windows", "AMD64"): "tailwindcss-windows-x64.exe", ("Linux", "x86_64"): "tailwindcss-linux-x64",
          ("Linux", "aarch64"): "tailwindcss-linux-arm64", ("Darwin", "arm64"): "tailwindcss-macos-arm64",
          ("Darwin", "x86_64"): "tailwindcss-macos-x64"}


def cli() -> Path:
    asset = ASSETS.get((platform.system(), platform.machine()))
    if not asset:
        sys.exit(f"No Tailwind CLI for {platform.system()} {platform.machine()}; download one from the Tailwind releases page.")
    path = TOOLS / ("tailwindcss.exe" if asset.endswith(".exe") else "tailwindcss")
    if not path.exists():
        TOOLS.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/tailwindlabs/tailwindcss/releases/download/{VERSION}/{asset}"
        print(f"Downloading {url}")
        urllib.request.urlretrieve(url, path)
        path.chmod(0o755)
    return path


def main() -> None:
    cmd = [str(cli()), "-c", str(ROOT / "tailwind.config.js"),
           "-i", str(ROOT / "app/platform/static/css/src/tailwind.input.css"),
           "-o", str(ROOT / "app/platform/static/css/tailwind.css"), "--minify"]
    if "--watch" in sys.argv:
        cmd.append("--watch")
    sys.exit(subprocess.call(cmd, cwd=ROOT))


if __name__ == "__main__":
    main()
