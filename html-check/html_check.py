"""単一 HTML ファイルをオフラインで静的チェックする。"""

import argparse
from bisect import bisect_left
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


MAX_SIZE = 2 * 1024 * 1024
EXTERNAL_URL = re.compile(r"^(?:https?://|//)", re.I)
KEY_ASSIGNMENT = re.compile(
    r"""\bapi[_-]?key['"]?\s*[:=]\s*(['"])(?P<value>[^'"\r\n]{12,})\1""", re.I
)
KEY_TOKEN = re.compile(
    r"(?<![\w-])(?:sk-[\w-]{12,}|AQ[\w+/=-]{18,}|ghp_[\w]{20,}|"
    r"AKIA[A-Z0-9]{16}(?![A-Z0-9])|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----)",
    re.ASCII,
)
PLACEHOLDER = re.compile(r"your_|example|dummy|xxxx", re.I)
RAW_ATTRIBUTE = re.compile(
    r"""([^\s/=>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?"""
)
QUOTED = r""" "(?:\\[\s\S]|[^"\\])*" | '(?:\\[\s\S]|[^'\\])*' """
JS_NON_CODE = re.compile(
    r"//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|" + QUOTED + r"|`(?:\\[\s\S]|[^`\\])*`",
    re.X,
)
CSS_TOKENS = re.compile(
    r"""(?P<comment>/\*[\s\S]*?(?:\*/|\Z))
    |(?P<import>@import\b\s*(?:(?:url\(\s*)?["'][^"']*["']\s*\)?|url\([^)]*\)|[^;\s]+))
    |(?P<url>\burl\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\))
    |(?P<safe_area>\benv\(\s*safe-area-inset-(?:top|right|bottom|left)\b)
    |(?P<touch_action>(?<![\w-])touch-action\s*:)
    |(?: """ + QUOTED + r""" )
    """,
    re.I | re.X,
)
JS_CHECKS = (
    (r"\b(?:fetch\s*\(|XMLHttpRequest\b|WebSocket\s*\(|EventSource\s*\(|"
     r"navigator\s*\.\s*sendBeacon\s*\()",
     "external-network", "JavaScript にネットワーク API の使用があります。"),
    (r"\b(?:localStorage|sessionStorage)\b",
     "web-storage", "一部のアプリ内ビューアでは「The operation is insecure.」が発生し保存できない場合があります。保存には代替手段が必要です。"),
    (r"\b(?:alert|confirm|prompt)\s*\(",
     "dialog", "ダイアログの使用はアプリ内ビューアでの操作性を下げます。"),
)
JS_CHECKS = tuple((re.compile(pattern), code, message) for pattern, code, message in JS_CHECKS)
TOUCH_EVENT = re.compile(r"""(?:^on|['"])touch(?:start|move|end|cancel)(?=$|['"])""", re.I)
POINTER_EVENT = re.compile(
    r"""(?:^on|['"])(?:pointer(?:down|move|up|cancel|over|out|enter|leave|rawupdate)"""
    r"""|(?:got|lost)pointercapture)(?=$|['"])""", re.I,
)
HANDLER = re.compile(
    r"""\b(?:addEventListener|removeEventListener)\s*\(\s*(?P<quote>['"])(?P<event>\w+)(?P=quote)"""
    r"""|\bon(?:touch|pointer|gotpointer|lostpointer)\w+\s*=(?!=)""", re.I,
)
JS_MIME_SUFFIXES = {"javascript", "ecmascript", "x-javascript", "x-ecmascript", "jscript", "livescript"}
JS_MIME_TYPES = {
    f"{prefix}/{suffix}"
    for prefix in ("text", "application")
    for suffix in JS_MIME_SUFFIXES
} | {"text/javascript1.0", "text/javascript1.1", "text/javascript1.2",
     "text/javascript1.3", "text/javascript1.4", "text/javascript1.5"}
JS_DIAGNOSTICS = {
    "Unexpected token": "予期しないトークン",
    "Unexpected identifier": "予期しない識別子",
    "Unexpected end of input": "入力が途中で終了",
    "Unexpected string": "予期しない文字列",
    "Unexpected number": "予期しない数値",
    "Invalid or unexpected token": "無効または予期しないトークン",
    "Invalid regular expression": "無効な正規表現",
    "Invalid left-hand side": "不正な代入先",
    "Missing initializer": "初期化式がありません",
    "Missing catch or finally": "catch または finally がありません",
    "missing )": "閉じ括弧がありません",
    "Identifier ": "識別子が重複しています",
    "Cannot use import statement outside a module": "モジュール以外での import 文",
}


@dataclass
class Finding:
    level: str
    code: str
    line: int | None
    message: str


