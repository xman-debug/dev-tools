import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().with_name("handoff.py")


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=SCRIPT.parent)
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.root = self.workspace / "project"
        self.root.mkdir()
        self.artifact = self.root / "game.html"
        self.artifact.write_bytes(b"<main>game</main>")
        self.store = self.root / "handoff.json"

    def cli(self, *args, code=0):
        process = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8",
            timeout=10, check=False,
        )
        self.assertEqual(process.returncode, code, (process.stdout, process.stderr))
        return process

    def record(self, name, result="pass", *args, env="Linux WebKit / 414×794", code=0):
        return self.cli(
            "record", name, "--environment", env, "--step", "開始ボタンを押す",
            "--result", result, *args, code=code,
        )

    def test_snapshot_record_verify_changed_and_missing(self):
        self.cli("snapshot", "./game.html")
        expected = hashlib.sha256(self.artifact.read_bytes()).hexdigest()
        self.assertEqual(json.loads(self.store.read_bytes())["files"], {"game.html": expected})
        self.record("viewer")

        verified = self.cli("verify")
        self.assertIn("一致：game.html", verified.stdout)
        self.assertIn("合格：viewer", verified.stdout)

        self.artifact.write_bytes(b"<main>updated</main>")
        changed = self.cli("verify", code=1)
        self.assertIn("変更：game.html", changed.stdout)
        self.assertIn("再確認が必要：viewer", changed.stdout)
        payload = json.loads(self.cli("verify", "--json", code=1).stdout)
        self.assertFalse(payload["matches"])
        self.assertEqual(payload["files"][0]["status"], "changed")
        self.assertEqual(payload["results"][0]["result"], "pass")
        self.assertEqual(payload["results"][0]["status"], "recheck")

        self.artifact.unlink()
        self.assertIn("欠落：game.html", self.cli("verify", code=1).stdout)
        payload = json.loads(self.cli("verify", "--json", code=1).stdout)
        self.assertIsNone(payload["files"][0]["actual_sha256"])

    @unittest.skipUnless((SCRIPT.parent.parent / "html-check" / "html_check.py").is_file(), "同梱 html-check 利用不可")
    def test_run_records_checks_and_shows_only_action_items_and_changes(self):
        self.artifact.write_text('''<!doctype html>
<html><head><meta charset="utf-8"><title>確認</title></head>
<body><main><h1>確認</h1></main></body></html>''', encoding="utf-8")
        extra = self.root / "notes.txt"
        extra.write_text("first", encoding="utf-8")
        self.cli("snapshot", "game.html", "notes.txt")
        self.record("manual", "pending", env="mobile Safari")
        first = json.loads(self.cli("run", "game.html", "notes.txt", "--json", code=1).stdout)
        self.assertTrue(first["matches"])
        self.assertEqual({item["name"] for item in first["outstanding"]}, {"manual", "html-check game.html"})
        self.assertIsNone(first["changes"][0]["before"])
        self.assertIn("html-check missing-lang", self.cli("summary", "--short").stdout)
        self.assertIn("mobile Safari", self.cli("summary").stdout)
        self.assertIn("一致：notes.txt", self.cli("verify").stdout)
        extra.write_text("second", encoding="utf-8")
        self.artifact.write_text(self.artifact.read_text(encoding="utf-8").replace(
            "<html>", '<html lang="ja">').replace("</head>",
            '<meta name="viewport" content="width=device-width, initial-scale=1"></head>')
            .replace("</main>", '<script>alert("x");</script></main>'), encoding="utf-8")
        second = json.loads(self.cli("run", "game.html", "notes.txt", "--json", code=1).stdout)
        change = second["changes"][0]
        self.assertIn("snapshot", change["fields"])
        self.assertIsNone(change["issues"]["html-check missing-lang"]["after"])
        self.assertIsNone(change["issues"]["html-check dialog"]["before"])
        self.assertEqual(json.loads(self.cli("diff", "html-check game.html", "--json").stdout)["changes"],
                         second["changes"])

    def test_summary_includes_environments_steps_evidence_and_outstanding(self):
        (self.root / "logs").mkdir()
        (self.root / "logs" / "viewer.log").write_text("ok", encoding="utf-8")
        self.cli("snapshot", "game.html")
        self.record("viewer", "pass", "--evidence", "logs/viewer.log")
        self.record("mobile", "pending", env="mobile Safari")
        self.record("other", "fail")

        summary = self.cli("summary").stdout
        results, outstanding = summary.split("## 残件\n")
        self.assertIn("mobile Safari", results)
        self.assertIn("Linux WebKit / 414×794", results)
        self.assertIn("開始ボタンを押す", results)
        self.assertIn("logs/viewer.log", results)
        self.assertIn("不合格", results)
        self.assertIn("mobile", outstanding)
        self.assertNotIn("other", outstanding)
        self.assertNotIn("viewer", outstanding)

        self.artifact.write_bytes(b"updated")
        payload = json.loads(self.cli("summary", "--json").stdout)
        self.assertEqual({item["status"] for item in payload["outstanding"]}, {"pending", "recheck"})
        self.assertIn("再確認が必要", self.cli("summary").stdout.split("## 残件\n")[1])

    def test_record_rejects_changed_snapshot_and_new_pass_clears_outstanding(self):
        self.cli("snapshot", "game.html")
        self.record("viewer")
        self.record("mobile", "pending")
        self.artifact.write_bytes(b"updated")
        previous = self.store.read_bytes()
        self.assertIn("snapshot", self.record("viewer", code=2).stderr)
        self.assertEqual(self.store.read_bytes(), previous)

        self.cli("snapshot", "game.html")
        self.assertIn("再確認が必要：viewer", self.cli("verify").stdout)
        self.record("viewer")
        self.record("mobile")
        payload = json.loads(self.cli("summary", "--json").stdout)
        self.assertEqual(payload["outstanding"], [])
        self.assertEqual(len(json.loads(self.store.read_bytes())["records"]), 4)

    def test_multiple_files_share_snapshot_and_unchanged_snapshot_preserves_pass(self):
        (self.root / "image.png").write_bytes(b"image")
        self.cli("snapshot", "game.html", "image.png")
        self.record("viewer")
        self.cli("snapshot", "image.png", "./game.html", "image.png")
        self.assertIn("合格：viewer", self.cli("verify").stdout)
        (self.root / "image.png").write_bytes(b"updated")
        verified = self.cli("verify", code=1).stdout
        self.assertIn("一致：game.html", verified)
        self.assertIn("変更：image.png", verified)
        self.assertIn("再確認が必要：viewer", verified)

    def test_rejects_outside_paths_and_symbolic_links(self):
        outside = self.workspace / "outside.txt"
        outside.write_bytes(b"outside")
        (self.root / "link").symlink_to(outside)
        (self.root / "folder").symlink_to(self.workspace, target_is_directory=True)
        (self.root / "local-link").symlink_to(self.artifact.name)
        self.cli("snapshot", "game.html")
        original = self.store.read_bytes()
        for name in ("../outside.txt", str(outside), "link", "folder/outside.txt", "local-link"):
            with self.subTest(name=name):
                self.assertIn("エラー", self.cli("snapshot", name, code=2).stderr)
                self.assertIn("エラー", self.record("viewer", "pass", "--evidence", name, code=2).stderr)
        self.assertEqual(self.store.read_bytes(), original)
        self.artifact.unlink()
        self.artifact.symlink_to(outside)
        self.assertIn("シンボリックリンク", self.cli("verify", code=2).stderr)
        self.assertIn("シンボリックリンク", self.cli("summary", code=2).stderr)

    def test_store_symlink_and_malformed_data_are_rejected(self):
        target = self.workspace / "unrelated.json"
        target.write_bytes(b"untouched")
        self.store.symlink_to(target)
        self.assertIn("シンボリックリンク", self.cli("snapshot", "game.html", code=2).stderr)
        self.assertEqual(target.read_bytes(), b"untouched")
        self.store.unlink()
        self.store.write_text('{"files":{"../outside.txt":"' + "0" * 64 + '"},"records":[]}',
                              encoding="utf-8")
        self.assertIn("相対ファイルパス", self.cli("verify", code=2).stderr)

    def test_usage_errors(self):
        self.assertIn("使い方", self.cli("snapshot", code=2).stderr)
        self.assertIn("先に snapshot", self.cli("verify", code=2).stderr)
        (self.root / "directory").mkdir()
        self.assertIn("通常ファイル", self.cli("snapshot", "directory", code=2).stderr)
        self.cli("snapshot", "game.html")
        self.assertIn("使い方", self.record("viewer", "unknown", code=2).stderr)
        self.assertIn("ファイルが見つかりません",
                      self.record("viewer", "pass", "--evidence", "missing.log", code=2).stderr)

    def test_concurrent_records_are_preserved(self):
        self.cli("snapshot", "game.html")
        names = ["viewer", "other", "mobile", "audio"]
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            list(pool.map(self.record, names))
        payload = json.loads(self.cli("summary", "--json").stdout)
        self.assertEqual({item["name"] for item in payload["results"]}, set(names))


if __name__ == "__main__":
    unittest.main()
