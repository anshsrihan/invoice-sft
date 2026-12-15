"""Assemble the double-clickable macOS Invoice Studio.app bundle."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
from pathlib import Path

from make_icon import build_icns


def build_app_bundle() -> Path:
    launcher_dir = Path(__file__).resolve().parent
    app_dir = launcher_dir / "Invoice Studio.app"
    contents_dir = app_dir / "Contents"
    macos_dir = contents_dir / "MacOS"
    resources_dir = contents_dir / "Resources"

    if app_dir.exists():
        shutil.rmtree(app_dir)

    macos_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)

    icns_path = build_icns(launcher_dir / "InvoiceStudio.icns")
    shutil.copy2(icns_path, resources_dir / "InvoiceStudio.icns")
    shutil.copy2(launcher_dir / "launcher.py", resources_dir / "launcher.py")
    shutil.copy2(launcher_dir / "applet.py", resources_dir / "applet.py")
    config_src = launcher_dir / "config.json"
    if not config_src.exists():
        config_src = launcher_dir / "config.example.json"
    shutil.copy2(config_src, resources_dir / "config.json")

    cfg = json.loads(config_src.read_text(encoding="utf-8"))
    python_exe = cfg.get("python_executable", "/usr/bin/python3")

    executable = macos_dir / "InvoiceStudio"
    executable.write_text(
        "#!/bin/bash\n"
        'DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"\n'
        f'PY="{python_exe}"\n'
        'if [ ! -x "$PY" ]; then PY="$(command -v python3 || echo /usr/bin/python3)"; fi\n'
        'exec "$PY" "$DIR/applet.py"\n',
        encoding="utf-8",
    )
    os.chmod(executable, 0o755)

    info_plist = {
        "CFBundleName": "Invoice Studio",
        "CFBundleDisplayName": "Invoice Studio",
        "CFBundleIdentifier": "local.invoicestudio.launcher",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleExecutable": "InvoiceStudio",
        "CFBundleIconFile": "InvoiceStudio.icns",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
    }
    with open(contents_dir / "Info.plist", "wb") as fp:
        plistlib.dump(info_plist, fp)

    return app_dir


if __name__ == "__main__":
    bundle = build_app_bundle()
    print(f"Built {bundle}")
