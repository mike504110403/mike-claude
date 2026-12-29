#!/usr/bin/env python3
"""lottery-platform 的 Go 靜態規則，只報相對 base 版本「新增」的違規。

用法：
  go_static_rules.py --file <絕對路徑.go> --repo <toplevel> [--base-ref HEAD] [--rule <id> ...]
  go_static_rules.py --repo <toplevel> --base-ref <rev> [--rule <id> ...]
  go_static_rules.py --list-rules

違規 key＝（規則 id、所屬範圍、去掉行尾註解並壓縮空白後的行文字）。所屬範圍＝行所在函式本體的「receiver 型別.方法名」
（去 receiver 變數名、`*`、型參；一般函式取函式名），不在任何函式本體內的行一律 `<package-level>`；沒有本體的宣告在其所在行結束。
結果＝現在的 key 多重集合減去 base 同檔的 key 多重集合，所以行號漂移、gofmt 重新對齊、在 struct 前插入 method、
receiver 變數改名都不算新增。base 檔以改名前的舊路徑取得，規則適用性（`_test.go`、`vendor/`、`dto/request/`）也以舊路徑判定。
差分模式的檔案清單由 vs_base.changed_paths 提供（含工作區未 commit 與 untracked）。一律略過 `_test.go` 與 `vendor/`。

輸出：每條新增違規一行 `VIOLATION <規則 id> <相對路徑>:<行號> <該行原文前 120 字>`，之後對每條違規到的規則印一行
`RULE <id>: <message>`；控制字元與雙向／行分隔字元跳脫。exit 0＝無新增；1＝有；2＝參數錯、讀檔失敗、git 失敗、
--base-ref 無效、任何未預期例外。只用 Python 3.9 標準庫。
"""
import argparse
import collections
import contextlib
import os
import re
import sys
from dataclasses import dataclass
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import go_call_allowlist as gca  # noqa: E402
import vs_base  # noqa: E402

DTO_REQUEST_DIR = "dto/request/"
MAX_LINE_CHARS = 120
PACKAGE_LEVEL = "<package-level>"
LITERAL_REF = re.compile(r"\x00(\d+)\x00")
FUNC_START = re.compile(r"^func ", re.M)
FUNC_NAME = re.compile(r"(?:\(\s*(?:\w+\s+)?\*?\s*(\w+)(?:\[[^\]]*\])?\s*,?\s*\)\s*)?(\w+)")
SIGNATURE_TOKENS = re.compile(r"[()\[\]{}\n]")
TYPE_BRACE = re.compile(r"\b(interface|struct)\s*$")


def function_end(code, start):
    nesting = type_depth = depth = 0
    for m in SIGNATURE_TOKENS.finditer(code, start):
        token = m.group()
        if depth:
            depth += {"{": 1, "}": -1}.get(token, 0)
            if not depth:
                return m.end()
        elif token in "([":
            nesting += 1
        elif token in ")]":
            nesting -= 1
        elif token == "{":
            if nesting or type_depth or TYPE_BRACE.search(code, start, m.start()):
                type_depth += 1
            else:
                depth = 1
        elif token == "}":
            type_depth = max(type_depth - 1, 0)
        elif not nesting and not type_depth:
            return m.start()
    return len(code)


def function_spans(code):
    spans = []
    for m in FUNC_START.finditer(code):
        named = FUNC_NAME.match(code, m.end())
        if not named:
            raise gca.CheckError(f"無法解析第 {line_of(code, m.start())} 行的函式宣告")
        receiver, name = named.groups()
        spans.append((f"{receiver}.{name}" if receiver else name, m.start(), function_end(code, m.start())))
    return spans


def line_of(code, pos):
    return code.count("\n", 0, pos) + 1


def unchecked_commit(path, code, lits):
    return [line_of(code, m.start()) for m in re.finditer(r"^[ \t]*[\w.]+\.Commit\(\)[ \t]*$", code, re.M)]


