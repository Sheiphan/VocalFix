"""Install or check the pinned VocalFix model files."""

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(os.environ.get("VOCALFIX_MODELS_DIR", ROOT / "models")).expanduser()


def sources(with_soulx=False, with_lyrics=False):
    manifest = json.loads(Path(__file__).with_name("models.json").read_text())
    groups = ["base"]
    if with_soulx:
        groups.append("soulx")
    if with_lyrics:
        groups.append("lyrics")
    return [source for group in groups for source in manifest[group]]


def verify(path, expected, *, downloaded=False):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        if downloaded:
            raise ValueError(f"SHA-256 mismatch for downloaded {path.name}. Check the source and retry.")
        raise ValueError(f"SHA-256 mismatch for {path}. Move the file aside and retry setup.")


def download(url, stage, missing):
    print(f"Downloading {url.rsplit('/', 1)[-1]}", flush=True)
    archive = url.endswith(".zip")
    target = stage / ("download.zip" if archive else missing[0].name)
    with urlopen(url, timeout=90) as response, target.open("wb") as output:
        shutil.copyfileobj(response, output, length=1024 * 1024)
    if archive:
        with ZipFile(target) as bundle:
            members = {Path(item.filename).name: item for item in bundle.infolist() if not item.is_dir()}
            for path in missing:
                if path.name not in members:
                    raise ValueError(f"Missing {path.name} in {url}")
                with bundle.open(members[path.name]) as src, (stage / path.name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def install(source, directory, check):
    missing = []
    files = source["files"]
    for name, expected in files.items():
        if (directory / name).is_file():
            verify(directory / name, expected)
        else:
            missing.append(Path(name))
    if not missing:
        return
    if check:
        raise ValueError(f"Missing {directory / missing[0]}. Run setup without --check to install.")

    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temp:
        stage = Path(temp)
        download(source["url"], stage, missing)
        for path in missing:
            verify(stage / path.name, files[path.as_posix()], downloaded=True)
        for path in missing:
            target = directory / path
            target.parent.mkdir(parents=True, exist_ok=True)
            # Publish complete files without replacing an existing or concurrently installed copy.
            try:
                os.link(stage / path.name, target)
            except FileExistsError:
                verify(target, files[path.as_posix()])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=MODEL_DIR, help="model directory")
    parser.add_argument("--with-soulx", action="store_true", help="include experimental SoulX-Singer")
    parser.add_argument("--with-lyrics", action="store_true", help="include the multilingual word timing model")
    parser.add_argument("--check", action="store_true", help="verify local files offline")
    args = parser.parse_args()
    directory = args.dir.expanduser()
    try:
        for source in sources(args.with_soulx, args.with_lyrics):
            install(source, directory, args.check)
    except (OSError, ValueError, BadZipFile) as error:
        parser.exit(1, f"Model setup failed: {error}\n")
    print(f"Model files verified in {directory}")


if __name__ == "__main__":
    main()
