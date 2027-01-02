import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import register


class RegisterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "watchlist.json"
        env = patch.dict(os.environ,
                         {"WEBHOOK_RELAY_STATE_DIR": self.dir.name})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.dir.cleanup)

    def read_registry(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_add_registers_without_baseline(self):
        register.main(["add", "owner/repo#1", "--chat", "chat-1"])
        watches = self.read_registry()["watches"]
        self.assertEqual(len(watches), 1)
        self.assertEqual(watches[0]["repo"], "owner/repo")
        self.assertEqual(watches[0]["pr"], 1)
        self.assertEqual(watches[0]["target_chat"], "chat-1")
        self.assertNotIn("baseline", watches[0])

    def test_add_replaces_previous(self):
        register.main(["add", "owner/repo#1", "--chat", "chat-1"])
        register.main(["add", "owner/other#2", "--chat", "chat-2"])
        watches = self.read_registry()["watches"]
        self.assertEqual(len(watches), 1)
        self.assertEqual(watches[0]["repo"], "owner/other")
        self.assertEqual(watches[0]["pr"], 2)

    def test_remove_and_list(self):
        register.main(["add", "owner/repo#1", "--chat", "chat-1"])
        register.main(["remove", "owner/repo#1"])
        self.assertEqual(self.read_registry()["watches"], [])
        self.assertEqual(register.main(["list"]), 0)

    def test_parse_target_rejects_invalid(self):
        for bad in ("/repo#1", "owner/#1", "a/b/c#1", "owner/repo#0",
                    "owner/repo#²", "owner/repo", "../repo#1"):
            with self.assertRaises(SystemExit, msg=bad):
                register.parse_target(bad)
        self.assertEqual(register.parse_target("owner/repo#12"),
                         ("owner/repo", 12))

    def test_list_with_entry_and_remove_missing(self):
        register.main(["add", "owner/repo#1", "--chat", "chat-1"])
        self.assertEqual(register.main(["list"]), 0)
        # 存在しない対象の解除は、既存の登録を変えずに終わる
        register.main(["remove", "owner/other#9"])
        watches = self.read_registry()["watches"]
        self.assertEqual(len(watches), 1)
        self.assertEqual(watches[0]["pr"], 1)

    def test_corrupt_registry_raises_and_keeps_file(self):
        self.path.write_text("{壊れたJSON", encoding="utf-8")
        with self.assertRaises(ValueError):
            register.main(["add", "owner/repo#1", "--chat", "chat-1"])
        self.assertEqual(self.path.read_text(encoding="utf-8"),
                         "{壊れたJSON")

    def test_save_failure_keeps_registry_and_leaves_no_tmp(self):
        register.main(["add", "owner/repo#1", "--chat", "chat-1"])
        before = self.path.read_text(encoding="utf-8")
        with patch.object(register.os, "replace",
                          side_effect=OSError("置換失敗")):
            with self.assertRaises(OSError):
                register.main(["add", "owner/other#2",
                               "--chat", "chat-2"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        leftovers = [p.name for p in Path(self.dir.name).iterdir()
                     if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_registry_path_uses_state_dir_env(self):
        self.assertEqual(register.registry_path(), self.path)

    def test_add_rejects_non_positive_days(self):
        with self.assertRaises(SystemExit):
            register.main(["add", "owner/repo#1", "--chat", "chat-1",
                           "--days", "0"])
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