def money_float_input(path, code, lits):
    if not path.startswith(DTO_REQUEST_DIR):
        return []
    pattern = r"\b\w*(Amount|Balance|Money|Fee|Coin|Wallet)\w*\s+float(64|32)\b"
    return [line_of(code, m.start()) for m in re.finditer(pattern, code)]


def sprintf_quoted_sql(path, code, lits):
    sql_keyword = re.compile(r"\b(SELECT|WHERE|AND|OR|FROM|JOIN|ORDER BY|FIND_IN_SET|UPDATE|INSERT|DELETE)\b", re.I)
    out = []
    for m in re.finditer(r"fmt\.Sprintf\(\s*\x00(\d+)\x00", code):
        literal = lits[int(m.group(1))]
        if sql_keyword.search(literal) and re.search(r"'%[sdv]'", literal):
            out.append(line_of(code, m.start()))
    return out


def modify_column_no_comment(path, code, lits):
    out = []
    for idx, literal in enumerate(lits):
        if re.search(r"\bMODIFY\s+COLUMN\b", literal, re.I) and not re.search(r"\bCOMMENT\b", literal, re.I):
            out.append(line_of(code, code.find(f"\x00{idx}\x00")))
    return out


def wallet_write_outside_tx(path, code, lits):
    out = []
    call = re.compile(r"(?<!\w)(InsertWalletRecords?|BatchInsertWalletRecords)\(")
    for _, start, end in function_spans(code):
        body = code[start:end]
        if re.search(r"\.Begin\(\)", body):
            out.extend(line_of(code, start + m.start()) for m in call.finditer(body))
    return out


@dataclass(frozen=True)
class Rule:
    id: str
    check: Callable
    source: str
    added: str
    fixture: str
    message: str


def rule(id, check, source, message):
    return Rule(id, check, source, "2026-12-07", f"fixtures/go_static_rules/{id}/", message)


RULES = [
    rule("sprintf-quoted-sql", sprintf_quoted_sql, "ledgers/archive/lottery-platform-20261229.md:1032",
         "不要用 fmt.Sprintf 把參數塞進帶引號的 SQL；改用 ? 佔位符並把參數交給驅動綁定。"),
    rule("unchecked-commit", unchecked_commit, "ledgers/archive/lottery-platform-20261229.md:1033",
         "Commit 的錯誤必須檢查並回傳，寫成 if err := tx.Commit().Error; err != nil { return err }。"),
    rule("money-float-input", money_float_input, "ledgers/archive/lottery-platform-20261229.md:1034",
         "請求 DTO 的金額欄位不得用 float64／float32，改用 decimal.Decimal 避免精度損失。"),
    rule("wallet-write-outside-tx", wallet_write_outside_tx,
         "lottery-platform docs/domain.md「帳變」：鎖錢包→改餘額→寫帳變同交易",
         "函式已開交易時，帳變必須用外部交易版（如 InsertWalletRecordSkipNonPositiveTx、BatchInsertWalletRecordsInTx）寫在同一個 tx 內。"),
    rule("modify-column-no-comment", modify_column_no_comment, "2026-12-07 Mike 裁示（lint 候選掃描）",
         "MODIFY COLUMN 會覆寫整個欄位定義，必須在新定義裡重寫 COMMENT。"),
]
RULES_BY_ID = {r.id: r for r in RULES}


def is_checkable(rel):
    parts = rel.split("/")
    return rel.endswith(".go") and not rel.endswith("_test.go") and "vendor" not in parts[:-1]


def scope_by_line(code):
    scopes = [PACKAGE_LEVEL] * (code.count("\n") + 1)
    for name, start, end in function_spans(code):
        first = code.count("\n", 0, start)
        last = code.count("\n", 0, end)
        scopes[first:last + 1] = [name] * (last - first + 1)
    return scopes


def normalize(code_line, lits):
    text = LITERAL_REF.sub(lambda m: lits[int(m.group(1))], code_line)
    return " ".join(text.split())


