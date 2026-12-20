"""Inspect a local file without modifying it."""
import argparse
import ast
from bisect import bisect_right
import csv
import json
import math
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

MAX_LINES = 20
MAX_WIDTH = 100


def shorten(line):
    """Escape control characters and clip the escaped text to one line."""
    parts = []
    length = 0
    for char in line:
        part = char if char.isprintable() else ascii(char)[1:-1]
        length += len(part)
        if length > MAX_WIDTH:
            return "".join(parts)[:MAX_WIDTH - 1] + "…", True
        parts.append(part)
    return "".join(parts), False


class Report:
    def __init__(self, kind, symbol=None, numbers=False):
        self.lines = [f"形式 {kind}"]
        self.omitted = 0
        self.symbol = symbol
        self.numbers = numbers
        self.matches = 0

    def symbol_row(self, label, name, line):
        if self.symbol is None or self.symbol in name:
            self.matches += 1
            self.add(f"  {label}{name}" + (f" (行 {line})" if self.numbers else ""))

    def add(self, line):
        if len(self.lines) < MAX_LINES:
            self.lines.append(line)
        else:
            self.omitted += 1

    def render(self, limit=MAX_LINES):
        lines = [shorten(line) for line in self.lines[:limit]]
        omitted = self.omitted + len(self.lines) - len(lines)
        if omitted or any(clipped for _, clipped in lines):
            visible = lines[:limit - 1]
            omitted += len(lines) - len(visible)
            clipped = sum(was_clipped for _, was_clipped in visible)
            visible.append((f"省略 {omitted}項目 / 短縮 {clipped}行", False))
            lines = visible
        return [line for line, _ in lines]


VOID_TAGS = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)
MAJOR_GROUPS = (
    "header nav main article section aside footer div",
    "h1 h2 h3 h4 h5 h6 p a ul ol",
    "form input select textarea button label table",
    "img picture video audio canvas svg iframe script link meta",
)
JS_TYPES = frozenset({
    "", "module", "application/ecmascript", "application/javascript",
    "application/x-ecmascript", "application/x-javascript", "text/ecmascript",
    "text/javascript", "text/jscript", "text/livescript", "text/x-ecmascript",
    "text/x-javascript", *(f"text/javascript1.{n}" for n in range(6)),
})
JS_ID = r"[$a-zA-Z_][$a-zA-Z_0-9]*"
JS_FUNCTION_HEAD = r"function(?![\w$])\s*(?:\*\s*)?"
JS_LITERALS = re.compile(
    r"""(?P<comment>//[^\r\n]*|/\*[\s\S]*?\*/)|(["'`])(?:\\[\s\S]|(?!\2)[^\\])*\2"""
)
JS_FUNCTION = re.compile(
    rf"(?<![\w$]){JS_FUNCTION_HEAD}(?P<declared>{JS_ID})\s*\("
    rf"|(?<![\w$])(?P<assigned>{JS_ID})\s*(?:=(?!=)|:)\s*(?:async\s+)?"
    rf"(?:{JS_FUNCTION_HEAD}(?:{JS_ID}\s*)?\(|(?:{JS_ID}|\([^()]*\))\s*=>)"
)


