#!/usr/bin/env python3
"""Offload the public source preparation stages to a trusted SSH host."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SSH = ("ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
       "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no", "-o", "ForwardX11=no",
       "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=10",
       "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3")


def check_host(host):
    if not re.fullmatch(r"(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9._-]*", host):
        raise ValueError("Use a known SSH host or an SSH config alias")
    return host


def revision(repository):
    git = ["git", "-C", repository]
    if subprocess.check_output(git + ["status", "--porcelain", "--untracked-files=normal"]):
        raise ValueError(f"{repository} has local edits. Use the local stages or commit them first.")
    sha = subprocess.check_output(git + ["rev-parse", "--verify", "HEAD"], text=True).strip()
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError(f"Expected a commit ID in {repository}")
    return sha


def verify(src, core):
    if (src / "out").exists() or not (src / ".gn").is_file() or not (
            src / ".yozora-finalized").is_file():
        raise ValueError("The transferred source is incomplete or already built")
    expected = (core / "ungoogled-chromium/chromium_version.txt").read_text().strip()
    values = dict(line.split("=", 1) for line in (src / "chrome/VERSION").read_text().splitlines())
    version = ".".join(values[k] for k in ("MAJOR", "MINOR", "BUILD", "PATCH"))
    if version != expected:
        raise ValueError(f"Transferred Chromium {version} differs from {expected}")
    manifest = json.loads((src / ".yozora-sources.json").read_text())
    overlay = core / "chromium"
    table = {f.relative_to(overlay).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
             for f in overlay.rglob("*") if f.is_file() and f.name != ".DS_Store"}
    if not table or table != manifest:
        raise ValueError("The transferred overlay was prepared from a different revision")
    for name, digest in table.items():
        dest = src / name
        if dest.resolve() != dest or hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Invalid source file {name}")
    print(f"Verified Chromium {version} and {len(table)} mounted Yozora files.")


def expect_empty(dest):
    if dest.exists() or dest.is_symlink():
        raise ValueError(f"{dest} already exists. Use a fresh checkout to import sources.")


def unpack(archive, src):
    # bsdtar rejects paths containing .. and extraction through symlinks.
    # Check the final links too. The Chromium tree has internal symlinks.
    subprocess.run(["tar", "-xzf", archive, "-C", src, "--no-same-owner",
                    "--no-same-permissions"], check=True)
    links = subprocess.check_output(["find", src, "-type", "l", "-print0"])
    for name in links.split(b"\0"):
        if not name:
            continue
        link = Path(os.fsdecode(name))
        if link.readlink().is_absolute() or not link.resolve().is_relative_to(src):
            raise ValueError(f"Source symlink leaves the checkout: {link}")


def run(host, arch, core, dest):
    host = check_host(host)
    if dest is not None:
        expect_empty(dest)
    platform = revision(ROOT)
    engine = revision(core)
    upstream = revision(core / "ungoogled-chromium")
    # Only public revisions and this worker are sent. There is no remote
    # shell interpolation of local paths, environment or credentials.
    args = [platform, engine, upstream, arch]
    script = Path(__file__).with_name("prepare_worker.py")
    subprocess.run([*SSH, host, shlex.join(["python3", "-", *args])],
                   input=script.read_bytes(), check=True)
    if dest is None:
        return
    remote = f".cache/yozora-macos/{platform}-{engine}-{arch}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".yozora-transfer-") as tmp:
        src = Path(tmp).resolve() / "src"
        src.mkdir()
        # Copy into a fresh directory. Leave the user's current source,
        # build, profiles and signing materials alone, even on failure.
        # A fresh checkout needs no rsync deltas. One archive also avoids a
        # stalled transfer with the openrsync shipped by macOS.
        archive = src.parent / "source.tar.gz"
        print(f"Downloading prepared Chromium source from {host}", flush=True)
        command = shlex.join(["tar", "-I", "gzip -1", "-cf", "-", "-C", remote, "."])
        with archive.open("xb") as stream:
            subprocess.run([*SSH, host, command], stdout=stream, check=True)
        print(f"Extracting {archive.stat().st_size:,} bytes", flush=True)
        unpack(archive, src)
        if revision(core) != engine or revision(ROOT) != platform:
            raise ValueError("The checkout changed during the transfer")
        verify(src, core)
        expect_empty(dest)
        src.rename(dest)
        print(f"Installed the prepared source at {dest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("YOZORA_REMOTE"))
    parser.add_argument("--arch", choices=("arm64", "x86_64"), default="arm64")
    parser.add_argument("--output", type=Path, help="copy into this new directory after preparation")
    args = parser.parse_args()
    if not args.host:
        parser.error("Set YOZORA_REMOTE to the name of a trusted SSH host")
    core = Path(os.environ.get("YOZORA_CORE", ROOT / "yozora")).resolve()
    run(args.host, args.arch, core, args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
