import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import scan

WORDS = [
    {"label": "partner-name", "word": "秘密の名前"},
    {"label": "handle", "word": "secretHandle", "boundary": True},
    {"label": "account-id", "pattern": "[0-9a-f]{32}"},
]


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.words = self.dir / "words.json"
        self.words.write_text(json.dumps(WORDS, ensure_ascii=False),
                              encoding="utf-8")
        self.entries = scan.load_entries(self.words)

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, argv, stdin_text=""):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(stdin_text)), \
                redirect_stdout(out), redirect_stderr(err):
            code = scan.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_clean_text_exits_zero(self):
        code, out, _ = self.run_main(
            ["--words", str(self.words), "--stdin"], "問題のない本文\n")
        self.assertEqual(code, 0)
        self.assertIn("混入0件", out)

    def test_hit_reports_label_not_word(self):
        code, out, _ = self.run_main(
            ["--words", str(self.words), "--stdin", "--source-name", "PR本文"],
            "一行目\n秘密の名前がここに\n")
        self.assertEqual(code, 1)
        self.assertIn("PR本文:2 [partner-name]", out)
        self.assertNotIn("秘密の名前", out)

    def test_boundary_word(self):
        hits = scan.scan_text("mysecretHandleX と secretHandle と SECRETHANDLE",
                              self.entries, "x")
        self.assertEqual(len(hits), 1)  # 同一行の一致はラベルごとに1件

    def test_pattern_entry(self):
        hits = scan.scan_text("id=" + "a" * 32, self.entries, "x")
        self.assertEqual(hits, [("x", 1, "account-id")])

    def test_directory_scan_skips_binary_and_git(self):
        target = self.dir / "target"
        target.mkdir()
        (target / "a.md").write_text("秘密の名前\n", encoding="utf-8")
        (target / "b.bin").write_bytes(b"\x00\x01" + "秘密の名前".encode())
        git = target / ".git"
        git.mkdir()
        (git / "c.md").write_text("秘密の名前\n", encoding="utf-8")
        hits, skipped, excluded = scan.scan_path(target, self.entries)
        sources = [source for source, _, _ in hits]
        self.assertEqual(len(hits), 1)
        self.assertTrue(sources[0].endswith("a.md"))
        self.assertEqual(skipped, [])
        self.assertEqual(len(excluded), 1)
        self.assertTrue(excluded[0].endswith("b.bin"))

    def test_missing_config_exits_two(self):
        code, _, err = self.run_main(
            ["--words", str(self.dir / "nope.json"), "--stdin"], "x")
        self.assertEqual(code, 2)
        self.assertIn("設定エラー", err)

    def test_invalid_config_exits_two(self):
        bad = self.dir / "bad.json"
        bad.write_text(json.dumps([{"label": "x"}]), encoding="utf-8")
        code, _, _ = self.run_main(["--words", str(bad), "--stdin"], "x")
        self.assertEqual(code, 2)

    def test_unreadable_file_exits_three(self):
        target = self.dir / "target"
        target.mkdir()
        (target / "ok.md").write_text("問題なし\n", encoding="utf-8")
        broken = target / "broken.md"
        broken.symlink_to(target / "missing.md")
        code, out, err = self.run_main(
            ["--words", str(self.words), str(target)])
        self.assertEqual(code, 3)
        self.assertIn("検査不完全", out)
        self.assertIn("broken.md", err)

    def test_binary_file_is_excluded_not_incomplete(self):
        target = self.dir / "target"
        target.mkdir()
        (target / "ok.md").write_text("問題なし\n", encoding="utf-8")
        (target / "image.bin").write_bytes(b"\x00\x01\x02")
        code, out, err = self.run_main(
            ["--words", str(self.words), str(target)])
        self.assertEqual(code, 0)
        self.assertIn("混入0件", out)
        self.assertIn("image.bin", err)

    def test_directory_symlink_cycle_terminates(self):
        target = self.dir / "target"
        target.mkdir()
        (target / "ok.md").write_text("問題なし\n", encoding="utf-8")
        (target / "loop").symlink_to(target, target_is_directory=True)
        code, out, err = self.run_main(
            ["--words", str(self.words), str(target)])
        self.assertEqual(code, 0)
        self.assertIn("混入0件", out)

    def test_broken_symlink_target_exits_three(self):
        broken = self.dir / "broken.md"
        broken.symlink_to(self.dir / "missing.md")
        code, out, err = self.run_main(
            ["--words", str(self.words), str(broken)])
        self.assertEqual(code, 3)
        self.assertIn("検査不完全", out)

    def test_no_target_exits_two(self):
        code, _, _ = self.run_main(["--words", str(self.words)])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
