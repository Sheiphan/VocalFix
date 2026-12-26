#!/usr/bin/env python3
"""Build an Apple Silicon personal beta from the project's locked environment."""

import argparse
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .setup_models import MODEL_DIR, sources
else:
    from setup_models import MODEL_DIR, sources

ROOT = Path(__file__).resolve().parents[1]
BUNDLE_ID = "local.vocalfix.editor"
SKIP_CACHE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def build(bundle, models):
    contents = bundle / "Contents"
    binaries = contents / "MacOS"
    resources = contents / "Resources"
    binaries.mkdir(parents=True)
    resources.mkdir()
    metadata = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleExecutable": "VocalFix",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "VocalFix",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "16",
        "NSMicrophoneUsageDescription": "VocalFix records your vocal take. The recording stays on this Mac.",
        **{f"NS{place}UsageDescription": "VocalFix opens clips you send it from here and saves the tuned file beside them."
           for place in ("DocumentsFolder", "DesktopFolder", "DownloadsFolder", "RemovableVolumes", "NetworkVolumes")},
        "CFBundleDocumentTypes": [{"CFBundleTypeName": "Audio", "CFBundleTypeRole": "Editor", "LSHandlerRank": "Alternate",
                                   "LSItemContentTypes": ["public.audio"]}],
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(metadata))
    subprocess.run(
        ["xcrun", "swiftc", "-O", "-parse-as-library", "-target", "arm64-apple-macos13.0",
         str(ROOT / "desktop" / "VocalFix.swift"), "-o", str(binaries / "VocalFix")],
        check=True,
    )

    python = resources / "Python"
    shutil.copytree(sys.base_prefix, python, symlinks=True, ignore=SKIP_CACHE)
    installed = Path(sysconfig.get_path("purelib"))
    site = python / "lib" / "python3.11" / "site-packages"
    shutil.copytree(
        installed, site, dirs_exist_ok=True, symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_editable_impl_vocalfix.pth", ".DS_Store"),
    )
    shutil.copy2(ROOT / "desktop" / "engine.py", resources / "engine.py")
    workspace = resources / "workspace"
    for name in ("vocalfix", "config", "licenses", "plugins"):
        shutil.copytree(ROOT / name, workspace / name, ignore=SKIP_CACHE)
    (workspace / "guide").mkdir()
    shutil.copy2(ROOT / "guide" / "USER_GUIDE.md", workspace / "guide" / "USER_GUIDE.md")       # the chat explains the app with it
    for model in models:
        target = workspace / "models" / model
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(MODEL_DIR / model, target)
    subprocess.run([str(python / "bin" / "python3.11"), "-I", "-c",
                    "import onnxruntime, parselmouth, soundfile, swift_f0, torch, uvicorn"], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", str(bundle)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "VocalFix.app")
    parser.add_argument("--replace", action="store_true", help="replace an existing VocalFix beta bundle")
    parser.add_argument("--with-lyrics", action="store_true", help="bundle the optional lyric alignment model")
    args = parser.parse_args()
    output = args.output.expanduser().absolute()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        parser.error("Build on an Apple Silicon Mac.")
    if sys.version_info[:2] != (3, 11) or sys.prefix == sys.base_prefix:
        parser.error("Use .venv/bin/python after uv sync --locked.")
    if output.suffix != ".app" or output.is_symlink():
        parser.error("Choose a local .app output path.")
    if output.exists():
        info = output / "Contents" / "Info.plist"
        if not args.replace or not info.is_file() or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != BUNDLE_ID:
            parser.error("Output exists. Use --replace for a previously generated VocalFix beta.")
    models = [name for src in sources(args.with_lyrics) for name in src["files"]]
    missing = [name for name in models if not (MODEL_DIR / name).is_file()]
    if missing:
        setup = "python scripts/setup_models.py"
        if args.with_lyrics:
            setup += " --with-lyrics"
        parser.error(f"Missing {missing[0]}. Run {setup} before building.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".vocalfix-build-", dir=output.parent) as stage:
        bundle = Path(stage) / output.name
        build(bundle, models)
        backup = Path(stage) / "previous.app"
        if output.exists():
            output.rename(backup)
        try:
            bundle.rename(output)
        except OSError:
            if backup.exists():
                backup.rename(output)
            raise
    print(output)


if __name__ == "__main__":
    main()
