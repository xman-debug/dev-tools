"""html_check CLI の回帰テスト。"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
CLI = ROOT / "html_check.py"
CLEAN = """<!doctype html>
<html lang="ja">
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>確認用</title>
<style>body { padding-top: env(safe-area-inset-top); }</style>
</head>
<body>TEST_CONTENT</body>
</html>
"""


class HtmlCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT, prefix="html-check-tests-")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def fixture(self, body="", *, source=CLEAN, name="fixture.html"):
        path = self.directory / name
        path.write_text(source.replace("TEST_CONTENT", body), encoding="utf-8")
        return path

    def run_cli(self, *args, path=None):
        env = dict(os.environ, TMPDIR=str(self.directory), PYTHONIOENCODING="utf-8")
        if path is not None:
            env["PATH"] = path
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *map(str, args)],
            cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=20,
        )

    def json_result(self, *args, status=0, path=None):
        result = self.run_cli(*args, "--json", path=path)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        payload = json.loads(result.stdout)
        return payload["files"][0]["findings"], payload["summary"]

    def test_clean_file_passes_strict(self):
        result = self.run_cli(self.fixture(), "--strict")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertIn("エラー 0 件、警告 0 件、情報 3 件", result.stdout)
        self.assertNotIn("file-size", result.stdout)

    def test_external_script_src(self):
        findings, summary = self.json_result(self.fixture('<script src="https://example.org/x.js"></script>'))
        self.assertEqual(summary["warnings"], 1)
        self.assertEqual(findings[0]["code"], "external-url")
        self.assertEqual(findings[0]["line"], 8)

    def test_external_attribute_and_css_contexts(self):
        path = self.fixture("""
