"""成果物の版と検証結果をローカルで管理する。"""

import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager


STORE = "handoff.json"
FILE_LABELS = {"match": "一致", "changed": "変更", "missing": "欠落"}
RESULTS = {"pass": "合格", "fail": "不合格", "pending": "未確認"}
RESULT_LABELS = dict(RESULTS, recheck="再確認が必要")
OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class HandoffError(Exception):
    pass


def relative_path(value):
    path = Path(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\0" in value:
        raise HandoffError(f"作業ディレクトリ内の相対ファイルパスを指定してください（{value!r}）")
    return path.as_posix()


@contextmanager
def open_file(root, name):
    """各パス要素をシンボリックリンクをたどらずに開く。"""
    parts = Path(name).parts
    parent = os.dup(root)
    try:
        for part in parts[:-1]:
            child = os.open(part, OPEN_FLAGS, dir_fd=parent)
            os.close(parent)
            parent = child
            if not stat.S_ISDIR(os.fstat(parent).st_mode):
                raise NotADirectoryError(name)
        fd = os.open(parts[-1], OPEN_FLAGS, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise IsADirectoryError(name)
            with os.fdopen(fd, "rb", closefd=False) as stream:
                yield stream
        finally:
            os.close(fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise HandoffError(f"シンボリックリンクは使用できません（{name}）") from exc
        raise
    finally:
        os.close(parent)


def file_hash(root, name):
    with open_file(root, name) as stream:
        before = os.fstat(stream.fileno())
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns
        ):
            raise HandoffError(f"読み取り中にファイルが変更されました（{name}）")
    return digest.hexdigest()


def is_digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def read_store(root, required):
    try:
        with open_file(root, STORE) as stream:
            data = json.load(stream)
    except FileNotFoundError:
        if not required:
            return {"files": {}, "records": []}
        raise HandoffError("先に snapshot で検証対象を記録してください。") from None
    except (ValueError, RecursionError) as exc:
        raise HandoffError(f"{STORE} を JSON として読み取れません。") from exc

    if not isinstance(data, dict):
        raise HandoffError(f"{STORE} の形式が不正です。")
    files, records = data.get("files"), data.get("records")
    if (
        not isinstance(files, dict)
        or not files
        or not isinstance(records, list)
        or any(name == STORE or relative_path(name) != name or not is_digest(digest)
               for name, digest in files.items())
    ):
        raise HandoffError(f"{STORE} のスナップショットの形式が不正です。")
    for record in records:
        if (
            not isinstance(record, dict)
            or any(not isinstance(record.get(key), str)
                   for key in ("name", "environment", "step", "result"))
            or record["result"] not in RESULTS
            or not is_digest(record.get("snapshot"))
        ):
            raise HandoffError(f"{STORE} の検証結果の形式が不正です。")
        evidence = record.get("evidence")
        if evidence is not None and (
            not isinstance(evidence, str) or relative_path(evidence) != evidence
        ):
            raise HandoffError(f"{STORE} の証跡パスの形式が不正です。")
    return data


def write_store(root, data):
    path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=".", prefix=".handoff-", delete=False
        ) as stream:
            path = stream.name
            json.dump(data, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path, STORE, dst_dir_fd=root)
    finally:
        if path is not None:
            Path(path).unlink(missing_ok=True)


def snapshot_id(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode("ascii")).hexdigest()


def compare_files(root, files):
    statuses = []
    for name, expected in files.items():
        try:
            actual = file_hash(root, name)
        except (FileNotFoundError, NotADirectoryError):
            actual, status = None, "missing"
        except IsADirectoryError:
            actual, status = None, "changed"
        else:
            status = "match" if actual == expected else "changed"
        statuses.append({
            "path": name, "status": status, "expected_sha256": expected,
            "actual_sha256": actual,
        })
    return statuses


def latest_results(data, current_id, matches):
    latest = {}
    for record in data["records"]:
        latest[record["name"]] = record
    results = []
    for record in latest.values():
        status = record["result"]
        if status == "pass" and (not matches or record["snapshot"] != current_id):
            status = "recheck"
        results.append(dict(record, status=status))
    return results


def markdown(value):
    single_line = " ".join(value.splitlines())
    return re.sub(r"([\\`*_\[\]<>&~])", r"\\\1", single_line)


def show_summary(results, outstanding):
    print("## 検証結果")
    for record in results:
        name, env, step = (markdown(record[key]) for key in ("name", "environment", "step"))
        print(f"- **{name}**（{env}） — {RESULT_LABELS[record['status']]}")
        print(f"  - 手順：{step}")
        if record.get("evidence") is not None:
            print(f"  - 証跡：{markdown(record['evidence'])}")
    if not results:
        print("- 検証結果はありません。")
    print("\n## 残件")
    for record in outstanding:
        print(f"- **{markdown(record['name'])}**（{markdown(record['environment'])}）"
              f" — {RESULT_LABELS[record['status']]}")
        print(f"  - 手順：{markdown(record['step'])}")
    if not outstanding:
        print("- 残件はありません。")


def action_items(results):
    return [record for record in results if record["status"] != "pass"]


def short_reason(record):
    diagnostics = record.get("diagnostics", {})
    issues = list(diagnostics.get("issues", {}))
    states = {"failed": "失敗", "unavailable": "利用不可"}
    checks = [f"{name} {states[state]}" for name, state in diagnostics.get("checks", {}).items()
              if state in states]
    parts = [piece for piece in (diagnostics.get("reason"), *issues, *checks) if piece]
    if parts:
        message = "、".join(parts[:2]) + (f"、他{len(parts) - 2}件" if len(parts) > 2 else "")
        return " ".join(message.split())[:160]
    return " ".join(record["step"].split())[:160]


def show_actions(records):
    if not records:
        print("要対応なし")
    for record in records:
        print(f"{RESULT_LABELS[record['status']]}：{markdown(record['name'])} — {short_reason(record)}")


def result_changes(records, names=None):
    latest = {}
    previous = {}
    for record in records:
        name = record["name"]
        if names is None or name in names:
            if name in latest:
                previous[name] = latest[name]
            latest[name] = record

    changes = []
    fields = ("result", "snapshot", "environment", "step", "evidence")
    for name, current in latest.items():
        old = previous.get(name)
        if old is None:
            changes.append({"name": name, "before": None, "after": current["result"], "fields": [], "issues": {}})
            continue
        changed = [field for field in fields if old.get(field) != current.get(field)]
        before = old.get("diagnostics", {})
        after = current.get("diagnostics", {})
        if before.get("checks") != after.get("checks"):
            changed.append("checks")
        if before.get("reason") != after.get("reason"):
            changed.append("reason")
        old_issues, new_issues = before.get("issues", {}), after.get("issues", {})
        issues = {key: {"before": old_issues.get(key), "after": new_issues.get(key)}
                  for key in sorted(old_issues.keys() | new_issues.keys()) if old_issues.get(key) != new_issues.get(key)}
        if changed or issues:
            changes.append({"name": name, "before": old["result"], "after": current["result"],
                            "fields": changed, "issues": issues})
    return changes


def show_changes(changes):
    if not changes:
        print("前回との差分なし")
    labels = {"snapshot": "対象版", "environment": "環境", "step": "手順", "evidence": "証跡",
              "checks": "検査状況", "reason": "実行状況"}
    for item in changes:
        before = RESULTS[item["before"]] if item["before"] else "前回なし"
        after = RESULTS[item["after"]]
        parts = [f"{labels[field]}変更" for field in item["fields"] if field in labels]
        for issue, values in list(item["issues"].items())[:2]:
            label = "追加" if values["before"] is None else "解消" if values["after"] is None else "変更"
            parts.append(f"{label} {markdown(issue)}")
        if len(item["issues"]) > 2:
            parts.append(f"他{len(item['issues']) - 2}件")
        suffix = f"（{'、'.join(parts)}）" if parts else ""
        print(f"差分：{markdown(item['name'])} {before} → {after}{suffix}")


def run_check(root, data, args):
    path = relative_path(args.file)
    names = dict.fromkeys([path, *(relative_path(value) for value in args.dependencies)])
    if STORE in names:
        raise HandoffError(f"{STORE} 自体は検証対象にできません。")
    files = {name: file_hash(root, name) for name in names}
    checker = os.environ.get("HANDOFF_CHECKER")
    bundled = Path(__file__).resolve().parent.parent / "html-check" / "html_check.py"
    label = "checker" if checker else "html-check"
    try:
        if checker:
            command = [sys.executable, checker, "--json", "--detail", "--", path]
            process = subprocess.run(command, capture_output=True, timeout=180, check=False)
            report = json.loads(process.stdout)
            if process.returncode not in (0, 1, 2) or report["exit_code"] != process.returncode:
                raise ValueError
        elif bundled.is_file():
            process = subprocess.run(
                [sys.executable, "-B", str(bundled), "--json", "--strict", path],
                capture_output=True, timeout=180, check=False)
            payload = json.loads(process.stdout)
            if process.returncode not in (0, 1, 2):
                raise ValueError
            detail = {}
            for finding in payload["files"][0]["findings"]:
                if finding["level"] in ("error", "warning"):
                    detail.setdefault(f"html-check {finding['code']}", []).append(finding["message"])
            report = {"exit_code": process.returncode, "checks": {}, "detail": detail}
        else:
            raise OSError("checker not found")
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError, IndexError):
        report = {"exit_code": 2, "reason": "HTML チェッカーの結果を取得できません。"}

    statuses = compare_files(root, files)
    if any(item["status"] != "match" for item in statuses):
        raise HandoffError("検査中に対象が変更または削除されました。検査結果は記録されていません。")
    name = f"{label} {path}"
    checks = {name: state for name, state in report.get("checks", {}).items()
              if state in ("failed", "unavailable")}
    issues = report.get("detail", {})
    state = "pass"
    if report["exit_code"] == 1:
        state = "fail"
    elif report["exit_code"] == 2 or checks:
        state = "pending"
    current_id = snapshot_id(files)
    data["files"] = files
    data["records"].append({
        "name": name, "environment": os.environ.get("HANDOFF_CHECK_ENV", "local / html-check"), "step": f"{label} {path}",
        "result": state, "evidence": None, "snapshot": current_id,
        "diagnostics": {"checks": checks, "issues": issues, "reason": report.get("reason")},
    })
    write_store(root, data)
    outstanding = action_items(latest_results(data, current_id, True))
    changes = result_changes(data["records"], {name})
    if args.json:
        print(json.dumps({"matches": True, "files": statuses, "outstanding": outstanding,
                          "changes": changes}, ensure_ascii=False, separators=(",", ":")))
    else:
        show_actions(outstanding)
        show_changes(changes)
    return report["exit_code"] or int(state == "pending")


