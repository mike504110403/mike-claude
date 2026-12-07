#!/usr/bin/env python3
"""PostToolUse hook（Edit|Write|MultiEdit）：本次工具呼叫新增了整行註解就提醒模型，檔案照樣寫入，不回滾。

新增的行：Edit／MultiEdit 取 new_string 相對 old_string 的 multiset 差集；Write 取 content 相對 git HEAD 版本的差集，
HEAD 沒有該檔或 git 失敗（逾時 2 秒）則全部算新增。
已知限制：
- 只判整行註解（strip 後以註解記號開頭），行尾註解不判，避免 http:// 之類字串誤報。
- 區塊註解只認以 /*（jsx／tsx 另認 {/*）開頭的那一行；以 * 開頭的續行與 */ 不判，以免誤報乘法換行與 CSS 的 * { 選擇器。
- 新增行與舊行文字相同時（包含搬移、重複貼上同一句）視為既有，不提醒；Edit 帶 replace_all 只算一次。
- 逐行判斷、不解析語法，以下會誤報：YAML 的 | 區塊、Python 三引號字串、heredoc 內以註解記號開頭的行、
  JSX 文字裡以 // 開頭的行，以及 Edit 的 new_string 片段本身以 // 開頭（切到字串或區塊中間）。
任何內部錯誤一律靜默 exit 0，不干擾編輯。
"""
import collections
import json
import os
import re
import subprocess
import sys

SLASH_EXTS = {".go", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".swift", ".dart", ".java", ".kt", ".rs", ".c", ".h", ".cpp", ".scss", ".less"}
BLOCK_ONLY_EXTS = {".css"}
JSX_EXTS = {".jsx", ".tsx"}
HASH_EXTS = {".py", ".sh", ".bash", ".zsh", ".rb", ".yaml", ".yml"}
HTML_EXTS = {".vue", ".html"}

LINE_COMMENT = re.compile(r"^//")
BLOCK_COMMENT = re.compile(r"^/\*")
JSX_BLOCK_COMMENT = re.compile(r"^\{/\*")
SWAGGER = r"//\s*@(Summary|Description|Tags|Accept|Produce|Param|Success|Failure|Router|Security|ID|Deprecated|title|version|host|BasePath|securityDefinitions)\b"
EXEMPT = re.compile(
    rf"^(//go:|//nolint|//\s*\+build|//export|{SWAGGER}|#!|#\s*noqa|#\s*type:|#\s*-\*-|#\s*pragma)"
    r"|eslint-disable|@ts-|prettier-ignore|istanbul ignore|biome-ignore"
)
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

GIT_TIMEOUT_SECONDS = 2
MAX_SHOWN = 5
MAX_LINE_CHARS = 120
RULE = "全域寫法規則：新增的碼預設不寫註解。只保留解釋非顯而易見「為什麼」的承重註解，其餘刪掉；確定要保留就不用理會這則提醒。"


def is_comment(line, ext):
    if ext in SLASH_EXTS and LINE_COMMENT.match(line):
        return True
    if ext in SLASH_EXTS | BLOCK_ONLY_EXTS and BLOCK_COMMENT.match(line):
        return True
    if ext in JSX_EXTS and JSX_BLOCK_COMMENT.match(line):
        return True
    if ext in HASH_EXTS and line.startswith("#"):
        return True
    return ext in HTML_EXTS and line.startswith("<!--")


def added_lines(old, new):
    remaining = collections.Counter(line.strip() for line in old.split("\n"))
    added = []
    for line in new.split("\n"):
        stripped = line.strip()
        if remaining[stripped] > 0:
            remaining[stripped] -= 1
        else:
            added.append(stripped)
    return added


def head_version(path):
    try:
        proc = subprocess.run(["git", "-C", os.path.dirname(path) or ".", "show", "HEAD:./" + os.path.basename(path)],
                              capture_output=True, timeout=GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else ""


def new_lines(tool_name, tool_input, path):
    if tool_name == "Edit":
        return added_lines(tool_input["old_string"], tool_input["new_string"])
    if tool_name == "MultiEdit":
        lines = []
        for edit in tool_input["edits"]:
            lines += added_lines(edit["old_string"], edit["new_string"])
        return lines
    if tool_name == "Write":
        return added_lines(head_version(path), tool_input["content"])
    return []


def render(line):
    return CONTROL_CHARS.sub(lambda m: "\\x%02x" % ord(m.group()), line[:MAX_LINE_CHARS])


def build_reason(name, comments):
    shown = [render(line) for line in comments[:MAX_SHOWN]]
    return "\n".join([f"本次寫入新增了 {len(comments)} 行註解（{name}）：", *shown, RULE])


def main():
    try:
        payload = json.load(sys.stdin)
        tool_input = payload["tool_input"]
        path = tool_input["file_path"]
        ext = os.path.splitext(path)[1].lower()
        if ext not in SLASH_EXTS | BLOCK_ONLY_EXTS | HASH_EXTS | HTML_EXTS:
            return
        comments = [line for line in new_lines(payload["tool_name"], tool_input, path)
                    if is_comment(line, ext) and not EXEMPT.search(line)]
        if comments:
            print(json.dumps({"decision": "block", "reason": build_reason(os.path.basename(path), comments)}, ensure_ascii=False))
    except Exception:
        pass


if __name__ == "__main__":
    main()