def violations_by_key(rules, rel, src):
    code, lits = gca.mask_source(src)
    scopes = scope_by_line(code)
    code_lines = code.split("\n")
    found = collections.defaultdict(list)
    for r in rules:
        for line in r.check(rel, code, lits):
            found[(r.id, scopes[line - 1], normalize(code_lines[line - 1], lits))].append(line)
    return found


def new_violations(current, existing, current_src):
    source_lines = current_src.split("\n")
    out = []
    for key, lines in current.items():
        fresh = len(lines) - len(existing.get(key, ()))
        if fresh > 0:
            out.extend((line, key[0], source_lines[line - 1].strip()) for line in lines[-fresh:])
    return sorted(out)


def require_commit(repo, ref):
    if gca.git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode != 0:
        raise gca.CheckError(f"--base-ref {ref} 不是 {repo} 的有效 commit")


def base_source(repo, base_ref, base_rel):
    if not is_checkable(base_rel) or not vs_base.git_output(repo, "ls-tree", "-z", base_ref, "--", base_rel):
        return ""
    return vs_base.git_output(repo, "show", f"{base_ref}:{base_rel}")


@contextlib.contextmanager
def error_context(label):
    try:
        yield
    except gca.CheckError as exc:
        raise gca.CheckError(f"{label}：{exc}") from exc


def scan_file(rules, repo, base_ref, rel, base_rel):
    with error_context(rel):
        current_src = gca.read_text(os.path.join(repo, rel))
        current = violations_by_key(rules, rel, current_src)
    with error_context(f"{base_ref}:{base_rel}"):
        existing = violations_by_key(rules, base_rel, base_source(repo, base_ref, base_rel))
    return [(rel, *v) for v in new_violations(current, existing, current_src)]


def scan(rules, repo, base_ref, targets):
    found = []
    for rel, base_rel in targets:
        found.extend(scan_file(rules, repo, base_ref, rel, base_rel))
    return found


def collect(args, rules):
    repo = vs_base.repo_toplevel(args.repo)
    base_ref = args.base_ref or "HEAD"
    require_commit(repo, base_ref)
    if args.file:
        rel = gca.repo_relative(repo, args.file)
        base_rel = {c.path: c.base_path for c in vs_base.raw_changes(repo, base_ref)}.get(rel, rel)
        targets = [(rel, base_rel)] if is_checkable(rel) else []
    else:
        targets = [t for t in vs_base.changed_paths(repo, base_ref) if is_checkable(t[0])]
        print(f"go_static_rules: 掃描 {len(targets)} 檔", file=sys.stderr)
    return scan(rules, repo, base_ref, targets)


def print_violations(found):
    for rel, line, rule_id, text in found:
        print(vs_base.escape_unsafe(f"VIOLATION {rule_id} {rel}:{line} {text[:MAX_LINE_CHARS]}"))
    hit = {rule_id for _, _, rule_id, _ in found}
    for r in RULES:
        if r.id in hit:
            print(f"RULE {r.id}: {r.message}")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Go 靜態規則（只報相對 base 新增的違規）")
    parser.add_argument("--file")
    parser.add_argument("--repo")
    parser.add_argument("--base-ref")
    parser.add_argument("--rule", action="append", choices=list(RULES_BY_ID))
    parser.add_argument("--list-rules", action="store_true")
    args = parser.parse_args(argv)
    if args.list_rules:
        return args
    if not args.repo:
        parser.error("需要 --repo")
    if not args.file and not args.base_ref:
        parser.error("差分模式需要 --base-ref")
    return args


def main(argv):
    args = parse_args(argv)
    if args.list_rules:
        for r in RULES:
            print(f"{r.id}\t{r.added}\t{r.source}")
        return 0
    rules = [r for r in RULES if r.id in args.rule] if args.rule else RULES
    try:
        found = collect(args, rules)
    except gca.CheckError as exc:
        print(vs_base.escape_unsafe(f"go_static_rules: {exc}"), file=sys.stderr)
        return 2
    except Exception as exc:
        print(vs_base.escape_unsafe(f"go_static_rules: 未預期例外 {type(exc).__name__}：{exc}"), file=sys.stderr)
        return 2
    print_violations(found)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