class HTMLSummary(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = Counter()
        self.stack = []
        self.depth = 0
        self.title = []
        self.scripts = 0
        self.external = 0
        self.script_parts = None
        self.script_line = 1
        self.functions = {}

    def handle_starttag(self, tag, attrs):
        self.tags[tag] += 1
        self.depth = max(self.depth, len(self.stack) + 1)
        if tag not in VOID_TAGS:
            self.stack.append(tag)
        if tag == "script":
            attrs = dict(attrs)
            if (attrs.get("type") or "").strip().lower() in JS_TYPES:
                if "src" in attrs:
                    self.external += 1
                else:
                    self.scripts += 1
                    self.script_parts = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "script" and self.script_parts is not None:
            source = "".join(self.script_parts)
            code = mask_js(JS_SOURCE_LITERALS, source)
            symbols = js_symbols(JS_FUNCTION, code, line_lookup(source), "declared", self.script_line)
            for name, line in symbols.items():
                self.functions.setdefault(name, line)
            self.script_parts = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.script_parts is not None:
            if not self.script_parts:
                self.script_line = self.getpos()[0]
            self.script_parts.append(data)
        elif self.stack and self.stack[-1] == "title":
            self.title.append(data)


def inspect_html(file, report):
    parser = HTMLSummary()
    parser.feed(file.read())
    parser.close()
    if report.symbol is None:
        title = " ".join("".join(parser.title).split())
        report.add(f"タイトル {title or '（なし）'}")
        report.add(f"要素 {sum(parser.tags.values())} / タグ種類 {len(parser.tags)}"
                   f" / 深さの目安 {parser.depth}")
        layout = " / ".join(f"<{tag}> {parser.tags[tag]}" for tag in ("html", "head", "body"))
        report.add(layout)
        report.add("主要要素")
        for group in MAJOR_GROUPS:
            counts = [f"{tag}={parser.tags[tag]}" for tag in group.split() if parser.tags[tag]]
            if counts:
                report.add("  " + " ".join(counts))
        report.add(f"JS関数 {len(parser.functions)}件 / インライン {parser.scripts}"
                   f" / 外部参照 {parser.external}")
    for name, line in parser.functions.items():
        report.symbol_row("", name, line)


JSON_TYPES = {
    dict: "object", list: "array", str: "string", int: "number",
    float: "number", bool: "boolean", type(None): "null",
}


def json_shape(value):
    kind = JSON_TYPES[type(value)]
    if isinstance(value, dict):
        return f"{kind} ({len(value)}キー)"
    if isinstance(value, list):
        return f"{kind} ({len(value)}要素)"
    return kind


def json_children(value):
    if isinstance(value, dict):
        return value.items()
    if isinstance(value, list):
        return enumerate(value)
    return ()


def json_label(key):
    if isinstance(key, int):
        return f"[{key}]"
    return json.dumps(key, ensure_ascii=False)


def reject_json_constant(value):
    raise ValueError(f"JSON で使えない数値 {value}")


def inspect_json(file, report):
    value = json.load(file, parse_constant=reject_json_constant)
    report.add(f"ルート {json_shape(value)}")
    # Report the first layer before showing keys or indices one level deeper.
    for key, child in json_children(value):
        report.add(f"  {json_label(key)} {json_shape(child)}")
    for key, child in json_children(value):
        for inner_key, inner in json_children(child):
            report.add(f"  {json_label(key)} / {json_label(inner_key)} {json_shape(inner)}")


class Column:
    def __init__(self):
        self.empty = 0
        self.numeric = 0
        self.minimum = math.inf
        self.maximum = -math.inf
        self.mean = 0.0

    def add(self, field):
        if not field.strip():
            self.empty += 1
            return
        try:
            number = float(field)
        except ValueError:
            return
        if not math.isfinite(number):
            return
        self.numeric += 1
        self.minimum = min(self.minimum, number)
        self.maximum = max(self.maximum, number)
        delta = number - self.mean
        if math.isfinite(delta):
            self.mean += delta / self.numeric
        else:
            self.mean += (number / self.numeric) - (self.mean / self.numeric)

    def summary(self):
        if self.numeric:
            return (f"空欄 {self.empty} / 数値 {self.numeric} / 最小 {self.minimum:.6g}"
                    f" / 最大 {self.maximum:.6g} / 平均 {self.mean:.6g}")
        return f"空欄 {self.empty} / 数値 0"


def inspect_csv(file, report):
    reader = csv.reader(file, strict=True)
    header = next((row for row in reader if row), [])
    columns = [Column() for _ in header]
    rows = uneven = 0
    for row in reader:
        if not row:
            continue
        rows += 1
        uneven += len(row) != len(header)
        for column, field in zip(columns, row):
            column.add(field)
        for column in columns[len(row):]:
            column.empty += 1
    report.add(f"列 {len(header)} / データ行 {rows} / 列数の不一致 {uneven}行")
    for index, (name, column) in enumerate(zip(header, columns), start=1):
        label = json.dumps(name, ensure_ascii=False)
        report.add(f"  {index}. {label} / {column.summary()}")


def read_source(file, report):
    lines = file.readlines()
    if report.symbol is None:
        report.add(f"行 {len(lines)}")
    return "".join(lines).replace("\r\n", "\n").replace("\r", "\n")


def add_lists(report, *groups):
    if report.symbol is None:
        for label, items in groups:
            report.add(f"{label} {len(items)}件")
    for label, items in groups:
        for name, line in items:
            report.symbol_row(f"{label} ", name, line)


def line_lookup(source):
    newlines = [match.start() for match in re.finditer("\n", source)]
    return lambda offset: bisect_right(newlines, offset) + 1


def mask_js(pattern, source):
    def mask(match):
        if match["comment"]:
            return re.sub(r"[^\n]", " ", match[0])
        prefix = match["regex_prefix"] or ""
        return prefix + "~" + re.sub(r"[^\n]", " ", match[0][len(prefix) + 1:])
    return pattern.sub(mask, source)


def js_symbols(pattern, code, line_at, fallback, first_line=1):
    names = {}
    for match in pattern.finditer(code):
        group = "assigned" if match["assigned"] else fallback
        if match[group]:
            names.setdefault(match[group], first_line - 1 + line_at(match.start(group)))
    return names


JS_CLASS = re.compile(
    rf"(?<![\w$])(?:(?P<assigned>{JS_ID})\s*(?:=(?!=)|:)\s*)?"
    rf"class(?![\w$])(?:\s+(?P<named>(?!extends\b){JS_ID}))?\s*(?=\{{|extends\b)"
)
# Recognize regex literals in common expression positions while keeping the prefix.
JS_SOURCE_LITERALS = re.compile(
    JS_LITERALS.pattern
    + r"|(?P<regex_prefix>(?:\A|[=(:,;!?&|{\[]|(?<![\w$])(?:return|throw|yield|case)\b)\s*)"
    r"/(?![/*])(?:\\[^\r\n]|\[(?:\\[^\r\n]|[^\]\\\r\n])*\]|[^/\\\[\r\n])+/[a-zA-Z]*"
)
JS_MODULE_TOKEN = re.compile(r"(?<![\w$])(?:import|export)(?![\w$])|\S")
JS_IMPORT_TAIL = re.compile(r"\s*(?:~|\{|\*|[$\w])")
JS_EXPORT_TAIL = re.compile(r"\s*(?:\{|\*|(?:default|const|let|var|function|async|class)(?![\w$]))")


def inspect_js(file, report):
    source = read_source(file, report)
    if source.startswith("#!"):
        source = re.sub(r"\A[^\r\n]*", "", source, count=1)
    code = mask_js(JS_SOURCE_LITERALS, source)
    line_at = line_lookup(source)
    functions = js_symbols(JS_FUNCTION, code, line_at, "declared")
    classes = js_symbols(JS_CLASS, code, line_at, "named")
    imports = exports = depth = 0
    previous = ""
    for match in JS_MODULE_TOKEN.finditer(code):
        token = match.group()
        if token in ("{", "[", "("):
            depth += 1
        elif token in ("}", "]", ")"):
            depth = max(0, depth - 1)
        elif depth == 0 and previous != ".":
            if token == "import" and JS_IMPORT_TAIL.match(code, match.end()):
                imports += 1
            elif token == "export" and JS_EXPORT_TAIL.match(code, match.end()):
                exports += 1
        previous = token
    if report.symbol is None:
        report.add(f"import {imports}件 / export {exports}件")
    add_lists(report, ("関数", functions.items()), ("クラス", classes.items()))


CSS_TOKENS = re.compile(
    r'''(?P<comment>/\*[\s\S]*?(?:\*/|\Z))|"(?:\\[\s\S]|[^"\\])*"'''
    r'''|'(?:\\[\s\S]|[^'\\])*'|\\[^\r\n]|(?P<punct>[()\[\]{},;])'''
)
CSS_AT_RULE = re.compile(r"@([\w-]+)")
CSS_CUSTOM_PROPERTY = re.compile(r"--[^\s:]+\s*:")
CSS_GROUP_RULES = {"container", "document", "layer", "media", "scope", "starting-style", "supports"}
CSS_CLOSERS = {"(": ")", "[": "]", "{": "}"}


def css_prelude(source, start, end):
    text = CSS_TOKENS.sub(lambda match: "" if match["comment"] else match[0],
                          source[start:end])
    return re.sub(r"[\r\n\f]+[ \t]*", " ", text).strip()


def inspect_css(file, report):
    source = read_source(file, report)
    line_at = line_lookup(source)
    # Preserve offsets while skipping leading whitespace and comments in each selector.
    masked = CSS_TOKENS.sub(
        lambda match: re.sub(r"[^\n]", " ", match[0]) if match["comment"] else match[0],
        source,
    )
    selectors = []
    at_rules = Counter()
    # Each brace block records whether it can contain style rules.
    rule_blocks = [True]
    components = []
    start = 0
    commas = []
    for match in CSS_TOKENS.finditer(source):
        token = match["punct"]
        if token is None:
            continue
        if token in ("(", "[") or (components and token == "{"):
            components.append(CSS_CLOSERS[token])
            continue
        if components:
            if token == components[-1]:
                components.pop()
            continue
        if token == ",":
            commas.append(match.start())
            continue
        if token == "{":
            allow_rules = False
            if rule_blocks[-1]:
                end = commas[0] if commas else match.start()
                head = css_prelude(source, start, end)
                at_rule = CSS_AT_RULE.match(head)
                if at_rule:
                    name = at_rule[1].lower()
                    at_rules[name] += 1
                    allow_rules = name in CSS_GROUP_RULES
                elif head and not CSS_CUSTOM_PROPERTY.match(head):
                    selectors.append((head, line_at(start + len(masked[start:end])
                                                    - len(masked[start:end].lstrip()))))
                    for index, end in zip(commas, commas[1:] + [match.start()]):
                        selector = css_prelude(source, index + 1, end)
                        if selector:
                            begin = index + 1
                            offset = len(masked[begin:end]) - len(masked[begin:end].lstrip())
                            selectors.append((selector, line_at(begin + offset)))
                    allow_rules = True
            rule_blocks.append(allow_rules)
        elif token == "}" and len(rule_blocks) > 1:
            rule_blocks.pop()
        start = match.end()
        commas.clear()
    if report.symbol is None:
        report.add(f"@media {at_rules['media']}件 / @keyframes {at_rules['keyframes']}件")
    add_lists(report, ("セレクタ", selectors))


def inspect_python(file, report):
    tree = ast.parse(read_source(file, report), filename=file.name)
    nodes = sorted((node for node in ast.walk(tree) if isinstance(
        node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)
    )), key=lambda node: (node.lineno, node.col_offset))
    functions = []
    classes = []
    imports = []
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append((node.name, node.lineno))
        elif isinstance(node, ast.ClassDef):
            classes.append((node.name, node.lineno))
        else:
            names = ", ".join(f"{alias.name} as {alias.asname}" if alias.asname else alias.name
                              for alias in node.names)
            if isinstance(node, ast.ImportFrom):
                module = "." * node.level + (node.module or "")
                imports.append((f"from {module} import {names}", node.lineno))
            else:
                imports.append((f"import {names}", node.lineno))
    add_lists(report, ("関数", functions), ("クラス", classes), ("インポート", imports))