<a href="//example.org">link</a>
<form action="http://example.org"></form>
<img src="data:image/png;base64,AAAA">
<style>
/* @import "https://example.org/comment"; */
@import url("https://example.org/main.css");
@import "local.css";
@import url(data:text/css,a);
p { background: url(//example.org/image); content: "url(https://example.org/text)"; }
</style>
<p style="background: url('http://example.org/style')">https://example.org/prose</p>
<!-- <img src="https://example.org/comment"> -->
<textarea><img src="https://example.org/textarea"></textarea>
""")
        findings, _ = self.json_result(path)
        self.assertEqual(
            [(f["code"], f["line"]) for f in findings if f["level"] == "warning"],
            [("external-url", 9), ("external-url", 10), ("css-import", 14),
             ("css-import", 15), ("external-url", 17), ("external-url", 19)],
        )

    @unittest.skipUnless(shutil.which("node"), "Node.js が必要")
    def test_storage_reports_html_line(self):
        path = self.fixture("""<script
 type="text/javascript">
localStorage.setItem("state", "ready");
sessionStorage.getItem("state");
</script>""")
        findings, _ = self.json_result(path)
        storage = [finding for finding in findings if finding["code"] == "web-storage"]
        self.assertEqual([finding["line"] for finding in storage], [10, 11])
        self.assertIn("The operation is insecure.", storage[0]["message"])

    def test_storage_in_multiline_handler(self):
        path = self.fixture('<button\n onclick=\n "\n localStorage.clear()">確認</button>')
        findings, _ = self.json_result(path)
        self.assertEqual((findings[0]["code"], findings[0]["line"]), ("web-storage", 11))

    def test_secret_families_masked_in_both_formats(self):
        values = [
            "sk-" + "rb9Qwp7Jk4mPLyaB",
            "AQ" + "1Lqpq1H2YkJK0KTlc1gX",
            "ghp_" + "323vXK35wp25pzcV1vJ7q1Q",
            "AKIA" + "12BCDE34FGHI56JK",
            "-----BEGIN EC " + "PRIVATE KEY-----",
            "f18ZW9Q3b6al9BMn",
        ]
        path = self.fixture("\n".join(values[:-1]) + f'\napi_key = "{values[-1]}"')
        for flags in ((), ("--json",)):
            with self.subTest(flags=flags):
                result = self.run_cli(path, *flags)
                self.assertEqual(result.returncode, 1)
                for value in values:
                    self.assertNotIn(value, result.stdout + result.stderr)
                    self.assertIn(value[:4] + "****", result.stdout)
        findings, summary = self.json_result(path, status=1)
        self.assertEqual(summary["errors"], 6)
        self.assertEqual([f["line"] for f in findings if f["code"] == "secret"], list(range(8, 14)))

    def test_placeholders_are_allowed(self):
        path = self.fixture("sk-" + "YOUR_API_KEY_0000 ghp_" + "example123456789000000\napi-key = \"dummy-api-value\" API_KEY: \"xxxxxxxxxxxx\" ")
        _, summary = self.json_result(path, "--strict")
        self.assertEqual(summary["errors"], 0)

    @unittest.skipUnless(shutil.which("node"), "Node.js が必要")
    def test_js_syntax_reports_block_and_line_without_source(self):
        path = self.fixture("""<script>const count = 1;</script>
<script type="application/json">{"value":1}</script>
<script>
const hiddenValue = ;
</script>""")
        findings, _ = self.json_result(path, status=1)
        finding = next(f for f in findings if f["code"] == "js-syntax")
        self.assertEqual(finding["line"], 11)
        self.assertIn("script #3", finding["message"])
        self.assertIn("予期しないトークン", finding["message"])
        self.assertNotIn("hiddenValue", finding["message"])

    @unittest.skipUnless(shutil.which("node"), "Node.js が必要")
    def test_module_syntax_and_no_script_execution(self):
        path = self.fixture("""<script type="module">
export const value = await Promise.resolve(1);
throw new Error("this script must not execute");
</script>""")
        _, summary = self.json_result(path, "--strict")
        self.assertEqual(summary["warnings"], 0)

    def test_node_absent_warns_only_for_inline_javascript(self):
        path = self.fixture("<script>const count = 1;</script>")
        findings, summary = self.json_result(path, path="")
        self.assertEqual(summary["warnings"], 1)
        self.assertEqual([f["code"] for f in findings if f["level"] == "warning"],
                         ["node-unavailable"])
        path = self.fixture('<script type="application/ld+json">{"value":1}</script>')
        _, summary = self.json_result(path, "--strict", path="")
        self.assertEqual(summary["warnings"], 0)

    @unittest.skipUnless(shutil.which("node"), "Node.js が必要")
    def test_js_network_dialogs_and_browser_api_info(self):
        path = self.fixture("""<canvas></canvas><script>
// fetch("https://example.org/");
const text = "localStorage and confirm( and https://example.org/";
fetch("/"); new XMLHttpRequest(); new WebSocket("wss://example.org/");
new EventSource("/events"); navigator.sendBeacon("/");
alert(""); confirm(""); prompt("");
document.querySelector("canvas").getContext("webgl2"); new AudioContext();
</script>""")
        findings, summary = self.json_result(path)
        self.assertEqual(summary["warnings"], 8)
        self.assertEqual(sum(f["code"] == "external-network" for f in findings), 5)
        self.assertEqual(sum(f["code"] == "dialog" for f in findings), 3)
        self.assertIn("Canvas あり、WebGL あり、Web Audio あり",
                      next(f["message"] for f in findings if f["code"] == "web-apis"))

    def test_missing_viewport_warns_and_strict_changes_status(self):
        source = CLEAN.replace('<meta name="viewport" content="width=device-width, initial-scale=1">\n', "")
        path = self.fixture(source=source)
        findings, _ = self.json_result(path)
        self.assertEqual(findings[0]["code"], "missing-viewport")
        self.json_result(path, "--strict", status=1)

    def test_viewport_width_and_document_metadata(self):
        source = CLEAN.replace("width=device-width", "width=375")
        source = source.replace(' lang="ja"', "").replace("<title>確認用</title>", "")
        findings, _ = self.json_result(self.fixture(source=source))
        self.assertEqual({f["code"] for f in findings if f["level"] == "warning"},
                         {"viewport-width", "missing-lang", "missing-title"})

    def test_touch_handlers_and_safe_area(self):
        path = self.fixture('<div ontouchstart="handle(event)"></div>',
                            source=CLEAN.replace("env(safe-area-inset-top)", "0"))
        findings, _ = self.json_result(path)
        self.assertTrue({"touch-without-pointer", "missing-touch-action", "missing-safe-area"}
                        <= {f["code"] for f in findings})
        path = self.fixture('<div style="touch-action: none" ontouchstart="f()" onpointerdown="f()"></div>')
        self.json_result(path, "--strict")

    def test_large_file_size_is_in_bytes(self):
        path = self.fixture("あ" * 700_000)
        findings, _ = self.json_result(path)
        self.assertIn("file-too-large", {f["code"] for f in findings})
        self.assertIn(f"{path.stat().st_size} バイト",
                      next(f["message"] for f in findings if f["code"] == "file-size"))

    def test_json_multiple_files_and_file_error_precedence(self):
        path = self.fixture(source=CLEAN.replace("<title>確認用</title>", ""))
        invalid = self.directory / "invalid.html"
        invalid.write_bytes(b"\xff")
        missing = self.directory / "missing.html"
        result = self.run_cli(path, invalid, self.directory, missing, "--json", "--strict")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, "")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["summary"], {"files": 4, "errors": 3, "warnings": 1, "info": 3})
        for file, code in zip(payload["files"][1:], ("invalid-utf8", "file-unreadable", "file-missing")):
            self.assertEqual(file["findings"][0]["code"], code)
            self.assertIsNone(file["findings"][0]["line"])

    def test_usage_errors(self):
        for args in ((), ("--unknown",)):
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("引数が無効", result.stderr)


if __name__ == "__main__":
    unittest.main()