def run(root, args):
    data = read_store(root, required=args.command not in ("snapshot", "run"))
    if args.command == "run":
        return run_check(root, data, args)
    if args.command == "diff":
        changes = result_changes(data["records"], {args.name} if args.name else None)
        if args.json:
            print(json.dumps({"changes": changes}, ensure_ascii=False, separators=(",", ":")))
        else:
            show_changes(changes)
        return 0
    if args.command == "snapshot":
        names = dict.fromkeys(relative_path(value) for value in args.files)
        if STORE in names:
            raise HandoffError(f"{STORE} 自体は検証対象にできません。")
        data["files"] = {name: file_hash(root, name) for name in names}
        write_store(root, data)
        print(f"{len(names)} 件のファイルを {STORE} に記録しました。")
        return 0

    statuses = compare_files(root, data["files"])
    matches = all(item["status"] == "match" for item in statuses)
    current_id = snapshot_id(data["files"])
    if args.command == "record":
        if not matches:
            raise HandoffError("検証対象に変更または欠落があります。snapshot を取り直して検証してください。")
        evidence = None
        if args.evidence is not None:
            evidence = relative_path(args.evidence)
            with open_file(root, evidence):
                pass
        data["records"].append({
            "name": args.name, "environment": args.environment, "step": args.step,
            "result": args.result, "evidence": evidence, "snapshot": current_id,
        })
        write_store(root, data)
        print(f"検証項目「{args.name}」を記録しました（{RESULTS[args.result]}）。")
        return 0

    results = latest_results(data, current_id, matches)
    if args.command == "summary" and args.short:
        outstanding = action_items(results)
        if args.json:
            print(json.dumps({"outstanding": outstanding}, ensure_ascii=False, separators=(",", ":")))
        else:
            show_actions(outstanding)
        return 0
    outstanding = [record for record in results if record["status"] in ("pending", "recheck")]
    if args.json:
        print(json.dumps({
            "snapshot": current_id, "matches": matches, "files": statuses,
            "results": results, "outstanding": outstanding,
        }, indent=2))
    elif args.command == "summary":
        show_summary(results, outstanding)
    else:
        for item in statuses:
            print(f"{FILE_LABELS[item['status']]}：{item['path']}")
        for record in results:
            print(f"{RESULT_LABELS[record['status']]}：{record['name']}（{record['environment']}）")
    return int(not matches) if args.command == "verify" else 0


