"""Verify and install the pinned Windows AMD64 release from an explicit local ZIP."""

import argparse
import platform
import subprocess
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from soc_graphrag.cdm_core.resources import (
    TOOLKIT_EXECUTABLE,
    TOOLKIT_SHA256,
    TOOLKIT_VERSION,
)

RELEASE_NAME = f"ocsf-toolkit_{TOOLKIT_VERSION}_windows_amd64"
ARCHIVE_SHA256 = "57e2dbd412f61bfc8b5940655b8d16f605bb6ee488a502f3dd5a379ac2267cae"
RELEASE_FILES = ("ocsf-toolkit.exe", "LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.md")


def install(archive: Path) -> Path:
    if platform.system() != "Windows" or platform.machine().lower() not in {
        "amd64",
        "x86_64",
    }:
        raise ValueError("The pinned Toolkit artifact targets Windows AMD64")
    destination = TOOLKIT_EXECUTABLE.parent
    if destination.exists():
        raise FileExistsError(f"Toolkit destination already exists: {destination}")
    with archive.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("Toolkit ZIP SHA-256 does not match the pinned release")
        source.seek(0)
        with ZipFile(source) as release:
            contents = {
                name: release.read(f"{RELEASE_NAME}/{name}") for name in RELEASE_FILES
            }
    if sha256(contents["ocsf-toolkit.exe"]).hexdigest() != TOOLKIT_SHA256:
        raise ValueError("Toolkit executable SHA-256 does not match")

    with TemporaryDirectory(
        prefix="toolkit-install-", dir=destination.parent
    ) as scratch:
        staged = Path(scratch) / "bin"
        staged.mkdir()
        for name, content in contents.items():
            (staged / name).write_bytes(content)
        probe = subprocess.run(
            [str(staged / TOOLKIT_EXECUTABLE.name), "--version"],
            cwd=staged,
            capture_output=True,
            timeout=15,
            check=True,
        )
        if (
            probe.stderr
            or probe.stdout.strip() != f"ocsf-toolkit {TOOLKIT_VERSION}".encode()
        ):
            raise ValueError("Toolkit did not identify itself as the pinned version")
        staged.rename(destination)
    return TOOLKIT_EXECUTABLE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    print(install(parser.parse_args().archive))


if __name__ == "__main__":
    main()