def secret_spans(source):
    named = [(m.start("value"), m.end("value")) for m in KEY_ASSIGNMENT.finditer(source)
             if not PLACEHOLDER.search(m["value"])]
    spans = named + [(m.start(), m.end()) for m in KEY_TOKEN.finditer(source)
                     if not PLACEHOLDER.search(m[0])]
    return merge_spans(spans)


def merge_spans(spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def redact(source, spans):
    parts = []
    previous = 0
    for start, end in spans:
        parts.append(source[previous:start] + source[start:start + 4] + "****")
        previous = end
    return "".join(parts) + source[previous:]


def external_url(value):
    return EXTERNAL_URL.match(value.translate({9: None, 10: None, 13: None}).strip())


def line_at(source, first_line, offset):
    return first_line + source.count("\n", 0, offset)


def newline_offsets(source):
    return [match.start() for match in re.finditer("\n", source)]


class HTMLChecks(HTMLParser):
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "title", "xmp", "iframe",
                              "noembed", "noframes")

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.findings = []
        self.has_title = False
        self.html_line = None
        self.has_lang = False
        self.viewport_line = None
        self.device_width = False
        self.touch_line = None
        self.pointer_line = None
        self.touch_action = False
        self.safe_area = False
        self.canvas = False
        self.webgl = False
        self.webaudio = False
        self.script_count = 0
        self.style_count = 0
        self.scripts = []
        self.block = None
        self.block_data = []

    def add(self, level, code, line, message):
        self.findings.append(Finding(level, code, line, message))

    def handle_starttag(self, tag, attrs):
        line, _ = self.getpos()
        attributes = dict(attrs)
        if tag == "html" and self.html_line is None:
            self.html_line = line
            self.has_lang = "lang" in attributes
        elif tag == "title":
            self.has_title = True
        elif tag == "meta" and (attributes.get("name") or "").strip().lower() == "viewport":
            if self.viewport_line is None:
                self.viewport_line = line
            content = attributes.get("content") or ""
            self.device_width |= bool(re.search(
                r"(?:^|[,;])\s*width\s*=\s*device-width\s*(?=[,;]|$)", content, re.I
            ))
        elif tag == "canvas":
            self.canvas = True
        elif tag == "style":
            self.style_count += 1
            self.block = ("style", False, line + self.get_starttag_text().count("\n"))
        elif tag == "script" and "src" not in attributes:
            self.script_count += 1
            kind = (attributes.get("type") or "").strip().lower()
            if kind in ("", "module") or kind.split(";", 1)[0].strip() in JS_MIME_TYPES:
                self.block = ("script", kind == "module", line + self.get_starttag_text().count("\n"))

        raw_tag = self.get_starttag_text()
        attr_start = re.match(r"<[^\s/>]+", raw_tag).end()
        raw_attrs = list(RAW_ATTRIBUTE.finditer(raw_tag, attr_start))
        aligned = [m[1].lower() for m in raw_attrs] == [name for name, _ in attrs]
        for index, (name, value) in enumerate(attrs):
            attr_line = value_line = line
            if aligned:
                raw_attr = raw_attrs[index]
                attr_line = line_at(raw_tag, line, raw_attr.start())
                if raw_attr.lastindex > 1:
                    value_line = line_at(raw_tag, line, raw_attr.start(raw_attr.lastindex))
            value = value or ""
            if name in ("src", "href", "action") and external_url(value):
                self.add("warning", "external-url", attr_line, f"{name} 属性に外部 URL があります。")
            elif name == "style":
                self.check_css(value, value_line)
            elif name.startswith("on"):
                self.record_event(name, attr_line)
                self.check_js(value, value_line)
            elif name in ("src", "href", "action") and value.strip().lower().startswith("javascript:"):
                prefix, source = value.split(":", 1)
                self.check_js(source, value_line + prefix.count("\n"))

    def handle_endtag(self, tag):
        if not self.block or tag != self.block[0]:
            return
        tag, module, first_line = self.block
        data = "".join(self.block_data)
        self.block = None
        self.block_data.clear()
        if tag == "style":
            self.check_css(data, first_line)
        else:
            self.check_js(data, first_line)
            self.scripts.append((self.script_count, first_line, module, data))

    def handle_data(self, data):
        if self.block:
            self.block_data.append(data)

    def record_event(self, event, line):
        if self.touch_line is None and TOUCH_EVENT.fullmatch(event):
            self.touch_line = line
        if self.pointer_line is None and POINTER_EVENT.fullmatch(event):
            self.pointer_line = line

    def check_css(self, source, first_line):
        newlines = newline_offsets(source)
        for match in CSS_TOKENS.finditer(source):
            kind = match.lastgroup
            if kind == "safe_area":
                self.safe_area = True
            elif kind == "touch_action":
                self.touch_action = True
            elif kind in ("import", "url"):
                value = re.sub(r"^(?:@import\s*)?(?:url\(\s*)?", "", match[0], flags=re.I)
                value = value.lstrip("'\042")
                line = first_line + bisect_left(newlines, match.start())
                if kind == "import" and not value.lower().startswith("data:"):
                    self.add("warning", "css-import", line, "CSS に @import があります。")
                elif kind == "url" and external_url(value):
                    self.add("warning", "external-url", line, "CSS の url() に外部 URL があります。")

    def check_js(self, source, first_line):
        newlines = newline_offsets(source)
        code = JS_NON_CODE.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), source)
        for pattern, check_code, message in JS_CHECKS:
            for match in pattern.finditer(code):
                self.add("warning", check_code, first_line + bisect_left(newlines, match.start()), message)
        for match in HANDLER.finditer(source):
            if code[match.start()].isspace():
                continue
            event = f'on{match["event"]}' if match["event"] else match[0].split("=")[0].strip()
            self.record_event(event, first_line + bisect_left(newlines, match.start()))
        self.touch_action |= bool(re.search(r"\btouchAction\b", code))
        for match in re.finditer(r"""\bsetProperty\s*\(\s*['"]touch-action['"]""", source):
            if not code[match.start()].isspace():
                self.touch_action = True
        self.webgl |= bool(re.search(
            r"\b(?:WebGLRenderingContext|WebGL2RenderingContext)\b", code
        ))
        self.canvas |= bool(re.search(r"\b(?:HTMLCanvasElement|OffscreenCanvas)\b", code))
        for match in re.finditer(
            r"""\bgetContext\s*\(\s*['"](?P<kind>2d|bitmaprenderer|webgl2?|experimental-webgl)['"]""",
            source,
        ):
            if not code[match.start()].isspace():
                self.canvas = True
                self.webgl |= "webgl" in match["kind"]
        self.webaudio |= bool(re.search(
            r"\b(?:webkitAudioContext|AudioContext|OfflineAudioContext|webkitOfflineAudioContext|AudioWorklet)\b",
            code,
        ))

    def finish(self, size):
        if self.viewport_line is None:
            self.add("warning", "missing-viewport", None, "viewport の meta 要素がありません。")
        elif not self.device_width:
            self.add("warning", "viewport-width", self.viewport_line,
                     "viewport に width=device-width がありません。")
        if not self.has_title:
            self.add("warning", "missing-title", None, "title 要素がありません。")
        if not self.has_lang:
            self.add("warning", "missing-lang", self.html_line, "html 要素に lang 属性がありません。")
        if self.touch_line is not None and self.pointer_line is None:
            self.add("warning", "touch-without-pointer", self.touch_line,
                     "タッチハンドラーがありますが、Pointer Events のハンドラーがありません。")
        handler_lines = [line for line in (self.touch_line, self.pointer_line) if line is not None]
        if handler_lines and not self.touch_action:
            self.add("warning", "missing-touch-action", min(handler_lines), "touch-action がありません。")
        if size > MAX_SIZE:
            self.add("warning", "file-too-large", None, "ファイルサイズが 2 MiB を超えています。")
        if not self.safe_area:
            self.add("info", "missing-safe-area", None, "env(safe-area-inset-*) がありません。")
        self.add("info", "file-size", None, f"ファイルサイズ {size} バイト。")
        self.add("info", "inline-blocks", None,
                 f"インライン script {self.script_count} 件、style {self.style_count} 件。")
        presence = "、".join(f"{name} {'あり' if present else 'なし'}" for name, present in (
            ("Canvas", self.canvas), ("WebGL", self.webgl), ("Web Audio", self.webaudio)
        ))
        self.add("info", "web-apis", None, presence + "。")


