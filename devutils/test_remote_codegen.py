"""Exercise the development compiler wrapper without a network or an SDK."""

from contextlib import chdir
import io
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import remote_codegen as cg


DEST = "obj/example.o"
CMD = ["../../" + cg.DRIVER + "++", "-MD", "-MF", DEST + ".d",
       *sorted(cg.REQUIRED), "-O2", "-DVALUE=private", "-I../../private",
       "-isysroot", "sdk/selected_macos_sdk", "-std=c++23",
       "-mllvm", "-instcombine-lower-dbg-declare=0", "-Wextra",
       "-c", "../../base/example.cc", "-o", DEST]


def obj(arch=0x0100000c, kind=1):
    return struct.pack("<8I", 0xfeedfacf, arch, 0, kind, 1, 8, 0, 0) + b"\0" * 8


class CodegenTest(unittest.TestCase):
    def test_driver_filter(self):
        args = cg.backend_args(CMD)
        self.assertEqual(args, [*sorted(cg.REQUIRED), "-O2", "-mllvm",
                                "-instcombine-lower-dbg-declare=0", *cg.TAIL])
        self.assertTrue(all("/" not in arg and "private" not in arg for arg in args))
        self.assertEqual(cg.backend_args(CMD[:-4] + ["-O3"] + CMD[-4:])[-len(cg.TAIL)-1], "-O3")

    def test_reject_untested_options(self):
        for arg in ("-flto=thin", "-fprofile-use=local", "-g1", "-Wl,-rpath,foo",
                    "-Xclang", "-O0", "--target=x86_64-apple-macos", "-march=native",
                    "@file", "-mllvm", "-fmodules", "-save-temps", "-pg"):
            with self.subTest(arg=arg):
                self.assertIsNone(cg.backend_args(CMD[:-4] + [arg] + CMD[-4:]))
        self.assertIsNone(cg.backend_args(CMD[:-4] + ["-mllvm", "-run-pass"] + CMD[-4:]))
        for source in ("foo.mm", "foo.swift", "foo.S", "foo.m", "/other/dir.cc"):
            self.assertIsNone(cg.backend_args(CMD[:-3] + [source] + CMD[-2:]))
        for flag in cg.REQUIRED:
            self.assertIsNone(cg.backend_args([arg for arg in CMD if arg != flag]))
        self.assertIsNone(cg.backend_args(["clang"] + CMD[1:]))
        self.assertIsNone(cg.backend_args(CMD[:-1] + ["obj/other.o"]))

    def test_reject_paths_and_non_bitcode(self):
        raw = b"\xde\xc0\x17\x0b" + b"\0" * 20
        self.assertTrue(cg.acceptable_ir(raw))
        self.assertFalse(cg.acceptable_ir(b"int main() { return 0; }"))
        with patch.object(cg, "MAX_IR", 12):
            self.assertFalse(cg.acceptable_ir(raw))
        for path in (b"/Users/person/", b"/System/Library/", b"MacOSX.sdk/",
                     b"/Applications/", b"/private/"):
            self.assertFalse(cg.acceptable_ir(raw + path))

    def test_require_complete_arm64_object_header(self):
        for content in (b"", obj(), obj()[:-1], obj(kind=2), obj(arch=7)):
            output = io.BytesIO()
            output.write(content)
            self.assertEqual(cg.arm64_object(output), content == obj())

    @patch.dict(os.environ, {"YOZORA_CODEGEN_VERIFY": "1"})
    def test_validate_result_before_install(self):
        raw = b"\xde\xc0\x17\x0b" + b"\0" * 24
        responses = iter((obj(kind=2), obj() + b"x", obj()))

        def run(command, **kwargs):
            if command[0] == "ssh":
                self.assertEqual(kwargs["stdin"].read(), raw)
                self.assertNotIn("private", command[-1])
                kwargs["stdout"].write(next(responses))
            elif "-emit-llvm" in command:
                self.assertIn("-MT", command)
                self.assertEqual(command[command.index("-MT") + 1], DEST)
                kwargs["stdout"].write(raw)
            else:
                self.assertEqual(command, CMD)
                Path(DEST).write_bytes(obj())
            return subprocess.CompletedProcess(command, 0)

        with tempfile.TemporaryDirectory() as root, chdir(root):
            Path("obj").mkdir()
            Path(DEST).write_bytes(b"previous")
            args = (CMD, cg.backend_args(CMD), "worker", "socket")
            with patch("subprocess.run", side_effect=run), patch("sys.stderr", io.StringIO()):
                with self.assertRaises(ValueError):
                    cg.compile_one(*args)
                self.assertEqual(Path(DEST).read_bytes(), b"previous")
                self.assertEqual(cg.compile_one(*args), 1)
                self.assertEqual(Path(DEST).read_bytes(), obj())
                self.assertEqual(cg.compile_one(*args), 0)
                self.assertEqual(Path("completed").read_bytes(), b"+")
                self.assertEqual(list(Path("obj").iterdir()), [Path(DEST)])

    @patch.dict(os.environ, {"YOZORA_CODEGEN": "worker", "YOZORA_CODEGEN_SOCKET": "socket"})
    @patch.object(Path, "is_socket", return_value=True)
    @patch("os.execvp")
    @patch.object(cg, "compile_one")
    def test_release_and_unsupported_commands_stay_local(self, send, local, _):
        with patch.object(Path, "cwd", return_value=Path("/project/out/Release")):
            cg.main(CMD)
        with patch.object(Path, "cwd", return_value=Path("/project/out/Dev")):
            cg.main(CMD[:-4] + ["-flto=thin"] + CMD[-4:])
            with patch.dict(os.environ, {"YOZORA_CODEGEN": ""}):
                cg.main(CMD)
        send.assert_not_called()
        self.assertEqual(local.call_count, 3)

    @patch.dict(os.environ, {"YOZORA_CODEGEN": "worker", "YOZORA_CODEGEN_SOCKET": "socket"})
    @patch.object(Path, "is_socket", return_value=True)
    @patch("os.execvp")
    @patch.object(cg, "compile_one", side_effect=subprocess.TimeoutExpired("ssh", 1))
    def test_disconnected_worker(self, send, local, _):
        with tempfile.TemporaryDirectory() as root:
            dev = Path(root) / "out" / "Dev"
            dev.mkdir(parents=True)
            with chdir(dev), patch("sys.stderr", io.StringIO()):
                cg.main(CMD)
                cg.main(CMD)
                self.assertTrue(Path("disabled").exists())
            send.assert_called_once()
            self.assertEqual(local.call_count, 2)
            local.assert_called_with(CMD[0], CMD)


if __name__ == "__main__":
    unittest.main()
