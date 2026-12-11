import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import NamedTuple

APPROVE = "放行"
DECLINE = "不放行"
HEADER = "核准"
OPTION_DESCRIPTIONS = {APPROVE: "執行上列動作", DECLINE: "不執行"}
OFFER = ("或請大腦用 AskUserQuestion 原封不動問下列題目（單選，選項「放行」「不放行」）；"
         "Mike 選放行後原樣重跑同一個工具呼叫（10 分鐘內、一次有效）：")
VALID_SECONDS = 600
MAX_QUESTION = 2000
TAIL_BYTES = 4 * 1024 * 1024
CONTENT_FIELDS = {"Bash": ("command",), "Monitor": ("command",), "Edit": ("file_path", "old_string", "new_string"),
                  "Write": ("file_path", "content"), "NotebookEdit": ("notebook_path", "new_source")}
ASK_INPUT_KEYS = {"questions"}
ASK_QUESTION_KEYS = {"question", "header", "options", "multiSelect"}
ASK_OPTION_KEYS = {"label", "description"}
ANSWER_RESULT_KEYS = {"questions", "answers", "annotations"}
T3_ENTRYPOINT = "t3-code"
HUMAN_ENTRYPOINTS = ("cli", T3_ENTRYPOINT)
HUMAN_DECISION_SOURCE = "user_temporary"
TOOL_USE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
SIMPLE_WORD = r"[A-Za-z0-9_./:@=+,~-]+"
SIMPLE_COMMAND = re.compile(rf"(?P<cd>cd {SIMPLE_WORD} && )?(?P<words>(?!env(?: |$))(?![^ ]*=){SIMPLE_WORD}(?: {SIMPLE_WORD})*)")


class Denial(NamedTuple):
    reason: str
    approvable: bool


class Outcome(NamedTuple):
    approved: bool
    reason: str


class Request(NamedTuple):
    payload: dict
    headlines: tuple = ()
    targets: tuple = ()


def escaped(line):
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in line)


def printable(text):
    """控制字元一律跳脫（同 gate-evidence 的 clean）：commit 主旨、檔名不能在 reason 裡偽造一行。"""
    return "\n".join(escaped(line) for line in re.split(r"\r?\n", text))


def one_line(text):
    return printable(text).replace("\n", "\\n")


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def approval_code(request):
    payload = request.payload
    subject = {"tool": payload.get("tool_name"), "cwd": payload.get("cwd"), "input": payload.get("tool_input"),
               "targets": list(request.targets)}
    return hashlib.sha256(canonical_json(subject).encode("utf-8")).hexdigest()[:12]


def shown(text):
    return escaped(text.replace("\\", "\\\\"))


def simple_command(command):
    match = SIMPLE_COMMAND.fullmatch(command) if isinstance(command, str) else None
    return match.group("words").split(" ") if match else None


def content_lines(field, value):
    return [f"{field}：", *(f"  {shown(line)}" for line in value.split("\n"))]


def approval_question(request):
    payload = request.payload
    tool, cwd, tool_input = payload.get("tool_name"), payload.get("cwd"), payload.get("tool_input")
    fields = CONTENT_FIELDS.get(tool) if isinstance(tool, str) else None
    if not fields or not isinstance(cwd, str) or not isinstance(tool_input, dict):
        return None
    if not all(isinstance(tool_input.get(field), str) for field in fields):
        return None
    if "command" in fields and simple_command(tool_input["command"]) is None:
        return None
    settings = [shown(f"{key}={canonical_json(tool_input[key])}") for key in sorted(tool_input) if key not in fields]
    question = "\n".join([f"核准碼 {approval_code(request)}：要放行下列動作嗎？", f"工具：{tool}　目錄：{shown(cwd)}",
                          *(f"擋下原因：{shown(headline)}" for headline in request.headlines),
                          *(f"寫入目標：{shown(target)}" for target in request.targets), *settings,
                          *(line for field in fields for line in content_lines(field, tool_input[field]))])
    return question if len(question) <= MAX_QUESTION else None


def records_with_code(tail, code):
    needle = code.encode("ascii")
    for line in tail.split(b"\n"):
        if needle not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def content_items(record, kind):
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, dict) and item.get("type") == kind]


def use_result(record):
    result = record.get("toolUseResult")
    return result if record.get("type") == "user" and isinstance(result, dict) else None


def answer_key(record, question):
    # T3 Code 以 question.trim() 當題目 id 與作答 key（app.asar 的 claudeUserInputQuestions）
    return question.strip() if record.get("entrypoint") == T3_ENTRYPOINT else question


