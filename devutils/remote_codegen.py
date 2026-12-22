#!/usr/bin/env python3
"""Move eligible arm64 development code generation to a trusted SSH worker."""

import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys
import tempfile

from prepare_clang import CLANG, CLANG_SHA256, VERSION
from remote_prepare import SSH, check_host


DRIVER = "third_party/llvm-build/Release+Asserts/bin/clang"
REQUIRED = {"-g0", "--target=arm64-apple-macos", "-mmacos-version-min=13.0",
            "-ffile-compilation-dir=."}
# Never forward command lines from the build. Only send flags we have tested,
# in their original order (some targets override -O2 with -O3).
BACKEND = REQUIRED | set("""
    -O2 -O3 -fno-delete-null-pointer-checks -fno-strict-overflow -fno-ident
    -fno-math-errno -fno-strict-aliasing -fstack-protector -fcolor-diagnostics
    -fdiagnostics-show-inlining-chain -fmerge-all-constants -fno-lifetime-dse
    -ffp-contract=off -mno-outline -no-canonical-prefixes -ftrivial-auto-var-init=pattern
    -fno-omit-frame-pointer -fvisibility=hidden -fsanitize=array-bounds
    -fsanitize-trap=array-bounds -fsanitize-ignore-for-ubsan-feature=array-bounds
    -fsanitize=return -fsanitize-trap=return -fsanitize-ignore-for-ubsan-feature=return
""".split())
LLVM = {"-instcombine-lower-dbg-declare=0", "-split-threshold-for-reg-with-hint=0"}
LOCAL = {"-fcomplete-member-pointers", "-fno-exceptions", "-fno-rtti",
         "-fvisibility-inlines-hidden", "-nostdinc++", "-std=c++23", "-std=c11"}
TAIL = ["-fdiscard-value-names", "-Wno-unused-command-line-argument", "-x", "ir",
        "-c", "-", "-o", "-"]
MAX_IR = 64 * 1024**2


def backend_args(cmd):
    if (len(cmd) < 9 or cmd[0] not in ("../../" + DRIVER, "../../" + DRIVER + "++")
            or cmd[1:3] != ["-MD", "-MF"] or cmd[3] != cmd[-1] + ".d"
            or cmd[-4] != "-c" or not cmd[-3].startswith(("../../", "gen/"))
            or not cmd[-3].endswith((".c", ".cc", ".cpp"))
            or cmd[-2] != "-o" or not cmd[-1].startswith("obj/")
            or not cmd[-1].endswith(".o") or ".." in Path(cmd[-1]).parts):
        return None
    flags = iter(cmd[4:-4])
    result = []
    for arg in flags:
        if arg == "-isysroot":
            if next(flags, "") != "sdk/selected_macos_sdk":
                return None
        elif arg == "-mllvm":
            option = next(flags, "")
            if option not in LLVM:
                return None
            result.extend([arg, option])
        elif arg in BACKEND:
            result.append(arg)
        elif arg in LOCAL or arg.startswith(("-D", "-I", "-isystem", "-fmodule-name=",
                                             "-fcrash-diagnostics-dir=", "--warning-suppression-mappings=")):
            continue
        elif arg.startswith("-W") and "," not in arg:
            continue
        else:
            return None
    if not REQUIRED.issubset(result) or not {"-O2", "-O3"}.intersection(result):
        return None
    return result + TAIL


def acceptable_ir(raw):
    return (len(raw) >= 20 and raw.startswith(b"\xde\xc0\x17\x0b") and len(raw) <= MAX_IR
            and not any(p in raw for p in (b"/Users/", b"/System/Library/", b".sdk/",
                                            b"/Applications/", b"/private/")))


def arm64_object(file):
    size = file.tell()
    if size < 32:
        return False
    file.seek(0)
    magic, arch, _, kind, count, length, _, _ = struct.unpack("<8I", file.read(32))
    return (magic == 0xfeedfacf and arch == 0x0100000c and kind == 1
            and 0 < 8 * count <= length <= size - 32)


def worker(socket):
    return [*SSH, "-oControlPath=" + socket]


def compile_one(cmd, opts, host, socket):
    dest = Path(cmd[-1])
    frontend = [*cmd[:-2], "-MT", cmd[-1], "-Xclang", "-disable-llvm-passes",
                "-emit-llvm", "-o", "-"]
    with tempfile.TemporaryFile() as ir:
        process = subprocess.run(frontend, stdout=ir)
        if process.returncode:
            return process.returncode
        ir.seek(0)
        if not acceptable_ir(ir.read(MAX_IR + 1)):
            return None
        ir.seek(0)
        remote = "umask 077; ulimit -c 0; exec " + shlex.join([CLANG, *opts])
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            candidate = Path(tmp) / "output.o"
            with candidate.open("w+b") as output:
                subprocess.run([*worker(socket), host, remote], stdin=ir, stdout=output,
                               timeout=180, check=True)
                if not arm64_object(output):
                    raise ValueError("Invalid arm64 object")
            if os.environ.get("YOZORA_CODEGEN_VERIFY") == "1":
                subprocess.run(cmd, check=True)
                if candidate.read_bytes() != dest.read_bytes():
                    print(f"Remote code generation differs for {dest}. Kept local object.", file=sys.stderr)
                    return 1
            candidate.replace(dest)
            with Path(socket).with_name("completed").open("ab") as stats:
                stats.write(b"+")
            return 0


def build(command, host):
    local = subprocess.check_output([DRIVER, "--version"], text=True).splitlines()[0]
    if f"clang version {VERSION} " not in local + " ":
        raise ValueError("The local compiler differs from the development worker")
    with tempfile.TemporaryDirectory(prefix="yozora-", dir="/tmp") as tmp:
        socket = str(Path(tmp) / "socket")
        ssh = worker(socket)
        try:
            subprocess.run([*ssh, "-oControlMaster=yes", "-oControlPersist=120",
                            "-f", "-N", host], check=True)
            test = subprocess.check_output([*ssh, host, "sha256sum " + CLANG], text=True)
            if not test.startswith(CLANG_SHA256 + "  "):
                raise ValueError("Run remote-clang to verify the compiler on this worker")
            result = subprocess.run(command, env=dict(os.environ, YOZORA_CODEGEN_SOCKET=socket))
            stats = Path(tmp) / "completed"
            total = stats.stat().st_size if stats.exists() else 0
            print(f"Development objects built on {host}: {total}")
            return result.returncode
        finally:
            if Path(socket).exists():
                subprocess.run([*ssh, "-O", "exit", host], stderr=subprocess.DEVNULL)


def main(cmd):
    host = os.environ.get("YOZORA_CODEGEN", "")
    if cmd[:1] in (["--prepare"], ["--build"]):
        check_host(host)
        if cmd[0] == "--prepare":
            with Path(__file__).with_name("prepare_clang.py").open("rb") as script:
                return subprocess.run([*SSH, host, "python3 -"], stdin=script).returncode
        return build(cmd[1:], host)
    socket = os.environ.get("YOZORA_CODEGEN_SOCKET")
    if socket and host and Path.cwd().parts[-2:] == ("out", "Dev"):
        opts = backend_args(cmd)
        disabled = Path(socket).with_name("disabled")
        if opts and Path(socket).is_socket() and not disabled.exists():
            try:
                result = compile_one(cmd, opts, check_host(host), socket)
                if result is not None:
                    return result
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"Worker error for {cmd[-1]} ({error}). Using local Clang.", file=sys.stderr)
                try:
                    disabled.touch()
                except OSError:
                    pass
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Development worker unavailable ({exc})")
