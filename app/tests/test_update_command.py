import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class UpdateCommandTest(unittest.TestCase):
    """本物の update.command を、使い捨ての HOME の中で動かす。"""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        seed, origin = self.home / "seed", self.home / "origin.git"
        (seed / "app").mkdir(parents=True)
        for name in ("update.command", ".gitignore", "app/config.py"):
            shutil.copy(REPO / name, seed / name)
        self.git(seed, "init", "-q", "-b", "main")
        self.commit(seed, "1")
        self.git(self.home, "clone", "-q", "--bare", str(seed), str(origin))
        self.mac = self.home / "dev/mercari-auto-discount"
        self.git(self.home, "clone", "-q", str(origin), str(self.mac))
        # 新しい版では update.command 自身も変わる
        with open(seed / "update.command", "a") as f:
            f.write("echo 新しい版の行\n")
        self.commit(seed, "2")
        self.git(seed, "push", "-q", str(origin), "main")
        # Python と pip は何もしない代わりを置く
        for path in (
            self.home / ".pyenv/versions/3.10.13/bin/python",
            self.mac / "app/.venv/bin/python",
            self.mac / "app/.venv/bin/pip",
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/bash\nexit 0\n")
            path.chmod(0o755)
        self.config = self.mac / "app/config.py"
        self.original = self.config.read_text()

    def git(self, cwd, *args):
        who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        return subprocess.run(
            ["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, cwd, message):
        self.git(cwd, "add", "-A")
        self.git(cwd, "commit", "-q", "-m", message)

    def update(self):
        return subprocess.run(
            ["/bin/bash", str(self.mac / "update.command")],
            env={**os.environ, "HOME": str(self.home)},
            input="\n",
            capture_output=True,
            text=True,
        )

    def is_latest(self):
        return self.git(self.mac, "rev-parse", "HEAD") == self.git(
            self.mac, "rev-parse", "origin/main"
        )

    def backups(self, name):
        return list(self.mac.glob(f"update_backup/*/{name}"))

    def test_updates_without_backup_when_nothing_was_changed(self):
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.is_latest())
        self.assertNotIn("新しい版の行", r.stdout)
        self.assertFalse((self.mac / "update_backup").exists())

    def test_keeps_a_copy_of_changes_and_leaves_untracked_files(self):
        self.config.write_text("手元の文")
        launcher = self.mac / "update.command"
        launcher.write_text(launcher.read_text() + "# 手元\n")
        kept = ("app/sale_comment.txt", "app/profile/Cookies", "app/log/1.log")
        for name in kept:
            (self.mac / name).parent.mkdir(parents=True, exist_ok=True)
            (self.mac / name).write_text("残す")
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.is_latest())
        self.assertEqual(self.config.read_text(), self.original)
        self.assertEqual([p.read_text() for p in self.backups("app/config.py")], ["手元の文"])
        self.assertEqual(len(self.backups("update.command")), 1)
        self.assertEqual([(self.mac / n).read_text() for n in kept], ["残す"] * 3)

    def test_keeps_a_copy_of_a_change_committed_locally(self):
        self.config.write_text("手元のコミット")
        self.commit(self.mac, "local")
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            [p.read_text() for p in self.backups("app/config.py")], ["手元のコミット"]
        )
        self.assertIn("update-backup-", self.git(self.mac, "branch"))

    def test_keeps_a_copy_of_an_untracked_file_the_new_version_replaces(self):
        seed = self.home / "seed"
        (seed / "app/新しい.txt").write_text("配る中身")
        self.commit(seed, "3")
        self.git(seed, "push", "-q", str(self.home / "origin.git"), "main")
        (self.mac / "app/新しい.txt").write_text("手元の中身")
        r = self.update()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.mac / "app/新しい.txt").read_text(), "配る中身")
        self.assertEqual([p.read_text() for p in self.backups("app/新しい.txt")], ["手元の中身"])

    def test_stops_and_keeps_changes_when_the_copy_fails(self):
        self.config.write_text("手元の文")
        (self.mac / "update_backup").write_text("フォルダを作れなくする")
        r = self.update()
        self.assertEqual(r.returncode, 1)
        self.assertIn("更新せずに止めました", r.stdout)
        self.assertEqual(self.config.read_text(), "手元の文")
        self.assertFalse(self.is_latest())
