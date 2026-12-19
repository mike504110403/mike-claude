#!/usr/bin/env python3
"""定點測試：只跑相對 base 有改動（含未 commit、untracked）的 Go package，供開發中快速回饋，不是合併證據。

用法：
  go_quick.py run --repo <dir> --base-ref <hash> [--split <dir> ...] [--timeout <go duration>]
  go_quick.py uncovered --repo <dir> --base-ref <hash> [--split <dir> ...]

一般 package 整包跑。--split 的 package（太大，整包跑不划算）只挑與改到的檔直接相關的測試檔，跑其中全部測試：
  - 改到的測試檔本身；改到的 foo.go 的 foo_test.go 與 foo_*_test.go（foo_bar_test.go 歸給檔名最長相符的 foo_bar.go）；
  - 呼叫了「該檔獨有的函式」的測試檔（先遮掉註解與字串；同 package 有第二處宣告同名的不算獨有）：一般函式認 `name(`，
    方法與跨 package 呼叫認 `.name(` 且名稱要有兩個字以上（`Is`、`Scan`、`read` 會撞標準函式庫，不採信）。
run 依序跑一般 package、各 split package，全部跑完才回傳：有 0、1 以外的 exit code 就回傳它，否則任一失敗回 1。
沒有可跑的 package → 印一行說明、exit 0（verify-run 設定要帶 allow_no_tests）。
uncovered 每個找不到任何直接相關測試的改動印一行 `UNCOVERED <path>`（split package 內對不到測試或被刪的檔、所在 package 沒有
（不帶 //go:build 的）測試檔或已整個移除的 .go、帶 //go:build 的 .go、非 Go 檔；.md 與 bruno/ 除外），最後印 DONE_LINE，有任何一行就 exit 1。
沒列出≠已驗完：間接經過別的函式、以函式值傳遞的用法、呼叫端 package、檔名帶 GOOS／GOARCH 的檔、整包跑的 package 裡被刪的測試檔都不會提示，一律靠完整 verify-run。
exit 2＝參數錯（含 --split 目錄不存在）、git 失敗、指令無法啟動。只用 Python 3.9 標準庫。
"""
import argparse
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import go_call_allowlist as gca  # noqa: E402
import vs_base  # noqa: E402

DONE_LINE = "== go_quick uncovered done =="
TEST_SUFFIX = "_test.go"
TEST_FUNC = re.compile(r"^func\s+(Test\w*)\s*\(\s*\w+\s+\*testing\.T\s*\)", re.MULTILINE)
FUNC = re.compile(r"^func\s+(\([^)]*\)\s*)?([A-Za-z_]\w*)", re.MULTILINE)
CALL = re.compile(r"((?:\.\s*)?)\b([A-Za-z_]\w*)\s*\(")
MULTIWORD = re.compile(r"[a-z0-9][A-Z]")
BUILD_TAG = re.compile(r"^//go:build\s", re.MULTILINE)
EVERY_PATH = ("--no-renames", "--diff-filter=ACDMRT")


class Plan(NamedTuple):
    packages: list
    selected: dict
    uncovered: list


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def stem(path):
    return path.name[:-len(TEST_SUFFIX if is_test(path) else ".go")]


def is_test(path):
    return path.name.endswith(TEST_SUFFIX)


def owner_stem(test, sources):
    owners = [stem(s) for s in sources if f"{stem(test)}_".startswith(f"{stem(s)}_")]
    return max(owners, key=len, default=None)


class SplitPackage:
    def __init__(self, folder):
        self.code = {path: gca.mask_source(read(path))[0] for path in sorted(folder.glob("*.go"))}
        self.sources = [path for path in self.code if not is_test(path)]
        self.functions = {path: set(FUNC.findall(code)) for path, code in self.code.items()}
        self.declarations = Counter(name for found in self.functions.values() for name in {name for _, name in found})
        self.calls = {path: {("." if dot else "") + name for dot, name in CALL.findall(code)}
                      for path, code in self.code.items() if is_test(path) and not has_build_tag(path)}

    def tests_for(self, path):
        if path not in self.code:
            return []
        own = self.own_calls(path)
        related = {test for test, calls in self.calls.items() if own & calls} | self.named_after(path)
        return [name for test in related for name in TEST_FUNC.findall(self.code[test])]

    def own_calls(self, path):
        unique = [(receiver, name) for receiver, name in self.functions[path] if self.declarations[name] == 1]
        return {name for receiver, name in unique if not receiver} | {f".{name}" for _, name in unique if MULTIWORD.search(name)}

    def named_after(self, path):
        if is_test(path):
            return {path}
        return {test for test in self.calls if owner_stem(test, self.sources) == stem(path)}


def is_documentation(path):
    return path.endswith(".md") or path.startswith("bruno/")


def has_build_tag(path):
    return path.is_file() and bool(BUILD_TAG.search(read(path)))


def has_runnable_tests(folder):
    return any(not has_build_tag(test) for test in folder.glob("*" + TEST_SUFFIX))


def split_folder(repo, folder):
    target = Path(repo, folder)
    if not target.is_dir():
        raise gca.CheckError(f"--split 目錄不存在：{folder}")
    return target


def plan(repo, base, split):
    packages, selected, uncovered = set(), {}, []
    split_packages = {folder: SplitPackage(split_folder(repo, folder)) for folder in split}
    for path, _ in vs_base.changed_paths(repo, base, EVERY_PATH):
        if is_documentation(path):
            continue
        target = Path(repo, path)
        folder = Path(path).parent.as_posix()
        if not path.endswith(".go") or has_build_tag(target) or not has_runnable_tests(target.parent):
            uncovered.append(path)
        elif folder not in split:
            packages.add(folder)
        elif names := split_packages[folder].tests_for(target):
            selected.setdefault(folder, set()).update(names)
        else:
            uncovered.append(path)
    return Plan(sorted(packages), {folder: sorted(names) for folder, names in sorted(selected.items())}, uncovered)


def go_test_commands(chosen, timeout):
    base = ["go", "test", "-p", "1", "-timeout", timeout, "-v"]
    if chosen.packages:
        yield base + [f"./{folder}" for folder in chosen.packages]
    for folder, names in chosen.selected.items():
        yield base + ["-run", f"^({'|'.join(names)})$", f"./{folder}"]


def run_tests(repo, chosen, timeout):
    commands = list(go_test_commands(chosen, timeout))
    if not commands:
        print("go_quick: 沒有可跑的 package")
        return 0
    codes = [subprocess.run(command, cwd=repo).returncode for command in commands]
    return next((code for code in codes if code not in (0, 1)), max(codes))


def report_uncovered(chosen):
    for path in chosen.uncovered:
        print(vs_base.escape_unsafe(f"UNCOVERED {path}"))
    print(DONE_LINE)
    return 1 if chosen.uncovered else 0


def parse_args(argv):
    parser = argparse.ArgumentParser(description="只測改到的 Go package")
    parser.add_argument("mode", choices=("run", "uncovered"))
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base-ref", required=True)
    parser.add_argument("--split", action="append", default=[])
    parser.add_argument("--timeout", default="20m")
    return parser.parse_args(argv)


def main(argv):
    args = parse_args(argv)
    try:
        repo = vs_base.repo_toplevel(args.repo)
        chosen = plan(repo, args.base_ref, {Path(folder).as_posix() for folder in args.split})
        return run_tests(repo, chosen, args.timeout) if args.mode == "run" else report_uncovered(chosen)
    except (gca.CheckError, OSError) as exc:
        print(vs_base.escape_unsafe(f"go_quick: {exc}"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
