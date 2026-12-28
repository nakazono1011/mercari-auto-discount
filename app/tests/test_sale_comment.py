import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import config
from sale_comment import load_sale_comment


class SaleCommentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sale_comment.txt"

    def load(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return load_sale_comment(self.path)

    def test_uses_config_when_there_is_no_file(self):
        self.assertEqual(self.load(), config.WEEKLY_SALE_COMMENT)

    def test_uses_the_file_as_it_is(self):
        self.path.write_text("\n★本日まで★\n¥300 OFF\n", encoding="utf-8")
        self.assertEqual(self.load(), "\n★本日まで★\n¥300 OFF\n")

    def test_empty_or_unreadable_file_does_not_fall_back(self):
        for data in (b" \n", "★セール★".encode("cp932")):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.load()
