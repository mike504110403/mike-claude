#!/usr/bin/env python3
"""只擋新增的 eslint error，給 lint 本來就不乾淨的 repo 用。

用法：
  eslint_new.py --repo <dir> --base-branch <ref> [--base-branch <ref> ...]

base 取各 --base-branch 與 HEAD 的 merge-base 中離 HEAD 最近的一個。只 lint 相對 base 有改動的 js／ts／vue 檔（含未 commit、
untracked），有 error 的檔再 lint 它在 base 的內容（改名的檔對舊路徑），同檔同規則的數量變多才算新增，逐項印
`[FAIL] <檔> <規則> +<增加數>`。結束印 `== eslint_new done ==`。

已知限制：改 eslint 設定讓沒改到的檔變紅不會發現；同檔同規則修一個加一個看不出來。
exit 0＝沒有新增；1＝有新增；2＝參數錯、git 或 eslint 本身失敗。只用 Python 3.9 標準庫。
"""
import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import go_call_allowlist as gca  # noqa: E402
import vs_base  # noqa: E402

SUFFIXES = (".js", ".jsx", ".cjs", ".mjs", ".ts", ".tsx", ".cts", ".mts", ".vue")
BATCH = 200
BASE_JOBS = 4


def eslint(repo, *args, text=None):
    binary = os.path.join(repo, "node_modules", ".bin", "eslint")
    try:
        done = subprocess.run([binary, "--format", "json", "--no-warn-ignored", *args], cwd=repo, input=text,
                              capture_output=True, text=True)
    except OSError as exc:
        raise gca.CheckError(f"無法執行 {binary}：{exc.strerror}") from exc
    if done.returncode not in (0, 1):
        raise gca.CheckError(f"eslint exit {done.returncode}：{done.stderr.strip()[-600:]}")
    try:
        return json.loads(done.stdout) if done.stdout.strip() else []
    except ValueError as exc:
        raise gca.CheckError(f"eslint 輸出不是 JSON：{exc}") from exc


def errors_of(result):
    return Counter(m["ruleId"] or "parse-error" for m in result["messages"] if m["severity"] == 2)


def current_errors(repo, paths):
    found = {}
    for start in range(0, len(paths), BATCH):
        for result in eslint(repo, "--", *paths[start:start + BATCH]):
            if errors_of(result):
                found[os.path.relpath(result["filePath"], repo)] = errors_of(result)
    return found


def base_errors(repo, base, path):
    shown = gca.git(repo, "show", f"{base}:{path}")
    if shown.returncode != 0:
        return Counter()
    results = eslint(repo, "--stdin", "--stdin-filename", path, text=shown.stdout)
    return errors_of(results[0]) if results else Counter()


def nearest_base(repo, branches):
    bases = [vs_base.merge_base(repo, branch) for branch in branches]
    return min(bases, key=lambda base: int(vs_base.git_output(repo, "rev-list", "--count", f"{base}..HEAD")))


def run(args):
    repo = os.path.realpath(vs_base.repo_toplevel(args.repo))
    base = nearest_base(repo, args.base_branch)
    origin = {path: old for path, old in vs_base.changed_paths(repo, base)
              if path.endswith(SUFFIXES) and os.path.isfile(os.path.join(repo, path))}
    now = current_errors(repo, sorted(origin))
    with ThreadPoolExecutor(BASE_JOBS) as pool:
        before = dict(zip(now, pool.map(lambda path: base_errors(repo, base, origin[path]), now)))
    added = [(path, rule, count) for path in sorted(now) for rule, count in sorted((now[path] - before[path]).items())]
    for path, rule, count in added:
        print(f"[FAIL] {vs_base.escape_unsafe(path)} {rule} +{count}")
    print(f"base {base[:12]}，改到 {len(origin)} 檔，既有 error {sum(sum(c.values()) for c in before.values())}")
    print("== eslint_new done ==")
    return 1 if added else 0


def main(argv):
    parser = argparse.ArgumentParser(description="只擋新增的 eslint error")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base-branch", action="append", required=True)
    try:
        return run(parser.parse_args(argv))
    except gca.CheckError as exc:
        print(f"eslint_new: {exc}", file=sys.stderr)
    except Exception as exc:
        print(f"eslint_new: 未預期例外：{type(exc).__name__}: {exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
