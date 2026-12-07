"""PostToolUse hook (apply_patch): remind the model when a patch adds whole-line comments; the edit is kept.

Added lines per file are the patch's "+" lines minus its "-" lines as a multiset (same text counts as existing,
so moves and re-indents are not reported). Path validation reuses common.changed_paths.
Reminder goes out as ASCII-escaped hookSpecificOutput.additionalContext (no decision, no block), exit 0 always;
at most MAX_FILES files are listed, the rest are summarised as a count.
Known limits:
- Codex reports every file edit as tool_name "apply_patch" ("Edit"/"Write" are matcher aliases only), so
  Edit/Write payloads carry no old/new text and are ignored.
- Only whole-line comments are judged (stripped line starts with a comment marker); trailing comments are not.
- Block comments are recognised only on the line that starts with /* (or {/* for jsx/tsx).
- Line-by-line, no parsing: multi-line strings, heredocs and YAML block scalars can be misreported.
Any internal error exits 0 silently.
"""
import collections
import json
import os
import re
import sys
from common import changed_paths, read_event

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
FILE_HEADERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ")

MAX_FILES = 10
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


def added_lines(removed, added):
    remaining = collections.Counter(line.strip() for line in removed)
    result = []
    for line in added:
        stripped = line.strip()
        if remaining[stripped] > 0:
            remaining[stripped] -= 1
        else:
            result.append(stripped)
    return result


def patch_sections(event):
    sections = []
    for path, kind in changed_paths(event):
        if kind == "Move":
            sections[-1]["path"] = path
        else:
            sections.append({"path": path, "kind": kind, "removed": [], "added": []})
    index = -1
    for line in event["tool_input"]["command"].splitlines()[1:-1]:
        if line.startswith(FILE_HEADERS):
            index += 1
        elif line.startswith("+"):
            sections[index]["added"].append(line[1:])
        elif line.startswith("-"):
            sections[index]["removed"].append(line[1:])
    return sections


def render(line):
    return CONTROL_CHARS.sub(lambda m: "\\x%02x" % ord(m.group()), line[:MAX_LINE_CHARS])


def build_reminder(findings):
    lines = []
    for name, comments in findings[:MAX_FILES]:
        lines.append("本次寫入新增了 {} 行註解（{}）：".format(len(comments), render(name)))
        lines.extend(render(line) for line in comments[:MAX_SHOWN])
    if len(findings) > MAX_FILES:
        lines.append("另有 {} 個檔".format(len(findings) - MAX_FILES))
    lines.append(RULE)
    return "\n".join(lines)


def main():
    try:
        event = read_event(sys.stdin.buffer, "PostToolUse")
        if event["tool_name"] != "apply_patch":
            return 0
        findings = []
        for section in patch_sections(event):
            ext = os.path.splitext(section["path"].name)[1].lower()
            comments = [line for line in added_lines(section["removed"], section["added"])
                        if is_comment(line, ext) and not EXEMPT.search(line)]
            if comments:
                findings.append((section["path"].name, comments))
        if findings:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": build_reminder(findings)}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