def check_syntax(parser, node):
    if not parser.scripts:
        return
    if node is None:
        parser.add("warning", "node-unavailable", None,
                   "Node.js が見つからず、インライン JavaScript の構文を確認できませんでした。")
        return
    first_line = None
    try:
        with tempfile.TemporaryDirectory(prefix="html-check-") as directory:
            for index, first_line, module, source in parser.scripts:
                script = Path(directory) / ("inline.mjs" if module else "inline.cjs")
                script.write_text(source, encoding="utf-8")
                try:
                    result = subprocess.run(
                        [node, "--check", str(script)], stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                        env={"LC_ALL": "C"}, timeout=10,
                    )
                except subprocess.TimeoutExpired:
                    parser.add("warning", "node-check-failed", first_line,
                               f"script #{index} の構文チェックがタイムアウトしました。")
                    continue
                if result.returncode == 0:
                    continue
                diagnostics = result.stderr.decode("utf-8", errors="replace")
                error = re.search(r"^SyntaxError: (.*)$", diagnostics, re.M)
                location = re.search(rf"^{re.escape(str(script))}:(\d+)\b", diagnostics, re.M)
                line = first_line + int(location[1]) - 1 if location else first_line
                if error:
                    summary = next((label for prefix, label in JS_DIAGNOSTICS.items()
                                    if error[1].startswith(prefix)), "構文エラー")
                    parser.add("error", "js-syntax", line,
                               f"script #{index} の Node.js 診断「{summary}」。")
                else:
                    parser.add("warning", "node-check-failed", first_line,
                               f"script #{index} の構文を確認できませんでした。")
    except OSError:
        parser.add("warning", "node-check-failed", first_line,
                   "Node.js によるインライン JavaScript の構文チェックを完了できませんでした。")


