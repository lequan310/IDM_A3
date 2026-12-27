"""Download BIRD Mini-Dev and the local (SQLite) part of Spider 2.0-Lite.

Needs only Python and git. Every source is pinned, so each run gives the same
data. Datasets that are already set up are skipped.

    python scripts/setup_datasets.py                  # both datasets
    python scripts/setup_datasets.py --only bird
    python scripts/setup_datasets.py --force          # download and extract again

Downloads about 1.3 GB and uses about 4 GB in data/ once extracted.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVE = "https://drive.usercontent.google.com/download?export=download&confirm=t&id="

BIRD_ZIP = (
    DRIVE + "13VLWIwpw5E3d5DUkMvzw7hvHE67a4XkG",
    "aeb211c0e39010bbdae3838bb5e8bd27dc446ed77495b1709f85ccc9bf67f2be",
)
# The 2026 annotations; the ones inside the zip are the older 2025 release.
BIRD_HF = "https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve/5b256b5a9c17478f06ed6912612e9a14d17065c8/data/"
BIRD_ANNOTATIONS = {
    "mini_dev_sqlite.jsonl": "926af2a0d1b47e5d0d15a7aa8a34d4721007f4550a881555b6a89496b54a2606",
    "mini_dev_postgresql.jsonl": "ff8b561724d8e643bc906434e9e612cc43a782a385764f1c288ffe82c73cbc2c",
}

SPIDER2_ZIP = (
    DRIVE + "1coEVsCZq-Xvj9p2TnhBFoFTsY-UoYGmG",
    "d56acf7c9d89be4bdf1f4f1281f4a03d91735f1858f6d6d0cfe0f9d562e3a94f",
)
SPIDER2_REPO = "https://github.com/xlang-ai/Spider2.git"
SPIDER2_COMMIT = "cafb867313aab4e674652054198f383cf4018943"
SPIDER2_PATHS = {  # path in the Spider2 repo -> path in data/spider2_lite
    "spider2-lite/spider2-lite.jsonl": "spider2-lite.jsonl",
    "spider2-lite/README.md": "README.md",
    "spider2-lite/evaluation_suite": "evaluation_suite",
    "spider2-lite/resource/documents": "resource/documents",
    "spider2-lite/resource/databases/sqlite": "resource/databases/sqlite",
    "methods/gold-tables": "gold-tables",
}


def download(url, sha256, target):
    """Fetch url to target, keeping the file only if its checksum matches."""
    if target.exists() and file_sha256(target) == sha256:
        return target
    print(f"  downloading {target.name}", flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "dataset-setup"})
    with urllib.request.urlopen(request, timeout=60) as response, part.open("wb") as out:
        shutil.copyfileobj(response, out, 1 << 20)
    actual = file_sha256(part)
    if actual != sha256:
        part.unlink()
        raise RuntimeError(
            f"Checksum mismatch for {target.name} (got {actual}). Either the file changed "
            "upstream, or Google Drive returned an error page because of its download quota; "
            f"in that case try later. Source: {url}"
        )
    return part.replace(target)


def file_sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def extract(archive, target, strip="", skip=()):
    """Unzip archive into target, dropping macOS clutter and skipped prefixes."""
    print(f"  extracting {archive.name}", flush=True)
    root = target.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = info.filename.removeprefix(strip)
            if info.is_dir() or name.startswith(("__MACOSX/", *skip)) or name.endswith(".DS_Store"):
                continue
            path = (root / name).resolve()
            if not path.is_relative_to(root):
                raise RuntimeError(f"Unsafe path in {archive.name}: {info.filename}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, path.open("wb") as out:
                shutil.copyfileobj(source, out, 1 << 20)


def setup_bird(target, cache):
    for name, sha256 in BIRD_ANNOTATIONS.items():
        download(BIRD_HF + name, sha256, target / "annotations" / name)
    archive = download(*BIRD_ZIP, cache / "bird_mini_dev.zip")
    extract(archive, target, strip="minidev/", skip=("MINIDEV_mysql/",))


def setup_spider2(target, cache):
    archive = download(*SPIDER2_ZIP, cache / "spider2_local_sqlite.zip")
    extract(archive, target / "databases")

    print("  fetching Spider2 questions and evaluation files", flush=True)
    with tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True) as checkout:
        def git(*command):
            subprocess.run(["git", "-c", "core.longpaths=true", "-C", checkout, *command], check=True)

        git("init", "-q")
        git("remote", "add", "origin", SPIDER2_REPO)
        git("sparse-checkout", "set", "--no-cone", *(f"/{path}" for path in SPIDER2_PATHS))
        git("fetch", "-q", "--depth=1", "--filter=blob:none", "origin", SPIDER2_COMMIT)
        git("-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD")
        for source, name in SPIDER2_PATHS.items():
            source, destination = Path(checkout, source), target / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, destination, dirs_exist_ok=True)
            else:
                shutil.copy2(source, destination)


DATASETS = {
    "bird": ("bird_mini_dev", setup_bird),
    "spider2": ("spider2_lite", setup_spider2),
}


def setup(key, data_dir, cache, force):
    folder, build = DATASETS[key]
    target = data_dir / folder
    marker = target / ".complete"  # written last, so an interrupted run is redone
    if marker.exists() and not force:
        print(f"{key}: already set up in {target}")
        return
    print(f"{key}: setting up {target}", flush=True)
    marker.unlink(missing_ok=True)
    target.mkdir(parents=True, exist_ok=True)
    build(target, cache)
    marker.touch()
    print(f"{key}: done", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", choices=DATASETS, help="set up one dataset instead of both")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--force", action="store_true", help="set up again even if complete")
    parser.add_argument("--keep-archives", action="store_true", help="keep the zips in <data-dir>/.cache")
    args = parser.parse_args()

    cache = args.data_dir / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    keys = [args.only] if args.only else list(DATASETS)
    failed = False
    with ThreadPoolExecutor() as pool:
        jobs = {key: pool.submit(setup, key, args.data_dir, cache, args.force) for key in keys}
        for key, job in jobs.items():
            try:
                job.result()
            except Exception as error:
                failed = True
                print(f"{key}: FAILED: {error}", file=sys.stderr)
    if failed:
        sys.exit(1)  # archives stay in the cache, so a rerun does not fetch them again
    if not args.keep_archives:
        shutil.rmtree(cache, ignore_errors=True)


if __name__ == "__main__":
    main()
