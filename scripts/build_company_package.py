"""Build the company package: the folder (and the one-file tar) that is carried into a closed network.

Run it from anywhere, after the image exists::

    docker build -t cloudvision:<version> .
    python scripts/build_company_package.py

It reads the version from ``backend/app/__init__.py`` (the same number the Dockerfile, the compose file
and the guide carry; ``backend/tests/test_company_docker_is_current.py`` keeps them equal) and writes,
next to the repository, ``CloudVision-company-package/``:

    cloudvision-<version>.tar.gz   the application image (``docker save``), what ``docker load`` reads
    pgvector-pg16.tar.gz           the database image, for a network that cannot pull it
    docker-compose.company.yml     starts everything
    company.env.example            the settings template (the operator copies it to ``.env``)
    README.he.md                   the guide, in Hebrew (docs/operations/COMPANY_DOCKER.he.md)
    cloudvision-source.zip         the source (git's tracked and not-ignored files), to rebuild the image
    SHA256SUMS.txt                 to check that nothing was damaged on the way

and ``CloudVision-company-package.tar``, the same folder as one uncompressed file (its contents are
already compressed), because one file is easier to carry across a network boundary.

Nothing is deleted: when the folder or the tar already exist the script stops and says so; move them
aside first (for example to ``CloudVision-company-package-0.1.0``). It never reads ``.env``, and it
refuses to put a file that looks like a secret or a database dump in the source zip.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "CloudVision-company-package"
DATABASE_IMAGE = "pgvector/pgvector:pg16"

#: Files that are in the repository's file list but do not belong in what leaves the building: a review
#: written on a developer's machine, with the paths of that machine in it.
NOT_IN_THE_SOURCE_ZIP = {"CloudVision.Codex.Review.md"}

#: A name that looks like a secret or like data. The source zip refuses it, whatever git says.
LOOKS_PRIVATE = re.compile(
    r"(^|/)\.env($|\.(?!example$))|\.(pem|key|p12|pfx|dump|sqlite|db)$|(^|/)input-export/(?!README\.md$|\.gitkeep$)",
    re.IGNORECASE,
)

#: No file of the source is this big; a bigger one is data that found its way into the repository.
LARGEST_SOURCE_FILE = 5 * 1024 * 1024


def version() -> str:
    text = (REPO / "backend" / "app" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'^__version__ = "([^"]+)"$', text, re.MULTILINE)
    if found is None:
        raise SystemExit("backend/app/__init__.py has no __version__")
    return found.group(1)


def run(*command: str) -> str:
    done = subprocess.run(command, cwd=REPO, capture_output=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(command)} failed: {done.stderr.decode('utf-8', 'replace')[:500]}")
    return done.stdout.decode("utf-8", "replace")


def save_image(image: str, target: Path) -> None:
    """``docker save`` through gzip, never holding the image in memory."""
    run("docker", "image", "inspect", image)
    process = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
    assert process.stdout is not None
    with gzip.open(target, "wb", compresslevel=6) as out:
        shutil.copyfileobj(process.stdout, out, length=1024 * 1024)
    if process.wait() != 0:
        raise SystemExit(f"docker save {image} failed")


def source_files() -> list[str]:
    listed = run("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    names = sorted({name for name in listed.split("\0") if name})
    kept = [
        name
        for name in names
        if (REPO / name).is_file() and name not in NOT_IN_THE_SOURCE_ZIP
    ]
    private = [name for name in kept if LOOKS_PRIVATE.search(name)]
    if private:
        raise SystemExit(f"refusing to package files that look private: {private}")
    large = [name for name in kept if (REPO / name).stat().st_size > LARGEST_SOURCE_FILE]
    if large:
        raise SystemExit(f"refusing to package files that are too big to be source: {large}")
    return kept


def write_source_zip(target: Path) -> int:
    names = source_files()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in names:
            archive.write(REPO / name, name)
    return len(names)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=REPO.parent / PACKAGE_NAME)
    parser.add_argument("--no-tar", action="store_true", help="do not make the one-file tar")
    args = parser.parse_args()

    number = version()
    image = f"cloudvision:{number}"
    folder: Path = args.out
    single = folder.with_name(folder.name + ".tar")
    for path in (folder, single):
        if path.exists() and (path.is_file() or any(path.iterdir())):
            raise SystemExit(f"{path} already exists: move it aside first (nothing is overwritten)")
    run("docker", "image", "inspect", image)

    folder.mkdir(parents=True, exist_ok=True)
    print(f"version {number}; writing {folder}")

    save_image(image, folder / f"cloudvision-{number}.tar.gz")
    print("  application image saved")
    save_image(DATABASE_IMAGE, folder / "pgvector-pg16.tar.gz")
    print("  database image saved")
    count = write_source_zip(folder / "cloudvision-source.zip")
    print(f"  source zip: {count} files")

    shutil.copyfile(REPO / "docker-compose.company.yml", folder / "docker-compose.company.yml")
    shutil.copyfile(REPO / "docker" / "company.env.example", folder / "company.env.example")
    shutil.copyfile(REPO / "docs" / "operations" / "COMPANY_DOCKER.he.md", folder / "README.he.md")

    lines = [f"{sha256(path)} *{path.name}" for path in sorted(folder.iterdir()) if path.is_file()]
    (folder / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("  checksums written")

    if not args.no_tar:
        with tarfile.open(single, "w") as archive:
            archive.add(folder, arcname=folder.name)
        print(f"  one-file tar: {single} ({single.stat().st_size // (1024 * 1024)} MB)")
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