def check_file(filename, node):
    path_spans = secret_spans(filename)
    parser = HTMLChecks()
    try:
        raw = Path(filename).read_bytes()
        source = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, ValueError) as error:
        if isinstance(error, UnicodeDecodeError):
            code, message = "invalid-utf8", "UTF-8 として読み込めません。"
        elif isinstance(error, FileNotFoundError):
            code, message = "file-missing", "ファイルが見つかりません。"
        else:
            code, message = "file-unreadable", "ファイルを読み込めません。"
        parser.add("error", code, None, message)
        return redact(filename, path_spans), parser.findings, True

    spans = secret_spans(source)
    previous = 0
    line = 1
    for start, end in spans:
        line += source.count("\n", previous, start)
        previous = start
        parser.add("error", "secret", line, f"秘密情報に似た文字列があります（{source[start:start + 4]}****）。")
        value = source[start:end]
        if value in filename:
            path_spans.extend((m.start(), m.end()) for m in re.finditer(re.escape(value), filename))
    filename = redact(filename, merge_spans(path_spans))
    try:
        parser.feed(source)
        parser.close()
    except AssertionError:
        parser.add("warning", "html-parse-incomplete", parser.getpos()[0],
                   "HTML の解析を完了できませんでした。")
    parser.finish(len(raw))
    check_syntax(parser, node)
    parser.findings.sort(key=lambda finding: (finding.line is None, finding.line or 0))
    return filename, parser.findings, False


class JapaneseArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "使い方: python3 html_check.py FILE.html [FILE2.html ...] [--json] [--strict]\n"
                     "引数が無効です。--help で使い方を確認してください。\n")


def main(argv=None):
    cli = JapaneseArgumentParser(
        usage="python3 html_check.py FILE.html [FILE2.html ...] [--json] [--strict]",
        description="単一 HTML ファイルをオフラインで静的チェックします。",
        add_help=False,
        allow_abbrev=False,
    )
    cli._positionals.title = "対象"
    cli._optionals.title = "オプション"
    cli.add_argument("files", nargs="+", metavar="FILE.html", help="チェックするファイル")
    cli.add_argument("--json", action="store_true", help="JSON 形式で出力")
    cli.add_argument("--strict", action="store_true", help="警告がある場合も終了コード 1")
    cli.add_argument("-h", "--help", action="help", help="使い方を表示")
    options = cli.parse_args(argv)

    summary = {"files": len(options.files), "errors": 0, "warnings": 0, "info": 0}
    node = shutil.which("node")
    files = []
    file_error = False
    for filename in options.files:
        name, findings, failed = check_file(filename, node)
        file_error |= failed
        files.append({"file": name.encode("utf-8", "backslashreplace").decode("utf-8"),
                      "findings": [asdict(finding) for finding in findings]})
        for finding in findings:
            key = {"error": "errors", "warning": "warnings", "info": "info"}[finding.level]
            summary[key] += 1

    if options.json:
        print(json.dumps({"files": files, "summary": summary}, ensure_ascii=False))
    else:
        for file in files:
            name = re.sub(r"[\x00-\x1f\x7f]", lambda m: f"\\x{ord(m[0]):02x}", file["file"])
            print(f"ファイル {name}")
            for finding in file["findings"]:
                if finding["level"] == "info":
                    continue
                label = "エラー" if finding["level"] == "error" else "警告"
                location = f"{finding['line']}行 " if finding["line"] is not None else ""
                print(f"  {label} {location}[{finding['code']}] {finding['message']}")
        print(f"合計 {summary['files']} ファイル、エラー {summary['errors']} 件、"
              f"警告 {summary['warnings']} 件、情報 {summary['info']} 件")

    if file_error:
        return 2
    return int(bool(summary["errors"] or (options.strict and summary["warnings"])))


if __name__ == "__main__":
    raise SystemExit(main())