EXCEPTION = re.compile(r"\b[A-Z][\w]*(?:Error|Exception)\b")
SEVERITY = re.compile(r"\b(?:error|fatal|critical|exception|panic|traceback)\b", re.I)


def inspect_text(file, report):
    counts = Counter()
    examples = {}
    total = 0
    for total, line in enumerate(file, start=1):
        match = EXCEPTION.search(line)
        if match:
            kind = match.group()
        else:
            match = SEVERITY.search(line)
            if not match:
                continue
            kind = match.group().upper()
        counts[kind] += 1
        if kind not in examples:
            examples[kind] = (total, shorten(line.strip())[0])
    report.add(f"行 {total} / エラー該当 {sum(counts.values())}行 / {len(counts)}種類")
    for kind, count in counts.most_common():
        number, sample = examples[kind]
        report.add(f"  {kind} {count}件 (行 {number}) {sample}")


FORMATS = {
    ".html": ("HTML", inspect_html),
    ".htm": ("HTML", inspect_html),
    ".json": ("JSON", inspect_json),
    ".csv": ("CSV", inspect_csv),
    ".js": ("JavaScript", inspect_js),
    ".mjs": ("JavaScript", inspect_js),
    ".css": ("CSS", inspect_css),
    ".py": ("Python", inspect_python),
}


