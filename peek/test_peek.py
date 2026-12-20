import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent
PEEK = WORKSPACE / "peek.py"


class PeekTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=WORKSPACE)
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def run_peek(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(PEEK), *map(str, args)],
            cwd=self.directory,
            capture_output=True,
            encoding="utf-8",
            timeout=5,
        )

    def inspect(self, name, contents, status=0):
        path = self.directory / name
        original = contents.encode("utf-8") if isinstance(contents, str) else contents
        path.write_bytes(original)
        result = self.run_peek(name)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertEqual(path.read_bytes(), original)
        if status == 0:
            self.assertEqual(result.stderr, "")
        else:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
        for stream in (result.stdout, result.stderr):
            self.assertLessEqual(len(stream.splitlines()), 20)
            self.assertTrue(all(len(line) <= 100 for line in stream.splitlines()))
        return result.stdout

    def test_html_structure_and_inline_functions(self):
        output = self.inspect("sample.HTML", """
            <!doctype html><html><head><title>確認 &amp; 手順</title>
            <script type="application/ld+json">{"note":"function metadata() {}"}</script>
            <script src="never-fetch-this.js">function ignored() {}</script>
            </head><body><main><h1>見出し</h1><img src="a.png"><form></form></main>
            <script type="module">
            // function commented() {}
            /* function blocked() {} */
            const text = "function quoted() {}";
            async function render() {}
            function*items() {}
            const update = function () {};
            const submit = async (event) => {};
            const handlers = { onClick: e => e };
            </script></body></html>
        """)
        for text in ("確認 & 手順", "深さの目安", "<html> 1", "<body> 1", "main=1",
                     "h1=1", "img=1", "form=1", "JS関数 5件",
                     "インライン 1 / 外部参照 1"):
            self.assertIn(text, output)
        for name in ("render", "items", "update", "submit", "onClick"):
            self.assertIn(f"  {name}", output.splitlines())
        for name in ("metadata", "ignored", "commented", "blocked", "quoted"):
            self.assertNotIn(name, output)

    def test_json_nested_keys_counts_and_types(self):
        output = self.inspect("sample.json", '\ufeff{"items":[{"id":1},2],"ok":true}')
        for row in ('ルート object (2キー)', '  "items" array (2要素)', '  "ok" boolean',
                    '  "items" / [0] object (1キー)', '  "items" / [1] number'):
            self.assertIn(row, output.splitlines())
        self.assertIn('  [0] / "id" number',
                      self.inspect("array.json", '[{"id":1}]').splitlines())
        self.assertIn("ルート null", self.inspect("scalar.json", "null"))

    def test_csv_quoted_records_and_numeric_statistics(self):
        output = self.inspect("sample.csv", '\ufeffname,score,notes\r\n'
                              '"A,B",2,"a\r\nb"\r\nB,4,\r\nC,NaN\r\n'
                              'D,,,extra\r\n\r\n')
        self.assertIn("列 3 / データ行 4 / 列数の不一致 2行", output)
        self.assertIn('"score" / 空欄 1 / 数値 2 / 最小 2 / 最大 4 / 平均 3', output)
        self.assertIn('"notes" / 空欄 3 / 数値 0', output)
        self.assertIn("列 0 / データ行 0", self.inspect("empty.csv", ""))
        extremes = self.inspect("extreme.csv", "n\n1.7e308\n-1.7e308\n")
        self.assertIn("平均 0", extremes)

    def test_text_counts_types_and_first_examples(self):
        output = self.inspect("sample.log", "INFO started\nERROR ValueError: first\n"
                              "ValueError: second\n[error] failed\nFATAL stopped\n"
                              "warning: retry\n")
        self.assertIn("行 6 / エラー該当 4行 / 3種類", output)
        self.assertIn("ValueError 2件 (行 2) ERROR ValueError: first", output)
        self.assertNotIn("second", output)
        self.assertIn("ERROR 1件 (行 4)", output)
        self.assertIn("FATAL 1件 (行 5)", output)
        self.assertIn("エラー該当 0行", self.inspect("plain", "some ordinary text\n"))

    def test_javascript_functions_classes_and_module_statements(self):
        output = self.inspect("sample.MJS", '\ufeff#!/usr/bin/env node\r\n'
                              'import { item, other as alias }\r\n from "./data.js";\n'
                              'import "./setup.js"; export { item, alias };\n'
                              'export * from "./more.js";\n'
                              'export default class Page extends Base {}\n'
                              'const Widget = class {};\n'
                              'export async function render() {}\n'
                              'const items = function* () {}; const submit = e => e;\n'
                              'const here = import.meta.url; import("./lazy.js");\n'
                              'const markers = { import: true, export() {} };\n'
                              'const text = `class Hidden {} export default 3`;\n'
                              'const pattern = /[{}]function regexHidden()|export default/;\n'
                              '/* export default class Commented {} */ // import "fake"')
        self.assertIn("行 14", output.splitlines())
        self.assertIn("import 2件 / export 4件", output)
        self.assertIn("関数 3件", output)
        self.assertIn("クラス 2件", output)
        for row in ("関数 render", "関数 items", "関数 submit", "クラス Page", "クラス Widget"):
            self.assertIn(f"  {row}", output.splitlines())
        for name in ("Hidden", "regexHidden", "Commented"):
            self.assertNotIn(name, output)
        self.assertIn("行 0", self.inspect("empty.js", ""))

    def test_css_rules_and_selector_lists(self):
        output = self.inspect("sample.CSS", '''@charset "UTF-8";
@import url("base.css"); /* fake { @media {} } */
.banner/**/.featured,\n[data-label="{a,b}"], :is(.one, .two), .a\\,b {
  content: "} @keyframes fake {";
  --sample: { ignored { blue } };
  & > .child { color: blue; }
  @media (width > 20rem) { &.wide { color: green; } }
}
@supports (display: grid) { @MEDIA screen, print { .grid { display: grid; } } }
@keyframes fade { from, 50% { opacity: 0; } to { opacity: 1; } }
@font-face { font-family: "demo"; src: url(demo.woff2); }
''')
        self.assertIn("行 12", output.splitlines())
        self.assertIn("@media 2件 / @keyframes 1件", output)
        self.assertIn("セレクタ 7件", output)
        for selector in ('.banner.featured', '[data-label="{a,b}"]', ':is(.one, .two)',
                         r'.a\,b', '& > .child', '&.wide', '.grid'):
            self.assertIn(f"  セレクタ {selector}", output.splitlines())
        self.assertIn("セレクタ 0件", self.inspect("empty.css", "/* comment */"))

    def test_python_ast_for_nested_definitions_and_imports(self):
        output = self.inspect("sample.PY", '\ufeff"""def hidden(): pass"""\r\n'
                              'import os as operating_system, sys\r'
                              'from . import util\n'
                              'class Worker:\n'
                              '    async def run(self):\n'
                              '        from ..pkg import (first as alias,\n'
                              '                           second)\n'
                              '        def nested(): pass\n'
                              'def last(): pass')
        self.assertIn("行 9", output.splitlines())
        self.assertIn("関数 3件", output)
        self.assertIn("クラス 1件", output)
        self.assertIn("インポート 3件", output)
        self.assertEqual(output.splitlines()[5:], [
            "  関数 run", "  関数 nested", "  関数 last", "  クラス Worker",
            "  インポート import os as operating_system, sys", "  インポート from . import util",
            "  インポート from ..pkg import first as alias, second",
        ])
        self.inspect("broken.py", "def broken(:", status=1)

    def test_source_formats_share_output_limits(self):
        for extension, make_item in (
            ("js", lambda name: f"function {name}() {{}}\n"),
            ("css", lambda name: f".{name} {{ color: red; }}\n"),
            ("py", lambda name: f"def {name}(): pass\n"),
        ):
            with self.subTest(extension=extension):
                source = make_item("long" * 30)
                source += "".join(make_item(f"item{i}") for i in range(29))
                output = self.inspect(f"large.{extension}", source).splitlines()
                omitted = 15 if extension == "css" else 16
                self.assertEqual(len(output), 20)
                self.assertEqual(output[-1], f"省略 {omitted}項目 / 短縮 1行")

    def test_output_limits_and_omission_counts(self):
        entries = {str(index): index for index in range(30)}
        entries["0\x1b\u2028" + "長" * 200] = 0
        entries = dict(reversed(list(entries.items())))
        output = self.inspect("wide.json", json.dumps(entries))
        lines = output.splitlines()
        self.assertEqual(len(lines), 20)
        self.assertEqual(lines[-1], "省略 14項目 / 短縮 1行")
        self.assertNotIn("\x1b", output)
        self.assertNotIn("\u2028", output)
        self.assertIn("…", output)
        output = self.inspect("long.log", "ERROR " + "x" * 2048)
        self.assertIn("省略 0項目 / 短縮 1行", output)

    def test_input_errors(self):
        self.inspect("broken.json", "{", status=1)
        self.inspect("nonstandard.json", "[NaN]", status=1)
        self.inspect("broken.csv", 'name\n"unclosed', status=1)
        self.inspect("bad.txt", b"\xff", status=1)
        self.assertEqual(self.run_peek("missing.txt").returncode, 1)
        self.assertEqual(self.run_peek(".").returncode, 1)

    def test_usage(self):
        self.assertEqual(self.run_peek().returncode, 2)
        self.assertEqual(self.run_peek("a", "b").returncode, 1)
        result = self.run_peek("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("python3 peek.py FILE", result.stdout)
        (self.directory / "--help").write_text("ERROR test", encoding="utf-8")
        self.assertIn("ERROR 1件", self.run_peek("--", "--help").stdout)

    def test_batch_symbol_search_includes_matches_after_unmatched_files(self):
        names = [f"module{index}.py" for index in range(8)]
        for name in names:
            (self.directory / name).write_text("def unrelated():\n    pass\n", encoding="utf-8")
        (self.directory / names[-1]).write_text("\n\ndef wanted():\n    pass\n", encoding="utf-8")
        result = self.run_peek(*names, "--symbol", "wanted")
        self.assertEqual(result.returncode, 0)
        self.assertIn(f"== {names[-1]} ==", result.stdout)
        self.assertIn("wanted", result.stdout)
        self.assertIn("(行 3)", result.stdout)
        self.assertIn("一致なし 7ファイル", result.stdout)


if __name__ == "__main__":
    unittest.main()
