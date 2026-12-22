#!/usr/bin/env python3
"""Build a versioned cache of public Chromium sources on the SSH host."""

import fcntl
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def checkout(folder, repository, commit):
    url = f"https://github.com/{repository}.git"
    subprocess.run(["git", "init", "-q", folder], check=True)
    git = ["git", "-C", folder, "-c", "credential.helper="]
    subprocess.run(git + ["fetch", "-q", "--depth=1", "--no-tags", url, commit],
                   check=True)
    fetched = subprocess.check_output(git + ["rev-parse", "FETCH_HEAD"], text=True)
    if fetched.strip() != commit:
        raise ValueError(f"{repository} revision does not match the request")
    subprocess.run(git + ["checkout", "--detach", "-q", commit], check=True)


def prepare(platform, core, chromium, arch):
    if not all(re.fullmatch("[0-9a-f]{40}", value) for value in (platform, core, chromium)):
        raise ValueError("Expected three full Git commit IDs")
    if arch not in {"arm64", "x86_64"}:
        raise ValueError("Expected arm64 or x86_64")
    os.umask(0o077)
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    cache = Path.home() / ".cache/yozora-macos"
    downloads = cache / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    slot = cache / f"{platform}-{core}-{arch}"
    with (cache / "prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (slot / ".yozora-finalized").is_file() and (slot / ".gn").is_file():
            print(f"Using previously prepared source for {core}")
            return
        if slot.exists() or slot.is_symlink():
            raise ValueError(f"Unexpected cache entry at {slot}")
        # A failed download or patch never replaces a completed tree.
        with tempfile.TemporaryDirectory(dir=cache) as work:
            root = Path(work)
            browser = root / "yozora"
            checkout(root, "flosiebels/yozora-macos", platform)
            checkout(browser, "flosiebels/yozora", core)
            pin = subprocess.check_output(
                ["git", "-C", browser, "rev-parse", "HEAD:ungoogled-chromium"],
                text=True).strip()
            if pin != chromium:
                raise ValueError("The Chromium revision differs from the browser pin")
            checkout(browser / "ungoogled-chromium",
                     "ungoogled-software/ungoogled-chromium", pin)
            (root / "build").mkdir()
            (root / "build/download_cache").symlink_to(downloads, target_is_directory=True)
            env = dict(os.environ, YOZORA_CORE=str(browser))
            # Use the verified source archive. A gclient clone is platform
            # dependent and would also fetch the worker's own toolchains.
            subprocess.run(["./retrieve_and_unpack_resource.py", "-d", "-g", arch],
                           cwd=root, env=env, check=True)
            subprocess.run(["./build.sh", "-a", arch, "deps", "patch", "mount"],
                           cwd=root, env=env, check=True)
            src = root / "build/src"
            if not (src / ".yozora-finalized").is_file() or (src / "out").exists():
                raise ValueError("Expected a complete source-only checkout")
            src.rename(slot)
            print(f"Prepared {core} for {arch}")


if __name__ == "__main__":
    prepare(*sys.argv[1:])