class JapaneseParser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(add_help=False, **kwargs)
        self._positionals.title = "位置引数"
        self._optionals.title = "オプション"
        self.add_argument("-h", "--help", action="help", help="使い方を表示")

    def format_usage(self):
        return super().format_usage().replace("usage: ", "使い方：", 1)

    def format_help(self):
        return super().format_help().replace("usage: ", "使い方：", 1)

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "引数が不正です。--help で必須引数と指定できる値を確認してください。\n")


def nonblank(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("空白だけの値は指定できません。")
    return value


def main(argv=None):
    parser = JapaneseParser(description="成果物の版と検証結果を記録します。")
    commands = parser.add_subparsers(dest="command", required=True, title="コマンド")
    snapshot = commands.add_parser("snapshot", help="検証対象の版を記録")
    snapshot.add_argument("files", metavar="FILE", nargs="+", help="検証対象の相対パス")
    record = commands.add_parser("record", help="検証結果を追記")
    record.add_argument("name", metavar="NAME", type=nonblank, help="検証項目名")
    record.add_argument("--environment", metavar="E", type=nonblank, required=True, help="環境とバージョン")
    record.add_argument("--step", metavar="S", type=nonblank, required=True, help="検証手順")
    record.add_argument("--result", choices=tuple(RESULTS), required=True, help="検証結果")
    record.add_argument("--evidence", metavar="PATH", help="証跡ファイルの相対パス")
    for command, help_text in (("verify", "版の一致を照合"), ("summary", "結果と残件を表示")):
        subparser = commands.add_parser(command, help=help_text)
        subparser.add_argument("--json", action="store_true", help="JSON 形式で出力")
        if command == "summary":
            subparser.add_argument("--short", action="store_true", help="不合格・未確認・再確認のみ表示")
    check = commands.add_parser("run", help="HTML の検査・記録・照合・残件表示を一括実行")
    check.add_argument("file", metavar="FILE.html", help="作業ディレクトリ内の相対パス")
    check.add_argument("dependencies", metavar="FILE", nargs="*", help="版を併せて照合するファイル")
    check.add_argument("--json", action="store_true", help="JSON 形式で出力")
    diff = commands.add_parser("diff", help="項目ごとに直近2回の検証結果を比較")
    diff.add_argument("name", nargs="?", metavar="NAME", help="検証項目名")
    diff.add_argument("--json", action="store_true", help="JSON 形式で出力")
    args = parser.parse_args(argv)

    root = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        # 同じ作業ディレクトリを使う CLI 同士の読み書きを直列化する。
        mode = fcntl.LOCK_EX if args.command in ("snapshot", "record", "run") else fcntl.LOCK_SH
        fcntl.flock(root, mode)
        return run(root, args)
    except HandoffError as exc:
        print(f"エラー：{exc}", file=sys.stderr)
    except OSError as exc:
        reason = {
            FileNotFoundError: "ファイルが見つかりません",
            NotADirectoryError: "親パスがディレクトリではありません",
            IsADirectoryError: "通常ファイルを指定してください",
            PermissionError: "アクセスが許可されていません",
        }.get(type(exc), f"ファイル操作に失敗しました（errno={exc.errno}）")
        name = exc.filename or (exc.args[0] if exc.errno is None and exc.args else None)
        print(f"エラー：{reason}" + (f"（{name}）" if name else "。"), file=sys.stderr)
    finally:
        os.close(root)
    return 2


if __name__ == "__main__":
    sys.exit(main())
