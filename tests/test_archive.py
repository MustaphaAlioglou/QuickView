# QuickView — a Quick Look style file previewer for KDE Plasma.
# Copyright (C) 2026 Mustapha Alioglou
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, either version 3 of the License, or (at your
# option) any later version. This program is distributed WITHOUT ANY
# WARRANTY; see the LICENSE file, or <https://www.gnu.org/licenses/>.

"""Archive members: listed with their folders, read out one at a time."""

import io
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import renderers  # noqa: E402


def archive_fd(data: bytes) -> int:
    fh = tempfile.TemporaryFile()
    fh.write(data)
    fh.flush()
    fd = os.dup(fh.fileno())
    fh.close()
    return fd


def a_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("docs/", "")
        zf.writestr("docs/readme.md", "# hello\n")
        zf.writestr("big.bin", b"x" * 5000)
    return buf.getvalue()


def a_tar() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        folder = tarfile.TarInfo("src")
        folder.type = tarfile.DIRTYPE
        tf.addfile(folder)
        body = b"print('hi')\n"
        info = tarfile.TarInfo("src/main.py")
        info.size = len(body)
        tf.addfile(info, io.BytesIO(body))
    return buf.getvalue()


class Listing(unittest.TestCase):
    def test_standalone_compression_preserves_inner_name_and_bounds_reads(self):
        import bz2
        import gzip
        import lzma
        for ext, codec in (("gz", gzip), ("bz2", bz2), ("xz", lzma)):
            with self.subTest(ext=ext), tempfile.TemporaryFile() as f:
                f.write(codec.compress(b"hello"))
                f.flush()
                fd = f.fileno()
                listing = renderers.list_archive(fd, "example.txt." + ext)
                self.assertEqual(listing["entries"][0][0], "example.txt")
                self.assertEqual(renderers.read_archive_member(fd, "example.txt"), b"hello")
                with self.assertRaises(RuntimeError):
                    renderers.read_archive_member(fd, "example.txt", 4)

    def test_folders_are_flagged(self):
        for data in (a_zip(), a_tar()):
            fd = archive_fd(data)
            try:
                entries = renderers.list_archive(fd, "x")["entries"]
            finally:
                os.close(fd)
            flags = {e[0].rstrip("/"): e[2] for e in entries}
            self.assertEqual(flags.get("docs", flags.get("src")), 1)
            self.assertIn(0, flags.values())


    def test_zip_entries_carry_packed_size_and_encryption(self):
        fd = archive_fd(a_zip())
        try:
            listing = renderers.list_archive(fd, "x")
        finally:
            os.close(fd)
        big = next(e for e in listing["entries"] if e[0] == "big.bin")
        self.assertEqual(big[1], 5000)
        self.assertLess(big[3], 5000)   # deflated: smaller packed
        self.assertEqual(big[4], 0)     # not encrypted
        self.assertEqual(listing["format"], "ZIP")


class Members(unittest.TestCase):
    def read(self, data: bytes, member: str, **kw) -> bytes:
        fd = archive_fd(data)
        try:
            return renderers.read_archive_member(fd, member, **kw)
        finally:
            os.close(fd)

    def test_a_zip_member_comes_back_whole(self):
        self.assertEqual(self.read(a_zip(), "docs/readme.md"), b"# hello\n")

    def test_a_tar_member_comes_back_whole(self):
        self.assertEqual(self.read(a_tar(), "src/main.py"), b"print('hi')\n")

    def test_a_member_over_the_limit_is_refused(self):
        with self.assertRaises(RuntimeError):
            self.read(a_zip(), "big.bin", limit=1000)

    def test_a_folder_is_not_a_file(self):
        with self.assertRaises(RuntimeError):
            self.read(a_tar(), "src")

    def test_a_missing_member_fails(self):
        with self.assertRaises(Exception):
            self.read(a_zip(), "nope.txt")


if __name__ == "__main__":
    unittest.main()
