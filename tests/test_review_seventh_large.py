"""A file over 10 MB in a copy is a link to the project's own file (copies._place). Found by Claude while checking the seventh review, at 83a7375.

The file is not in the snapshots, so nothing can bring it back. D-036 promises "each in its own copy"."""
import unittest

import test_review_seventh as seventh
from aiperf import copies


class LargeFileTest(seventh.Mini):
    def copy_with_a_large_file(self):
        self.big = self.dir / "big.dat"
        self.begin(before=lambda: self.big.write_bytes(b"a" * (11 * 2**20)))
        self.p("copies", "new", "whole program: x")
        return copies.folder(self.m, "a")

    def check_a_slower_version(self, top):
        (top / "app.py").write_text("import time\ntime.sleep(0.2)\n" + seventh.APP)
        try:
            self.p("check", "slower", "--from", "a", "--part", "whole program", "--less", "none", "--does", "app.py: main writes out.json", "--untimed", "test")
        except AssertionError:
            pass  # it may be refused; the user's file has to stay in either case

    def test_a_program_that_writes_a_large_file_in_a_copy_leaves_the_projects_own_alone(self):
        top = self.copy_with_a_large_file()
        with open(top / "big.dat", "r+b") as f:
            f.write(b"ZZZ")
        self.assertEqual(self.big.read_bytes()[:3], b"aaa")

    def test_a_large_file_removed_in_a_copy_is_still_in_the_project_after_a_version_that_was_not_kept(self):
        top = self.copy_with_a_large_file()
        (top / "big.dat").unlink()
        self.check_a_slower_version(top)
        self.assertTrue(self.big.exists())

    def test_a_large_file_replaced_in_a_copy_is_still_whole_in_the_project_after_a_version_that_was_not_kept(self):
        top = self.copy_with_a_large_file()
        (top / "big.dat").unlink()
        (top / "big.dat").write_bytes(b"small")
        self.check_a_slower_version(top)
        self.assertEqual(self.big.stat().st_size, 11 * 2**20)


if __name__ == "__main__":
    unittest.main()
