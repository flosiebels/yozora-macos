#!/usr/bin/env python3
"""Install only the pinned public Linux Clang binary in the worker's own cache."""

import hashlib
import os
from pathlib import Path
import platform
import subprocess
import tempfile


VERSION = "23.1.0"
ARCHIVE = f"LLVM-{VERSION}-Linux-X64"
URL = f"https://github.com/llvm/llvm-project/releases/download/llvmorg-{VERSION}/{ARCHIVE}.tar.xz"
SHA256 = "18da30f77f475688a18f7704d23f9f155ae007ed9922dbed6850a9419d9fec8c"
CLANG_SHA256 = "31f2365833470578901e5c2aea2686665a04ffecdc08f8d97a041e54e2639e07"
CLANG = f".cache/yozora-macos/llvm-{VERSION}/clang"


def digest(file):
    sha = hashlib.sha256()
    with file.open("rb") as stream:
        for buf in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(buf)
    return sha.hexdigest()


def prepare():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise SystemExit("The development worker requires Linux x86_64.")
    os.umask(0o077)
    binary = Path.home() / CLANG
    if not binary.exists():
        binary.parent.mkdir(parents=True, exist_ok=True)
        cached = binary.parents[1] / "downloads" / f"{ARCHIVE}.tar.xz"
        with tempfile.TemporaryDirectory(dir=binary.parent) as tmp:
            archive = cached
            if not archive.exists():
                archive = Path(tmp) / "llvm.tar.xz"
                subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                                "--retry", "2", "--output", archive, URL], check=True)
            if digest(archive) != SHA256:
                raise SystemExit("Unexpected LLVM archive digest.")
            unpacked = Path(tmp) / "clang"
            with unpacked.open("xb") as output:
                subprocess.run(["tar", "-xJOf", archive, f"{ARCHIVE}/bin/clang-23"],
                               check=True, stdout=output)
            if digest(unpacked) != CLANG_SHA256:
                raise SystemExit("Unexpected Clang binary digest.")
            unpacked.chmod(0o700)
            unpacked.replace(binary)
    if binary.is_symlink() or digest(binary) != CLANG_SHA256:
        raise SystemExit("Cached worker compiler no longer matches the pin.")
    subprocess.run([binary, "--version"], check=True)


if __name__ == "__main__":
    prepare()
