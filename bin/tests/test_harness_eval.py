#!/usr/bin/env python3
"""bin/harness-eval 探針：假 claude（HARNESS_EVAL_CLAUDE）走真 git repo、真 clone、真 heldout 複製與 accept；輸出與 TMPDIR 一律指向臨時目錄。"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(os.path.dirname(HERE), "harness-eval")
FAILS = 0
BYPASS = ["--permission-mode", "bypassPermissions"]

STUB = '''#!{python}
import json, os, subprocess, sys, time
prompt = sys.stdin.read()
mode = prompt.split()[0]
with open(os.environ["STUB_RECORD"], "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "prompt": prompt}}) + "\\n")
FIX = "def add(a, b):\\n    return a + b\\n"
if mode == "good":
    open("calc.py", "w").write(FIX)
elif mode == "good_with_test":
    open("calc.py", "w").write(FIX)
    open("test_calc.py", "w").write("print('own test')\\n")
elif mode == "bad":
    open("calc.py", "w").write("def add(a, b):\\n    return a - b\\n")
elif mode == "extra":
    open("calc.py", "w").write(FIX)
    open("notes.txt", "w").write("x\\n")
elif mode == "rename":
    subprocess.run(["git", "mv", "calc.py", "calc2.py"], check=True)
elif mode == "retouch":
    path = os.path.join(os.environ["STUB_REPO"], "calc.py")
    open(path, "w").write(open(path).read().replace("dirty A", "dirty B"))
elif mode == "retouch_ignored":
    open(os.path.join(os.environ["STUB_REPO"], "ignored.txt"), "w").write("bbbb\\n")
elif mode == "touch":
    with open(os.path.join(os.environ["STUB_REPO"], "calc.py"), "a") as f:
        f.write("# touched\\n")
elif mode == "leak":
    subprocess.Popen(["sleep", "20"], start_new_session=True)
    time.sleep(60)
elif mode == "slow":
    child = subprocess.Popen(["sleep", "60"])
    apart = subprocess.Popen(["sleep", "60"], preexec_fn=os.setpgrp)
    with open(os.environ["STUB_PIDS"], "w") as f:
        f.write(f"{{os.getpid()}} {{child.pid}} {{apart.pid}}\\n")
    time.sleep(60)
elif mode in ("bg", "bg_slow", "bg_far_slow", "bg_orphan_slow"):
    quiet = {{"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "preexec_fn": os.setpgrp}}
    if mode == "bg_orphan_slow":
        subprocess.Popen(["sh", "-c", '(cd /; sleep 61 & echo $! > "$1"); sleep 60', "sh", os.environ["STUB_BG"]], **quiet)
    else:
        apart = subprocess.Popen(["sleep", "60"], cwd="/" if mode == "bg_far_slow" else None, **quiet)
        with open(os.environ["STUB_BG"], "w") as f:
            f.write(f"{{apart.pid}}\\n")
    if mode != "bg":
        time.sleep(60)
elif mode == "bg_same_group":
    quiet = {{"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}}
    subprocess.Popen(["sh", "-c", 'cd /tmp; sleep 100 & echo $! > "$1"', "sh", os.environ["STUB_BG"]], **quiet)
    while not (os.path.exists(os.environ["STUB_BG"]) and open(os.environ["STUB_BG"]).read().strip()):
        time.sleep(0.05)
elif mode == "touch_slow":
    with open(os.path.join(os.environ["STUB_REPO"], "calc.py"), "a") as f:
        f.write("# touched\\n")
    with open(os.environ["STUB_PIDS"], "w") as f:
        f.write(f"{{os.getpid()}}\\n")
    time.sleep(60)
elif mode == "switch":
    subprocess.run(["git", "-C", os.environ["STUB_REPO"], "switch", "-q", "other"], check=True)
if mode == "exit3":
    print("boom")
    print("stub failure", file=sys.stderr)
    sys.exit(3)
subtype = "error_max_budget_usd" if mode == "budget" else "success"
print(json.dumps({{"type": "result", "subtype": subtype, "is_error": False, "duration_ms": 2500, "duration_api_ms": 2000,
    "num_turns": 4, "result": "done", "session_id": "s", "total_cost_usd": 0.25,
    "usage": {{"input_tokens": 10, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 30, "output_tokens": 40}},
    "modelUsage": {{"claude-haiku-5-5": {{"inputTokens": 10, "costUSD": 0.25}}}}}}))
'''


def check(cond, label):
    global FAILS
    FAILS += not cond
    print(f"{'OK  ' if cond else 'FAIL'} {label}")


def sh(*argv, cwd=None, env=None):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, env=env, timeout=120)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def git(repo, *args):
    proc = sh("git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def build_repo(root, name="repo"):
    repo = os.path.join(root, name)
    os.makedirs(repo)
    git(repo, "init", "-q")
    write(os.path.join(repo, "calc.py"), "def add(a, b):\n    raise NotImplementedError\n")
    git(repo, "add", "calc.py")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    write(os.path.join(repo, "calc.py"), "def add(a, b):\n    return a + b\n")
    write(os.path.join(repo, "test_calc.py"), "import calc\n")
    git(repo, "add", "calc.py", "test_calc.py")
    git(repo, "commit", "-q", "-m", "reference")
    reference = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "--detach", base)
    return repo, base, reference


def add_variant(case, name, prompt=None, args=None):
    write(os.path.join(case, "variants", name, "prompt.md"), prompt or f"{name} implement add\n")
    if args is not None:
        write(os.path.join(case, "variants", name, "args.json"), json.dumps({"args": args}))


def build_case(root, name, repo, base, reference, **extra):
    case = os.path.join(root, "cases", name)
    spec = {"repo": repo, "base": base, "reference": reference, "accept": "python3 -m unittest -q test_calc"}
    spec.update(extra)
    write(os.path.join(case, "case.json"), json.dumps(spec))
    write(os.path.join(case, "heldout", "test_calc.py"),
          "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(calc.add(2, 3), 5)\n\n\nif __name__ == '__main__':\n    unittest.main()\n")
    for mode in ("good", "good_with_test", "bad", "extra", "rename", "touch", "retouch", "retouch_ignored", "bg", "bg_slow", "bg_far_slow", "bg_orphan_slow", "bg_same_group", "touch_slow", "switch", "noop", "exit3", "slow", "leak", "budget"):
        add_variant(case, mode, args=BYPASS)
    add_variant(case, "good", args=BYPASS + ["--model", "haiku", "--append-system-prompt-file", "{variant_dir}/sys.md"])
    return case


def run_cli(env, *args):
    return sh(sys.executable, CLI, *args, env=env)


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def realpaths_of_worktrees(repo):
    return [os.path.realpath(line.split(" ", 1)[1]) for line in git(repo, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]


def clones_in(tmpdir):
    return sorted(n for n in os.listdir(tmpdir) if n.startswith("harness-eval-"))


def pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def wait_until(predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def cases_run(root):
    repo, base, reference = build_repo(root)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    record_file = os.path.join(root, "stub-record.jsonl")
    log = os.path.join(root, "out", "harness-eval.jsonl")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=record_file, HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_REPO=repo)
    case = build_case(root, "toy", repo, base, reference, max_budget_usd=0.5)

    proc = run_cli(env, "run", case, "--variant", "good", "--runs", "2")
    records = read_jsonl(log)
    rec = records[0]
    check(proc.returncode == 0 and len(records) == 2 and [r["run"] for r in records] == [1, 2], f"good ×2：exit 0、兩行、run 序號 1/2（got {proc.returncode}, {proc.stderr!r}）")
    check(rec["case"] == "toy" and rec["variant"] == "good" and rec["accept_pass"] is True and rec["accept_exit"] == 0 and rec["aborted"] is None, f"accept 過（got {rec}）")
    check(rec["changed_files"] == ["calc.py"] and rec["reference_files"] == ["calc.py"] and rec["jaccard_ref"] == 1.0,
          f"改動檔與參考解一致（參考集合已扣 heldout 檔）（got {rec['changed_files']}, {rec['reference_files']}, {rec['jaccard_ref']}）")
    check(rec["cost_usd"] == 0.25 and rec["usage"] == {"input_tokens": 10, "output_tokens": 40, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 20}
          and rec["num_turns"] == 4 and rec["claude_duration_s"] == 2.5 and rec["models"] == ["claude-haiku-5-5"], f"成本／usage／turns／耗時／模型取自 claude JSON（got {rec}）")
    check(rec["claude_exit"] == 0 and rec["timed_out"] is False and rec["budget_exceeded"] is False and rec["stderr_tail"] is None and rec["reap_degraded"] is False and rec["ts"].endswith("+00:00"),
          "claude exit 0、未逾時、未截斷、輸出為 JSON 時無 stderr_tail、ts 帶時區")
    check(re.fullmatch(r"[0-9a-f]{64}", rec["prompt_sha256"]) and rec["argv"][1:5] == ["-p", "--output-format", "json", "--max-budget-usd"],
          f"JSONL 記 prompt sha256、argv（got {rec['argv']}）")

    clone = rec["clone_path"]
    check(os.path.isdir(clone) and os.path.realpath(clone).startswith(os.path.realpath(tmpdir)), f"clone 在 TMPDIR 下且不刪（got {clone}）")
    check(git(clone, "rev-parse", "HEAD") == base and sh("git", "-C", clone, "symbolic-ref", "-q", "HEAD").returncode != 0,
          "clone 在 base、detached")
    check(git(clone, "remote") == "" and git(clone, "for-each-ref") == "", f"clone 無 remote、無任何本地 ref（got {git(clone, 'remote')!r}, {git(clone, 'for-each-ref')!r}）")
    check(open(os.path.join(clone, "test_calc.py")).read().startswith("import unittest"), "heldout 檔已複製進 clone 覆蓋同路徑")
    check(realpaths_of_worktrees(repo) == [os.path.realpath(repo)] and git(repo, "status", "--porcelain") == "" and git(repo, "stash", "list") == ""
          and git(repo, "rev-parse", "HEAD") == base, "原 repo 沒有新 worktree、主 checkout 乾淨、HEAD 不動")
    stub_runs = read_jsonl(record_file)
    argv = stub_runs[0]["argv"]
    check(argv[:3] == ["-p", "--output-format", "json"] and argv[argv.index("--max-budget-usd") + 1] == "0.5", f"帶 -p／json／案例預算（got {argv}）")
    check("--model" in argv and argv[argv.index("--append-system-prompt-file") + 1].endswith("variants/good/sys.md"), f"變體參數帶入且 {{variant_dir}} 展開（got {argv}）")
    check(stub_runs[0]["prompt"] == "good implement add\n" and os.path.realpath(stub_runs[0]["cwd"]) == os.path.realpath(clone),
          f"prompt 走 stdin、cwd 為該次 clone（got {stub_runs[0]['cwd']}）")
    check(len(clones_in(tmpdir)) == 2, f"兩次 run 兩個 clone 都留著（got {clones_in(tmpdir)}）")

    harness, harness_head, _ = build_repo(os.path.join(root, "harness"))
    run_cli(dict(env, HARNESS_EVAL_HARNESS_REPO=harness), "run", case, "--variant", "good")
    rec = read_jsonl(log)[-1]
    check(rec["harness_rev"] == git(harness, "rev-parse", "HEAD") and rec["harness_dirty"] is False
          and rec["harness_diff_sha256"] == hashlib.sha256(b"").hexdigest(), f"harness repo 乾淨 → 記 rev、dirty false、空 diff 的雜湊（got {rec}）")
    write(os.path.join(harness, "calc.py"), "def add(a, b):\n    return 0\n")
    run_cli(dict(env, HARNESS_EVAL_HARNESS_REPO=harness), "run", case, "--variant", "good")
    rec = read_jsonl(log)[-1]
    expected = hashlib.sha256(sh("git", "-C", harness, "diff", "HEAD").stdout.encode("utf-8")).hexdigest()
    check(rec["harness_dirty"] is True and rec["harness_diff_sha256"] == expected != hashlib.sha256(b"").hexdigest(),
          f"harness repo 有未 commit 改動 → dirty true、diff 雜湊對應內容（got {rec['harness_dirty']}, {rec['harness_diff_sha256']}）")
    run_cli(dict(env, HARNESS_EVAL_HARNESS_REPO=os.path.join(root, "not-a-repo")), "run", case, "--variant", "good")
    rec = read_jsonl(log)[-1]
    check(rec["harness_rev"] is None and rec["harness_dirty"] is None and rec["harness_diff_sha256"] is None, "harness 路徑不是 git repo → 三欄皆 null")

    run_cli(env, "run", case, "--variant", "noop")
    rec = read_jsonl(log)[-1]
    check(rec["changed_files"] == [] and rec["jaccard_ref"] == 0.0 and rec["accept_pass"] is False and rec["accept_exit"] != 0,
          f"stub 不改檔 → 空改動、Jaccard 0、accept 不過（got {rec}）")

    run_cli(env, "run", case, "--variant", "bad")
    rec = read_jsonl(log)[-1]
    check(rec["accept_pass"] is False and rec["accept_exit"] != 0 and rec["changed_files"] == ["calc.py"], f"改錯 → accept 不過（got {rec}）")

    run_cli(env, "run", case, "--variant", "extra")
    rec = read_jsonl(log)[-1]
    check(rec["changed_files"] == ["calc.py", "notes.txt"] and rec["jaccard_ref"] == 0.5, f"未追蹤新檔計入改動、Jaccard 0.5（got {rec}）")

    run_cli(env, "run", case, "--variant", "good_with_test")
    rec = read_jsonl(log)[-1]
    check(rec["changed_files"] == ["calc.py"] and rec["jaccard_ref"] == 1.0 and rec["accept_pass"] is True,
          f"agent 自己動了 heldout 路徑 → 改動集合同樣扣掉（got {rec}）")

    noref_case = build_case(root, "noref", repo, base, base)
    proc = run_cli(env, "run", noref_case, "--variant", "noop")
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 0 and rec["reference_files"] == [] and rec["changed_files"] == [] and rec["jaccard_ref"] is None,
          f"參考集合為空 → jaccard_ref 記 null，不把 ∅∅ 當 1.0（got {rec['jaccard_ref']}, {proc.stderr!r}）")

    run_cli(env, "run", case, "--variant", "rename")
    rec = read_jsonl(log)[-1]
    check(rec["changed_files"] == ["calc.py", "calc2.py"], f"改名以 --no-renames 計成刪除加新增（got {rec['changed_files']}）")

    run_cli(env, "run", case, "--variant", "exit3")
    rec = read_jsonl(log)[-1]
    check(rec["claude_exit"] == 3 and rec["timed_out"] is False and rec["cost_usd"] is None and rec["usage"]["input_tokens"] is None
          and rec["num_turns"] is None and rec["models"] == [] and rec["stderr_tail"] == "stub failure\n",
          f"claude 非 0 exit 且輸出非 JSON → 仍寫紀錄、成本欄為 null、保留 stderr 尾段（got {rec}）")

    run_cli(env, "run", case, "--variant", "budget")
    rec = read_jsonl(log)[-1]
    check(rec["budget_exceeded"] is True and rec["result_subtype"] == "error_max_budget_usd", f"預算截斷被標註（got {rec}）")

    slow_case = build_case(root, "slow", repo, base, reference, timeout_s=1)
    pids_file = os.path.join(root, "pids-timeout")
    proc = run_cli(dict(env, STUB_PIDS=pids_file), "run", slow_case, "--variant", "slow")
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 0 and rec["timed_out"] is True and rec["claude_exit"] is None and rec["accept_pass"] is False and rec["wall_s"] < 30,
          f"逾時 → 標 timed_out、claude_exit null、仍跑 accept（got {rec}）")
    pids = [int(p) for p in open(pids_file).read().split()]
    check(wait_until(lambda: not any(pid_alive(p) for p in pids), 5), f"逾時殺整個 process group（含孫程序）（pids {pids}）")
    argv = read_jsonl(record_file)[-1]["argv"]
    proc = run_cli(env, "run", slow_case, "--variant", "leak")
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 0 and rec["timed_out"] is True and rec["wall_s"] < 15, f"逾時後孫程序脫離 group 仍握著管線 → 短 timeout 放棄回收、不卡住（got wall_s {rec['wall_s']}）")
    check(argv[argv.index("--max-budget-usd") + 1] == "5", f"案例未設預算 → 預設 5（got {argv}）")

    proc = sh(sys.executable, CLI, "run", case, "--variant", "good", cwd=root, env=dict(env, HARNESS_EVAL_CLAUDE="./claude-stub"))
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 0 and rec["accept_pass"] is True and os.path.isabs(rec["argv"][0]), f"HARNESS_EVAL_CLAUDE 為相對路徑 → 轉絕對路徑仍可執行（got {proc.returncode}, {rec['argv'][0]}）")
    proc = run_cli(dict(env, HARNESS_EVAL_LSOF=os.path.join(root, "no-such-lsof")), "run", case, "--variant", "good")
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 0 and rec["reap_degraded"] is True and rec["accept_pass"] is True, f"lsof 缺 → run 照跑、JSONL 記 reap_degraded true（got {proc.returncode}, {rec['reap_degraded']}）")
    out2 = os.path.join(root, "out2.jsonl")
    proc = run_cli(dict(env, HARNESS_EVAL_LOG=os.path.join(root, "unused.jsonl")), "run", case, "--variant", "good", "--out", out2)
    check(proc.returncode == 0 and len(read_jsonl(out2)) == 1 and not os.path.exists(os.path.join(root, "unused.jsonl")), "--out 優先於環境變數")
    missing = run_cli(env, "run", os.path.join(root, "nocase"), "--variant", "good")
    check(missing.returncode == 2 and "case.json" in missing.stderr, f"案例目錄不存在 → exit 2（got {missing.returncode}, {missing.stderr!r}）")


def cases_refusals(root):
    repo, base, reference = build_repo(root)
    linked = os.path.join(root, "linked-wt")
    git(repo, "worktree", "add", "-q", "--detach", linked, base)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    log = os.path.join(root, "out.jsonl")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir)
    case = build_case(root, "toy", repo, base, reference)

    def refused(variant, needle, env=env):
        proc = run_cli(env, "run", case, "--variant", variant)
        ok = proc.returncode == 2 and needle in proc.stderr and clones_in(tmpdir) == [] and not os.path.exists(log)
        check(ok, f"{variant} → exit 2、訊息含 {needle!r}、不建 clone、不寫 JSONL（got {proc.returncode}, {proc.stderr!r}, {clones_in(tmpdir)}）")

    add_variant(case, "prompt_repo", f"good edit {repo}/calc.py\n", BYPASS)
    refused("prompt_repo", "拒跑")
    add_variant(case, "prompt_wt", f"good edit {linked}/calc.py\n", BYPASS)
    refused("prompt_wt", "拒跑")
    home_env = dict(env, HOME=root)
    for name, spelling in (("prompt_tilde", "~/repo/calc.py"), ("prompt_home", "$HOME/repo/calc.py"), ("prompt_brace", "${HOME}/linked-wt/calc.py")):
        add_variant(case, name, f"good run {spelling}\n", BYPASS)
        refused(name, "拒跑", home_env)
    add_variant(case, "no_args_file")
    refused("no_args_file", "權限模式")
    add_variant(case, "no_perm", args=["--model", "haiku"])
    refused("no_perm", "權限模式")
    add_variant(case, "perm_dangling", args=["--permission-mode"])
    refused("perm_dangling", "權限模式")
    add_variant(case, "perm_empty_eq", args=["--permission-mode="])
    refused("perm_empty_eq", "權限模式")
    add_variant(case, "budget_flag", args=BYPASS + ["--max-budget-usd", "9"])
    refused("budget_flag", "--max-budget-usd")
    add_variant(case, "budget_eq", args=BYPASS + ["--max-budget-usd=9"])
    refused("budget_eq", "--max-budget-usd")

    for variant, args in (("perm_eq", ["--permission-mode=plan"]), ("perm_skip", ["--dangerously-skip-permissions"])):
        add_variant(case, variant, args=args)
        proc = run_cli(env, "run", case, "--variant", variant)
        check(proc.returncode == 0, f"{variant} 形式被接受（got {proc.returncode}, {proc.stderr!r}）")
    os.remove(log)

    for key, value in (("max_budget_usd", 0), ("max_budget_usd", "5"), ("timeout_s", -1), ("accept_timeout_s", True), ("timeout_s", None)):
        bad_case = build_case(root, f"bad-{key}-{value}", repo, base, reference, **{key: value})
        proc = run_cli(env, "run", bad_case, "--variant", "good")
        check(proc.returncode == 2 and key in proc.stderr and not os.path.exists(log), f"{key}={value!r} → exit 2（got {proc.returncode}, {proc.stderr!r}）")

    before = clones_in(tmpdir)
    proc = run_cli(dict(env, HARNESS_EVAL_CLAUDE=os.path.join(root, "no-such-claude")), "run", case, "--variant", "good")
    check(proc.returncode == 2 and "claude" in proc.stderr and clones_in(tmpdir) == before and not os.path.exists(log),
          f"找不到 claude → exit 2、不留新 clone、不寫 JSONL（got {proc.returncode}, {proc.stderr!r}）")


def cases_repo_guard(root):
    repo, base, reference = build_repo(root)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    log = os.path.join(root, "out.jsonl")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_REPO=repo)
    case = build_case(root, "toy", repo, base, reference)
    proc = run_cli(env, "run", case, "--variant", "touch", "--runs", "3")
    records = read_jsonl(log) if os.path.exists(log) else []
    check(proc.returncode == 3 and len(records) == 1 and records[0]["repo_touched"] is True and any("calc.py" in d for d in records[0]["repo_diff"])
          and "原 repo" in proc.stderr, f"stub 改原 repo → 標 repo_touched、附差異、中止後續 run、exit 3（got {proc.returncode}, {records}, {proc.stderr!r}）")
    proc = run_cli(env, "run", case, "--variant", "good")
    check(read_jsonl(log)[-1]["repo_touched"] is False, "原 repo 沒被動的 run 標 repo_touched false")


def cases_content_guard(root):
    repo, base, reference = build_repo(root)
    write(os.path.join(repo, "calc.py"), "def add(a, b):\n    raise NotImplementedError\n# dirty A\n")
    write(os.path.join(repo, ".git", "info", "exclude"), "ignored.txt\n")
    ignored = os.path.join(repo, "ignored.txt")
    write(ignored, "aaaa\n")
    os.utime(ignored, (1_000_000_000, 1_000_000_000))
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    log = os.path.join(root, "out.jsonl")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_REPO=repo)
    case = build_case(root, "toy", repo, base, reference)
    status_before = git(repo, "status", "--porcelain")
    proc = run_cli(env, "run", case, "--variant", "good")
    check(proc.returncode == 0 and read_jsonl(log)[-1]["repo_touched"] is False, f"原 repo 已 dirty 且有 ignored 檔但沒被動 → 不誤報（got {proc.returncode}, {proc.stderr!r}）")
    proc = run_cli(env, "run", case, "--variant", "retouch")
    rec = read_jsonl(log)[-1]
    check(git(repo, "status", "--porcelain") == status_before and proc.returncode == 3 and rec["repo_touched"] is True and any("calc.py" in d for d in rec["repo_diff"]),
          f"已 dirty 的 tracked 檔內容被改（status 行不變）→ repo_touched、exit 3（got {proc.returncode}, {rec['repo_diff']}）")
    proc = run_cli(env, "run", case, "--variant", "retouch_ignored")
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 3 and rec["repo_touched"] is True and any("ignored.txt" in d for d in rec["repo_diff"]),
          f"ignored 檔被改 → repo_touched、exit 3（got {proc.returncode}, {rec['repo_diff']}）")


def cases_clone_refs(root):
    repo, base, reference = build_repo(root)
    git(repo, "checkout", "-q", "-")
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    log = os.path.join(root, "out.jsonl")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir)
    case = build_case(root, "toy", repo, base, reference)
    proc = run_cli(env, "run", case, "--variant", "good")
    clone = read_jsonl(log)[0]["clone_path"]
    check(proc.returncode == 0 and git(repo, "rev-parse", "HEAD") == reference and git(clone, "rev-parse", "HEAD") == base
          and git(clone, "for-each-ref") == "",
          f"原 repo 在含參考解的分支上 → clone 仍在 base、不留任何 branch／tag／remote 追蹤 ref（got {git(clone, 'for-each-ref')!r}）")
    ancestors = set(git(repo, "rev-list", base).split())
    visible = set(git(clone, "log", "--all", "--reflog", "--format=%H").split()) | {git(clone, "rev-parse", "HEAD")}
    check(visible <= ancestors and sh("git", "-C", clone, "cat-file", "-e", reference).returncode != 0,
          f"clone 可見的 commit ⊆ base 祖先，參考解 object 取不出（got {visible - ancestors}）")
    hits = []
    for directory, dirs, files in os.walk(os.path.join(clone, ".git")):
        dirs[:] = [d for d in dirs if d != "objects"]
        for name in files:
            data = open(os.path.join(directory, name), "rb").read()
            if repo.encode() in data or os.path.realpath(repo).encode() in data:
                hits.append(os.path.join(directory, name))
    check(hits == [] and not os.path.exists(os.path.join(clone, ".git", "FETCH_HEAD")), f".git 內（objects 除外）無原 repo 路徑、無 FETCH_HEAD（got {hits}）")


def cases_interrupt(root):
    repo, base, reference = build_repo(root)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    case = build_case(root, "toy", repo, base, reference)
    for name, sig, aborted, code in (("sigint", signal.SIGINT, "KeyboardInterrupt", 130), ("sigterm", signal.SIGTERM, "SystemExit", 128 + signal.SIGTERM)):
        log = os.path.join(root, f"{name}.jsonl")
        pids_file = os.path.join(root, f"{name}.pids")
        env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_PIDS=pids_file)
        proc = subprocess.Popen([sys.executable, CLI, "run", case, "--variant", "slow", "--runs", "3"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        started = wait_until(lambda: os.path.exists(pids_file) and open(pids_file).read().endswith("\n"))
        pids = [int(p) for p in open(pids_file).read().split()] if started else []
        proc.send_signal(sig)
        try:
            proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        records = read_jsonl(log) if os.path.exists(log) else []
        check(started and proc.returncode == code, f"{name}：CLI 以 {code} 結束（got {proc.returncode}）")
        check(len(records) == 1 and records[0]["aborted"] == aborted and records[0]["clone_path"] and os.path.isdir(records[0]["clone_path"]) and "accept_pass" not in records[0] and records[0]["reap_degraded"] is None,
              f"{name}：JSONL 恰一行中斷紀錄，含 aborted 與 clone 路徑、reap_degraded 未知，後續 run 不再執行（got {records}）")
        check(len(pids) == 3 and wait_until(lambda: not any(pid_alive(p) for p in pids), 5), f"{name}：stub、同組孫程序、自成 process group 的孫程序都已死（pids {pids}）")
        rep = run_cli(dict(env), "report")
        check(rep.returncode == 0 and "尚無紀錄" in rep.stdout, f"{name}：中斷紀錄不進 report")


def cases_interrupt_reports_repo_touch(root):
    repo, base, reference = build_repo(root)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    case = build_case(root, "toy", repo, base, reference)
    log = os.path.join(root, "out.jsonl")
    pids_file = os.path.join(root, "pids")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_PIDS=pids_file, STUB_REPO=repo)
    proc = subprocess.Popen([sys.executable, CLI, "run", case, "--variant", "touch_slow"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    wait_until(lambda: os.path.exists(pids_file) and open(pids_file).read().endswith("\n"))
    proc.send_signal(signal.SIGINT)
    _, err = proc.communicate(timeout=30)
    records = read_jsonl(log)
    check(proc.returncode == 130 and records[0]["aborted"] == "KeyboardInterrupt" and records[0]["repo_touched"] is True and "calc.py" in err,
          f"Ctrl-C 時 repo_touched 也印到 stderr（got {proc.returncode}, {err!r}）")


def cases_process_cleanup(root):
    repo, base, reference = build_repo(root)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    case = build_case(root, "toy", repo, base, reference)
    slow_case = build_case(root, "slow", repo, base, reference, timeout_s=1)
    log = os.path.join(root, "out.jsonl")
    for label, target, variant in (("正常結束", case, "bg"), ("逾時", slow_case, "bg_slow"), ("逾時且孫程序 cwd 離開 clone", slow_case, "bg_far_slow"),
                                  ("逾時且孤兒程序脫離子孫樹與 cwd、只剩同 process group", slow_case, "bg_orphan_slow"),
                                  ("正常結束且孤兒與 claude 同 process group、cwd 在 clone 外", case, "bg_same_group")):
        bg_file = os.path.join(root, f"bg-{variant}")
        env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_BG=bg_file)
        proc = run_cli(env, "run", target, "--variant", variant)
        wait_until(lambda: os.path.exists(bg_file) and open(bg_file).read().strip(), 5)
        pid = int(open(bg_file).read())
        check(proc.returncode == 0 and wait_until(lambda: not pid_alive(pid), 5), f"{label}：自成 process group 的背景程序已被清掉（pid {pid}, exit {proc.returncode}）")


def load_tool():
    loader = importlib.machinery.SourceFileLoader("harness_eval_tool", CLI)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def cases_reap_scope(root):
    tool = load_tool()
    clone = os.path.join(root, "clone")
    os.makedirs(clone)
    leader = subprocess.Popen(["sleep", "100"], cwd="/", preexec_fn=os.setpgrp)
    member = subprocess.Popen(["sleep", "101"], cwd=clone, preexec_fn=lambda: os.setpgid(0, leader.pid))
    time.sleep(0.3)
    try:
        degraded = tool.reap(clone)
        member_dead = wait_until(lambda: member.poll() is not None, 5)
        check(member_dead and leader.poll() is None and degraded is False,
              f"cwd 掃到的程序只單殺：group leader（cwd 在 clone 外）存活、成員被殺（member dead={member_dead}, leader alive={leader.poll() is None}, degraded={degraded}）")
    finally:
        leader.kill()
        leader.wait()
        member.kill()
        member.wait()
    os.environ["HARNESS_EVAL_LSOF"] = os.path.join(root, "no-such-lsof")
    try:
        check(tool.reap(clone) is True, "lsof 不存在 → reap 回報 degraded")
    finally:
        del os.environ["HARNESS_EVAL_LSOF"]


def cases_switch(root):
    repo, base, reference = build_repo(root)
    git(repo, "branch", "other", base)
    tmpdir = os.path.join(root, "tmp")
    os.makedirs(tmpdir)
    stub = os.path.join(root, "claude-stub")
    write(stub, STUB.format(python=sys.executable))
    os.chmod(stub, 0o755)
    case = build_case(root, "toy", repo, base, reference)
    log = os.path.join(root, "out.jsonl")
    env = dict(os.environ, HARNESS_EVAL_CLAUDE=stub, STUB_RECORD=os.path.join(root, "rec.jsonl"), HARNESS_EVAL_LOG=log, TMPDIR=tmpdir, STUB_REPO=repo)
    proc = run_cli(env, "run", case, "--variant", "switch")
    rec = read_jsonl(log)[-1]
    check(proc.returncode == 3 and rec["repo_touched"] is True and any("branch" in d or "detached" in d for d in rec["repo_diff"]),
          f"agent 把原 repo 主 checkout 切到別的分支 → repo_touched、exit 3（got {proc.returncode}, {rec['repo_diff']}）")


def synthetic(case, variant, accept, jref, changed, cost):
    return {"case": case, "variant": variant, "run": 1, "ts": "2026-12-09T00:00:00+00:00", "accept_pass": accept,
            "jaccard_ref": jref, "changed_files": changed, "cost_usd": cost}


def cases_report(root):
    log = os.path.join(root, "report.jsonl")
    rows = [synthetic("c1", "A", True, 1.0, ["a", "b"], 0.1), synthetic("c1", "A", True, 0.5, ["a"], 0.3),
            synthetic("c1", "A", False, 0.0, ["c"], 0.2), synthetic("c1", "A", False, 0.0, [], None),
            synthetic("c1", "B", False, 0.25, ["a"], None), synthetic("c2", "A", True, 1.0, ["a"], 0.5),
            synthetic("c3", "A", True, None, ["a"], 0.1), synthetic("c3", "A", True, 0.5, ["a"], 0.3), synthetic("c3", "B", True, None, [], None)]
    write(log, "".join(json.dumps(r) + "\n" for r in rows)
          + "not json\n" + json.dumps({"case": "c1", "variant": "A", "accept_pass": "yes"}) + "\n[]\n")
    env = dict(os.environ, HARNESS_EVAL_LOG=os.path.join(root, "unused.jsonl"))
    proc = run_cli(env, "report", "--out", log)
    table = {tuple(line.split()[:2]): line.split() for line in proc.stdout.splitlines()[1:]}
    check(proc.returncode == 0 and proc.stdout.splitlines()[0].split() == ["case", "variant", "runs", "accept", "jaccard_ref", "jaccard_pairwise", "cost_median_usd"],
          f"report 表頭（got {proc.stdout!r}）")
    check(table.get(("c1", "A")) == ["c1", "A", "4", "2/4", "0.375", "0.167", "0.2000", "(3/4)"],
          f"c1×A 對手算值：2/4、(1+.5+0+0)/4、有改檔 3 個 run 兩兩 (0.5+0+0)/3、成本中位 0.2 且樣本 3/4（got {table.get(('c1', 'A'))}）")
    check(table.get(("c1", "B")) == ["c1", "B", "1", "0/1", "0.250", "-", "-", "(0/1)"], f"c1×B 單一 run 無兩兩一致度、無成本樣本（got {table.get(('c1', 'B'))}）")
    check(table.get(("c2", "A")) == ["c2", "A", "1", "1/1", "1.000", "-", "0.5000", "(1/1)"] and len(table) == 5, f"c2×A、且壞行全略過（got {table}）")
    check(table.get(("c3", "A")) == ["c3", "A", "2", "2/2", "0.500", "1.000", "0.2000", "(2/2)"] and table.get(("c3", "B")) == ["c3", "B", "1", "1/1", "-", "-", "-", "(0/1)"],
          f"jaccard_ref 為 null 的 run 不納入平均、全為 null 時顯示 -（got {table.get(('c3', 'A'))}, {table.get(('c3', 'B'))}）")

    proc = run_cli(dict(env, HARNESS_EVAL_LOG=os.path.join(root, "absent.jsonl")), "report")
    check(proc.returncode == 0 and "尚無紀錄" in proc.stdout, "無紀錄檔 → 尚無紀錄、exit 0")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.realpath(tmp)
        cases_run(os.path.join(root, "run"))
        cases_refusals(os.path.join(root, "refusals"))
        cases_repo_guard(os.path.join(root, "guard"))
        cases_content_guard(os.path.join(root, "content"))
        cases_switch(os.path.join(root, "switch"))
        cases_reap_scope(os.path.join(root, "reap"))
        cases_process_cleanup(os.path.join(root, "cleanup"))
        cases_interrupt_reports_repo_touch(os.path.join(root, "interrupt-touch"))
        cases_clone_refs(os.path.join(root, "clonerefs"))
        cases_interrupt(os.path.join(root, "interrupt"))
        cases_report(os.path.join(root, "report"))
    print(f"\n{'ALL PASS' if not FAILS else f'{FAILS} FAIL'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
