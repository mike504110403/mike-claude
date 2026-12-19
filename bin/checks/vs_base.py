#!/usr/bin/env python3
"""相對 merge-base 執行指令，讓 golangci-lint、eslint 等只檢查新增或改動的部分。

用法：
  vs_base.py --repo <dir> --base-branch <ref> [--glob <pattern> ...] -- <cmd...>

--repo 先正規化成 `git rev-parse --show-toplevel`，cmd 的 cwd 與檔案路徑都以它為準。base＝`git merge-base HEAD <base-branch>`。
cmd 中等於 `{base}` 的 token 換成 base hash；等於 `{files}` 的 token 展開成「相對 base 有 ACMRT 改動（含工作區未 commit）的檔，
加上 untracked 檔」中仍存在、且符合任一 --glob 的檔案（fnmatch 比對 repo 相對路徑，`*` 可跨 `/`；沒給 --glob 就不過濾）；`-` 開頭的路徑補 `./` 前綴，避免被 cmd 當成選項。
改動清單用 plumbing `git diff-index --raw`：porcelain `git diff` 會刷新並寫入 .git/index，不該在 write_checks 熱路徑上有寫入副作用。
diff-index 不刷新 index，只被 touch 的檔（stat 變了、內容沒變）仍列為 M 且 worktree 端 sha 為全 0，所以 `{files}` 清單對這類項目以
`git hash-object --no-filters` 算 worktree 內容的 sha，與 base 相同就剔除；diff-index 自身只在改名偵測與 racy-git 內容比對時會執行 clean filter。
清單為空就不執行 cmd、exit 0。cmd 以 list 執行（不經 shell），回傳 cmd 的 exit code。
exit 2＝參數錯、任何 git 指令失敗、cmd 無法啟動、任何未預期例外。只用 Python 3.9 標準庫。
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import go_call_allowlist as gca  # noqa: E402

BASE_TOKEN = "{base}"
FILES_TOKEN = "{files}"
HASH_BATCH = 200
RENAMES_WITHOUT_DELETIONS = ("-M", "--diff-filter=ACMRT")
REGULAR_FILE_MODES = ("100644", "100755")
UNSAFE_CHARS = re.compile(f"{gca.CONTROL_CHARS.pattern}|[\u061c\u200e\u200f\u2028\u2029]")


def git_output(repo, *args):
    result = gca.git(repo, *args)
    if result.returncode != 0:
        raise gca.CheckError(f"git {args[0]} 失敗：{result.stderr.strip() or '沒有輸出'}")
    return result.stdout


def repo_toplevel(repo):
    return git_output(os.path.abspath(repo), "rev-parse", "--show-toplevel").strip()


def merge_base(repo, base_branch):
    return git_output(repo, "merge-base", "HEAD", base_branch).strip()


class RawChange(NamedTuple):
    old_mode: str
    new_mode: str
    old_sha: str
    new_sha: str
    status: str
    path: str
    base_path: str


def parse_raw(output):
    fields = iter(output.split("\0"))
    changes = []
    for meta in fields:
        if meta:
            old_mode, new_mode, old_sha, new_sha, status = meta[1:].split(" ")
            base_path = next(fields)
            path = next(fields) if status[0] in "RC" else base_path
            changes.append(RawChange(old_mode, new_mode, old_sha, new_sha, status, path, base_path))
    return changes


def content_matches_base(repo, changes):
    matching = set()
    for start in range(0, len(changes), HASH_BATCH):
        batch = changes[start:start + HASH_BATCH]
        shas = git_output(repo, "hash-object", "--no-filters", "--", *(c.path for c in batch)).split()
        matching.update(c for c, sha in zip(batch, shas) if sha == c.old_sha)
    return matching


def raw_changes(repo, base_ref, options=RENAMES_WITHOUT_DELETIONS):
    return parse_raw(git_output(repo, "diff-index", "--raw", "--no-abbrev", "-z", *options, base_ref, "--"))


def is_stat_dirty_regular_modification(change):
    return (change.status == "M" and change.old_mode == change.new_mode and change.old_mode in REGULAR_FILE_MODES
            and set(change.new_sha) == {"0"})


def tracked_changes(repo, base_ref, options=RENAMES_WITHOUT_DELETIONS):
    changes = raw_changes(repo, base_ref, options)
    touched_only = content_matches_base(repo, [c for c in changes if is_stat_dirty_regular_modification(c)])
    return [(c.path, c.base_path) for c in changes if c not in touched_only]


def changed_paths(repo, base_ref, options=RENAMES_WITHOUT_DELETIONS):
    untracked = git_output(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    entries = tracked_changes(repo, base_ref, options) + [(path, path) for path in untracked if path]
    return sorted(dict(entries).items())


def changed_files(repo, base, globs):
    names = [path for path, _ in changed_paths(repo, base) if os.path.isfile(os.path.join(repo, path))]
    return [p for p in names if not globs or any(fnmatch.fnmatchcase(p, g) for g in globs)]


def option_safe(path):
    return f"./{path}" if path.startswith("-") else path


def expand(cmd, base, files):
    out = []
    for token in cmd:
        if token == BASE_TOKEN:
            out.append(base)
        elif token == FILES_TOKEN:
            out.extend(option_safe(p) for p in files)
        else:
            out.append(token)
    return out


def parse_args(argv):
    parser = argparse.ArgumentParser(description="相對 merge-base 執行指令")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base-branch", required=True)
    parser.add_argument("--glob", action="append", default=[])
    if "--" not in argv:
        parser.error("需要 `--` 分隔後接要執行的指令")
    split = argv.index("--")
    args = parser.parse_args(argv[:split])
    args.cmd = argv[split + 1:]
    if not args.cmd:
        parser.error("`--` 之後沒有指令")
    return args


def run(args):
    repo = repo_toplevel(args.repo)
    base = merge_base(repo, args.base_branch)
    files = []
    if FILES_TOKEN in args.cmd:
        files = changed_files(repo, base, args.glob)
        if not files:
            print("vs_base: 無改動檔，略過")
            return 0
        print(f"vs_base: 命中 {len(files)} 檔", file=sys.stderr)
    try:
        return subprocess.run(expand(args.cmd, base, files), cwd=repo).returncode
    except OSError as exc:
        raise gca.CheckError(f"無法執行 {args.cmd[0]}：{exc.strerror}") from exc


def escape_unsafe(text):
    return UNSAFE_CHARS.sub(gca.escape_char, text)


def main(argv):
    args = parse_args(argv)
    try:
        return run(args)
    except gca.CheckError as exc:
        print(escape_unsafe(f"vs_base: {exc}"), file=sys.stderr)
        return 2
    except Exception as exc:
        print(escape_unsafe(f"vs_base: 未預期例外 {type(exc).__name__}：{exc}"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
