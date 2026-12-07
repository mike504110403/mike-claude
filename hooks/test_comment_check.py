#!/usr/bin/env python3
"""comment_check 探針：以 subprocess 餵 PostToolUse payload，驗證 block JSON、豁免、副檔名略過、Write 對 git HEAD 取差異與壞 payload 靜默。"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "comment_check.py")
FAILS = 0


def check(cond, label):
    global FAILS
    FAILS += not cond
    print(f"{'OK  ' if cond else 'FAIL'} {label}")


def run_hook(payload, cwd=None):
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run([sys.executable, HOOK], input=data, capture_output=True, text=True, timeout=30, cwd=cwd)


def edit(path, old, new):
    return {"tool_name": "Edit", "tool_input": {"file_path": path, "old_string": old, "new_string": new}}


def reason_of(proc):
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        return None
    return out.get("reason") if out.get("decision") == "block" else None


def silent(proc):
    return proc.returncode == 0 and proc.stdout == ""


def git(repo, *args):
    subprocess.run(["git", "-C", repo, "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


def cases_edit():
    proc = run_hook(edit("/x/a.go", "x := 1\n", "x := 1\n// 設定 x\ny := 2\n"))
    reason = reason_of(proc)
    check(proc.returncode == 0 and reason is not None and reason.startswith("本次寫入新增了 1 行註解（a.go）：\n// 設定 x\n"),
          f"Edit 新增整行註解 → block 且格式正確（got {proc.stdout!r}）")
    check(reason is not None and reason.endswith("全域寫法規則：新增的碼預設不寫註解。只保留解釋非顯而易見「為什麼」的承重註解，其餘刪掉；確定要保留就不用理會這則提醒。"),
          "提醒結尾為全域寫法規則")

    proc = run_hook(edit("/x/a.go", "x := 1\n", "x := 2\ny := 3\n"))
    check(silent(proc), f"Edit 只改程式碼 → 無輸出（got {proc.stdout!r}）")

    proc = run_hook(edit("/x/a.go", "// 舊註解\nx := 1\n", "// 舊註解\nx := 2\n"))
    check(silent(proc), f"old 已有的註解原樣保留 → 不提醒（got {proc.stdout!r}）")

    proc = run_hook(edit("/x/a.go", "// 舊註解\nx := 1\n", "// 舊註解\n// 舊註解\nx := 1\n"))
    check(reason_of(proc) is not None and "新增了 1 行註解" in reason_of(proc), "同一行註解多出一份 → multiset 計次相減，算新增 1")

    proc = run_hook(edit("/x/a.go", "    // 舊\nx := 1\n", "// 舊\nx := 1\n"))
    check(silent(proc), "僅縮排改變的註解不算新增")

    proc = run_hook(edit("/x/a.go", "x := 1\n", "x := 1\ny := 2 // 行尾註解\nu := \"http://a.b\"\n"))
    check(silent(proc), f"行尾註解與 http:// 字串不判（got {proc.stdout!r}）")

    proc = run_hook({"tool_name": "MultiEdit", "tool_input": {"file_path": "/x/a.py", "edits": [
        {"old_string": "a = 1\n", "new_string": "# 第一\na = 1\n"},
        {"old_string": "# 舊\nb = 1\n", "new_string": "# 舊\nb = 2\n# 第二\n"},
    ]}})
    reason = reason_of(proc)
    check(reason is not None and "新增了 2 行註解（a.py）" in reason and "# 第一\n# 第二\n" in reason, f"MultiEdit 各筆合併（got {proc.stdout!r}）")


def cases_comment_styles():
    cases = [
        ("a.go", "// c"), ("a.ts", "// c"), ("a.tsx", "// c"), ("a.js", "// c"), ("a.jsx", "// c"), ("a.mjs", "// c"),
        ("a.cjs", "// c"), ("a.vue", "// c"), ("a.swift", "// c"), ("a.dart", "// c"), ("a.java", "// c"), ("a.kt", "// c"),
        ("a.rs", "// c"), ("a.c", "// c"), ("a.h", "// c"), ("a.cpp", "// c"), ("a.scss", "// c"),
        ("a.go", "/* c */"), ("a.go", "/* c"), ("a.css", "/* c */"), ("a.less", "/* c */"), ("a.less", "// c"), ("a.tsx", "{/* c */}"), ("a.jsx", "{/* c */}"),
        ("a.py", "# c"), ("a.sh", "# c"), ("a.bash", "# c"), ("a.zsh", "# c"), ("a.rb", "# c"), ("a.yaml", "# c"), ("a.yml", "# c"),
        ("a.vue", "<!-- c -->"), ("a.html", "<!-- c -->"),
    ]
    for name, line in cases:
        proc = run_hook(edit(f"/x/{name}", "x\n", f"x\n{line}\n"))
        check(reason_of(proc) is not None, f"{name} 的 {line!r} 算註解")

    not_comments = [("a.go", "*p = 1"), ("a.go", "x := a * b"), ("a.go", "* b"), ("a.ts", "* b;"), ("a.scss", "* {"), ("a.css", "* {"),
                    ("a.css", "// x"), ("a.ts", "{/* c */}"), ("a.go", " * 區塊續行不判"), ("a.go", " */"), ("a.py", "// 不是註解"), ("a.html", "# 不是註解"), ("a.go", "# 不是註解"), ("a.ts", "<!-- x -->")]
    for name, line in not_comments:
        proc = run_hook(edit(f"/x/{name}", "x\n", f"x\n{line}\n"))
        check(silent(proc), f"{name} 的 {line!r} 不算註解（got {proc.stdout!r}）")

    for name in ("a.md", "a.json", "a.txt", "Makefile", "a.toml"):
        proc = run_hook(edit(f"/x/{name}", "x\n", "x\n# 標題\n// c\n"))
        check(silent(proc), f"{name} 不適用 → 直接略過（got {proc.stdout!r}）")


def cases_exemptions():
    exempt = [
        ("a.go", "//go:generate stringer -type=X"), ("a.go", "//nolint:errcheck"), ("a.go", "// +build linux"),
        ("a.go", "//export Foo"), ("a.go", "// @Summary 取得清單"), ("a.go", "// @Router /x [get]"),
        ("a.go", "// @Param id path int true \"ID\""), ("a.go", "// @ID get-x"), ("a.go", "// @title API"), ("a.go", "// @version 1.0"),
        ("a.go", "// @host localhost"), ("a.go", "// @BasePath /v1"), ("a.go", "// @securityDefinitions.apikey Auth"),
        ("a.sh", "#!/usr/bin/env bash"), ("a.py", "# noqa"), ("a.py", "# noqa: E501"), ("a.py", "# type: ignore"),
        ("a.py", "# -*- coding: utf-8 -*-"), ("a.py", "# pragma: no cover"),
        ("a.ts", "// eslint-disable-next-line no-console"), ("a.ts", "/* eslint-disable */"), ("a.ts", "// @ts-ignore"),
        ("a.ts", "// @ts-expect-error"), ("a.ts", "// prettier-ignore"), ("a.ts", "// istanbul ignore next"),
        ("a.ts", "// biome-ignore lint/x: y"), ("a.html", "<!-- prettier-ignore -->"), ("a.vue", "<!-- eslint-disable -->"),
    ]
    for name, line in exempt:
        proc = run_hook(edit(f"/x/{name}", "x\n", f"x\n{line}\n"))
        check(silent(proc), f"豁免 {line!r}（got {proc.stdout!r}）")

    for line in ("// @todo 補測試", "// @Foo bar", "// @Summaryx"):
        proc = run_hook(edit("/x/a.go", "x\n", f"x\n{line}\n"))
        check(reason_of(proc) is not None, f"swagger 豁免只認關鍵字白名單：{line!r} 仍算註解")

    proc = run_hook(edit("/x/a.go", "x\n", "x\n//nolint\n// 真註解\n"))
    check(reason_of(proc) is not None and "新增了 1 行註解" in reason_of(proc), "豁免行不計入 N")


def cases_message_format():
    many = "".join(f"// 註解 {i}\n" for i in range(8))
    reason = reason_of(run_hook(edit("/x/a.go", "x\n", "x\n" + many)))
    shown = [line for line in (reason or "").split("\n") if line.startswith("// 註解")]
    check(reason is not None and "新增了 8 行註解" in reason and len(shown) == 5, f"至多列 5 行但 N 為總數（shown={len(shown)}）")

    reason = reason_of(run_hook(edit("/x/a.go", "x\n", "x\n// " + "a" * 300 + "\n")))
    long_line = [line for line in (reason or "").split("\n") if line.startswith("// aaa")]
    check(len(long_line) == 1 and len(long_line[0]) == 120, f"每行截 120 字（got {[len(x) for x in long_line]}）")

    reason = reason_of(run_hook(edit("/x/a.go", "x\n", "x\n// a\x1b[31mb\tc\x07\n")))
    check(reason is not None and "\x1b" not in reason and "\x07" not in reason and "\\x1b" in reason and "\\x07" in reason,
          f"控制字元跳脫（got {reason!r}）")


def cases_write():
    with tempfile.TemporaryDirectory() as root:
        repo = os.path.join(root, "repo")
        os.makedirs(repo)
        git(repo, "init", "-q")
        tracked = os.path.join(repo, "a.py")
        with open(tracked, "w", encoding="utf-8") as f:
            f.write("# 舊註解\nx = 1\n")
        git(repo, "add", "a.py")
        git(repo, "commit", "-q", "-m", "init")

        proc = run_hook({"tool_name": "Write", "tool_input": {"file_path": tracked, "content": "# 舊註解\nx = 2\n# 新註解\n"}})
        reason = reason_of(proc)
        check(reason is not None and "新增了 1 行註解（a.py）" in reason and "# 新註解" in reason and "# 舊註解" not in reason,
              f"Write 已追蹤的檔只算與 HEAD 的差異（got {proc.stdout!r}）")

        proc = run_hook({"tool_name": "Write", "tool_input": {"file_path": tracked, "content": "# 舊註解\nx = 3\n"}})
        check(silent(proc), "Write 已追蹤檔未新增註解 → 無輸出")

        untracked = os.path.join(repo, "new.py")
        proc = run_hook({"tool_name": "Write", "tool_input": {"file_path": untracked, "content": "# 一\n# 二\nx = 1\n"}})
        check(reason_of(proc) is not None and "新增了 2 行註解（new.py）" in reason_of(proc), f"Write repo 內新檔 → 全部算新增（got {proc.stdout!r}）")

        outside = os.path.join(root, "outside", "o.py")
        proc = run_hook({"tool_name": "Write", "tool_input": {"file_path": outside, "content": "# 一\nx = 1\n"}})
        check(reason_of(proc) is not None and "新增了 1 行註解" in reason_of(proc), f"Write 不在 repo／目錄不存在 → 全部算新增（got {proc.stdout!r}）")

        proc = run_hook({"tool_name": "Write", "tool_input": {"file_path": os.path.join(root, "plain.py"), "content": "# 一\nx = 1\n"}})
        check(reason_of(proc) is not None, "Write 非 repo 目錄的新檔 → 全部算新增")


def cases_bad_payload():
    bad = [
        "", "not json", "[]", "null", "{}",
        {"tool_name": "Edit"},
        {"tool_name": "Edit", "tool_input": {}},
        {"tool_name": "Edit", "tool_input": {"file_path": "/x/a.go"}},
        {"tool_name": "Edit", "tool_input": {"file_path": "/x/a.go", "old_string": 1, "new_string": ["// c"]}},
        {"tool_name": "MultiEdit", "tool_input": {"file_path": "/x/a.go", "edits": "oops"}},
        {"tool_name": "MultiEdit", "tool_input": {"file_path": "/x/a.go", "edits": [None, 3, {"new_string": "x"}]}},
        {"tool_name": "Write", "tool_input": {"file_path": "/x/a.go"}},
        {"tool_name": "Bash", "tool_input": {"command": "ls"}},
        {"tool_name": "Edit", "tool_input": "str"},
    ]
    for payload in bad:
        proc = run_hook(payload)
        check(silent(proc) and proc.stderr == "", f"壞 payload {str(payload)[:60]!r} → exit 0 無輸出（got {proc.returncode}, {proc.stdout!r}, {proc.stderr!r}）")


def main():
    cases_edit()
    cases_comment_styles()
    cases_exemptions()
    cases_message_format()
    cases_write()
    cases_bad_payload()
    if FAILS:
        print(f"{FAILS} FAILED")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