def answers_to(record, question):
    result = use_result(record)
    return result is not None and isinstance(result.get("answers"), dict) and \
        answer_key(record, question) in result["answers"]


def only_keys(value, allowed):
    return isinstance(value, dict) and set(value) <= allowed


def is_approval_ask(item, question):
    tool_input = item.get("input")
    if item.get("name") != "AskUserQuestion" or not only_keys(tool_input, ASK_INPUT_KEYS):
        return False
    questions = tool_input.get("questions")
    if not isinstance(questions, list) or len(questions) != 1 or not only_keys(questions[0], ASK_QUESTION_KEYS):
        return False
    asked = questions[0]
    options = asked.get("options")
    if not isinstance(options, list) or len(options) != len(OPTION_DESCRIPTIONS) or \
            not all(only_keys(option, ASK_OPTION_KEYS) for option in options):
        return False
    offered = {option.get("label"): option.get("description") for option in options}
    return asked.get("question") == question and asked.get("header") == HEADER and \
        asked.get("multiSelect") is False and offered == OPTION_DESCRIPTIONS


def answered_by_human(record):
    decision = record.get("permissionDecision")
    return record.get("isSidechain") is not True and record.get("entrypoint") in HUMAN_ENTRYPOINTS and \
        isinstance(decision, dict) and decision.get("source") == HUMAN_DECISION_SOURCE


def answer_approves(record, question):
    result = use_result(record)
    if result is None or not answered_by_human(record) or not only_keys(result, ANSWER_RESULT_KEYS) or \
            not isinstance(result.get("questions"), list) or not isinstance(result.get("answers"), dict):
        return False
    key = answer_key(record, question)
    annotations = result.get("annotations", {})
    note = annotations.get(key, {}) if isinstance(annotations, dict) else None
    return isinstance(note, dict) and "unanswered" not in note and result["answers"].get(key) == APPROVE


def answered_at(record):
    stamp = record.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        moment = datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def fresh(record, now):
    moment = answered_at(record)
    return moment is not None and 0 <= (now - moment).total_seconds() <= VALID_SECONDS


def approving_ask_id(tail, code, question, now):
    found = list(records_with_code(tail, code))
    answers = [record for record in found if answers_to(record, question)]
    if not answers or not answer_approves(answers[-1], question) or not fresh(answers[-1], now):
        return None
    asks = {item["id"]: item for record in found if record.get("type") == "assistant"
            for item in content_items(record, "tool_use") if isinstance(item.get("id"), str)}
    return next((item["tool_use_id"] for item in content_items(answers[-1], "tool_result")
                 if isinstance(item.get("tool_use_id"), str) and TOOL_USE_ID.fullmatch(item["tool_use_id"])
                 and is_approval_ask(asks.get(item["tool_use_id"], {}), question)), None)


def mark_used(state_dir, ask_id, guard):
    try:
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(state_dir, f"{ask_id}-{guard}"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        return False
    os.close(fd)
    return True


def consume_if_approved(request, now, tail, state_dir, guard):
    question = approval_question(request)
    if question is None:
        return False
    ask_id = approving_ask_id(tail, approval_code(request), question, now)
    return ask_id is not None and mark_used(state_dir, ask_id, guard)


def transcript_tail(path):
    with open(path, "rb") as f:
        start = max(0, f.seek(0, os.SEEK_END) - TAIL_BYTES)
        f.seek(start)
        data = f.read()
    return data if start == 0 else data.partition(b"\n")[2]


def state_dir():
    return os.path.join(os.path.expanduser("~"), ".claude", "state", "approvals")


def approved_from_transcript(request, guard):
    try:
        tail = transcript_tail(request.payload["transcript_path"])
        return consume_if_approved(request, datetime.now(timezone.utc), tail, state_dir(), guard)
    except Exception:
        return False


def approval_request(payload, denials, targets=()):
    headlines = tuple(dict.fromkeys(denial.reason.split("\n")[0] for denial in denials))
    return Request(payload, headlines, tuple(targets))


def settle(payload, guard, denials, targets=()):
    reason = denials[0].reason
    if not all(denial.approvable for denial in denials):
        return Outcome(False, reason)
    request = approval_request(payload, denials, targets)
    try:
        question = approval_question(request)
    except Exception:
        question = None
    if question is None:
        return Outcome(False, reason)
    if approved_from_transcript(request, guard):
        return Outcome(True, "")
    return Outcome(False, f"{reason}\n{OFFER}\n{question}")