def main(args):
    parser = argparse.ArgumentParser(prog="python3 peek.py", usage="%(prog)s FILE [FILE ...] [--lines] [--symbol NAME]")
    parser.add_argument("files", nargs="*", metavar="FILE")
    parser.add_argument("--lines", action="store_true", help="シンボルの行番号を表示")
    parser.add_argument("--symbol", metavar="NAME", help="シンボル名を部分一致で抽出（行番号付き）")
    split = args.index("--") if "--" in args else len(args)
    options = parser.parse_intermixed_args(args[:split])
    options.files.extend(args[split + 1:])
    if not options.files:
        parser.error("FILE を1件以上指定してください。")
    multi = len(options.files) > 1
    max_files = (MAX_LINES - 1) // 3 if multi else 1
    reports = []
    selected = 0
    unmatched = 0
    failed = False
    for name in options.files:
        try:
            path = Path(name)
            if not path.is_file():
                raise OSError(f"通常のファイルを開けません ({path})")
            kind, inspect = FORMATS.get(path.suffix.lower(), ("ログ/テキスト", inspect_text))
            if options.symbol is not None and inspect in (inspect_json, inspect_csv, inspect_text):
                raise ValueError("シンボル検索は HTML / JS / CSS / Python に対応します")
            report = Report(kind, options.symbol, options.lines or options.symbol is not None)
            with path.open("r", encoding="utf-8-sig", newline="") as file:
                inspect(file, report)
            if options.symbol is not None and not report.matches:
                if multi:
                    unmatched += 1
                    continue
                report.add("一致なし")
        except (OSError, ValueError, SyntaxError, csv.Error, RecursionError) as error:
            failed = True
            if not multi:
                print(shorten(f"エラー {error}")[0], file=sys.stderr)
                return 1
            report = Report("検査失敗")
            report.add(f"エラー {error}")
        selected += 1
        if len(reports) < max_files:
            reports.append((name, report))
    omitted = selected - len(reports)
    footer = []
    if omitted:
        footer.append(f"表示省略 {omitted}ファイル")
    if unmatched:
        footer.append(f"一致なし {unmatched}ファイル")
    if reports:
        budget = (MAX_LINES - bool(footer)) // len(reports) - int(multi)
        for name, report in reports:
            if multi:
                print(shorten(f"== {name} ==")[0])
            print(*report.render(budget), sep="\n")
    if footer:
        print(" / ".join(footer))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
