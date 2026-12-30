#!/usr/bin/env python3
"""branch_policy_guard 探針：在 $TMPDIR 建真 git repo（origin URL 設成對照表內的 ssh 形式），以 subprocess 餵
PreToolUse payload 執行 hook 本體；失敗行印 `FAIL <label>`，任一失敗 exit 1。"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "branch_policy_guard.py")
POLICY = os.path.join(HERE, "branch_policy.json")
HOST = "git.dnspod8.com"
FAILURES = []
SLOWEST = 0.0
GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")


def check(condition, label):
    if not condition:
        FAILURES.append(label)
        print(f"FAIL {label}")


def git(repo, *args):
    done = subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True, env=GIT_ENV)
    return done.stdout.strip()


def make_repo(root, name, url, test, prod, extra=()):
    repo = os.path.join(root, name)
    os.makedirs(repo)
    git(repo, "init", "-q", "-b", prod)
    git(repo, "commit", "-q", "--allow-empty", "-m", prod)
    git(repo, "remote", "add", "origin", url)
    git(repo, "remote", "add", "upstream", url)
    for branch in (test, *extra, "feature/x", "feature/y", "feature/dev", "keep"):
        git(repo, "checkout", "-q", "-b", branch, prod)
        git(repo, "commit", "-q", "--allow-empty", "-m", branch)
    git(repo, "checkout", "-q", prod)
    for branch in (prod, test, *extra, "feature/x", "feature/y", "feature/dev", "keep"):
        for remote in ("origin", "upstream"):
            git(repo, "update-ref", f"refs/remotes/{remote}/{branch}", branch)
    return repo


def at(repo, head):
    if head.startswith("detached:"):
        git(repo, "checkout", "-q", "--detach", head.partition(":")[2])
    else:
        git(repo, "checkout", "-q", head)


def run_hook(payload, hook=HOOK, env=None):
    global SLOWEST
    start = time.monotonic()
    done = subprocess.run([sys.executable, hook], input=payload, capture_output=True, text=True, timeout=15, env=env)
    SLOWEST = max(SLOWEST, time.monotonic() - start)
    return done


def payload_of(command, cwd, tool="Bash"):
    return json.dumps({"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd})


def is_deny(done):
    if done.returncode != 0 or not done.stdout:
        return False
    try:
        out = json.loads(done.stdout)["hookSpecificOutput"]
    except (ValueError, KeyError):
        return False
    return (out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "deny"
            and len(out["permissionDecisionReason"].split("\n")) == 2)


def is_allow(done):
    return done.returncode == 0 and not done.stdout


def expect(label, want, command, repo=None, head=None, cwd=None, tool="Bash", hook=HOOK, env=None):
    if head:
        at(repo, head)
    done = run_hook(payload_of(command, cwd or repo, tool), hook, env)
    check(is_deny(done) if want == "deny" else is_allow(done), f"{label}: {want} <- {command!r} head={head}")


def r1_cases(ctx, repo, label, test, prod, forbidden_starts, extra_forbidden_head):
    forms = {"switch": "git switch -c feat/new {}", "checkout": "git checkout -b feat/new {}",
             "branch": "git branch feat/new {}", "worktree": f"git worktree add -b feat/new {ctx.wt} {{}}"}
    allowed_starts = [f"origin/{prod}", "feature/x", "feature/dev", "refs/heads/feature/x", f"upstream/{prod}"]
    for form, template in forms.items():
        for start in forbidden_starts:
            expect(f"R1 {label} {form}", "deny", template.format(start), repo, "feature/x")
        for start in allowed_starts:
            expect(f"R1 {label} {form}", "allow", template.format(start), repo, "feature/x")
        expect(f"R1 {label} {form} omitted start on test", "deny", template.format("").strip(), repo, test)
        expect(f"R1 {label} {form} omitted start detached at test", "deny", template.format("").strip(), repo,
               f"detached:{test}")
        expect(f"R1 {label} {form} omitted start on feature", "allow", template.format("").strip(), repo, "feature/x")
        for head in extra_forbidden_head:
            expect(f"R1 {label} {form} omitted start on {head}", "deny", template.format("").strip(), repo, head)
    expect(f"R1 {label} switch -C", "deny", f"git switch -C feat/new origin/{test}", repo, "feature/x")
    expect(f"R1 {label} checkout -B", "deny", f"git checkout -B feat/new origin/{test}", repo, "feature/x")
    expect(f"R1 {label} recreate test", "allow", f"git checkout -b {test} origin/{test}", repo, "feature/x")
    expect(f"R1 {label} switch -C test", "allow", f"git switch -C {test} origin/{test}", repo, "feature/x")
    expect(f"R1 {label} worktree existing test", "allow", f"git worktree add {ctx.wt} {test}", repo, "feature/x")
    expect(f"R1 {label} worktree origin test", "allow", f"git worktree add {ctx.wt} origin/{test}", repo, "feature/x")
    expect(f"R1 {label} worktree detach", "allow", f"git worktree add --detach {ctx.wt} origin/{test}", repo, "feature/x")
    expect(f"R1 {label} worktree no -b no start on test", "deny", f"git worktree add {ctx.wt}", repo, test)
    expect(f"R1 {label} worktree no -b no start on feature", "allow", f"git worktree add {ctx.wt}", repo, "feature/x")
    expect(f"R1 {label} worktree basename is test", "allow", f"git worktree add {ctx.wt}/{test}", repo, test)
    expect(f"R1 {label} branch --merged", "allow", f"git branch --merged {test}", repo, test)
    expect(f"R1 {label} branch -u", "allow", f"git branch -u origin/{test}", repo, test)
    expect(f"R1 {label} branch --list", "allow", "git branch --list 'feature/*'", repo, test)
    expect(f"R1 {label} branch -f", "allow", f"git branch -f feat/new origin/{test}", repo, "feature/x")
    expect(f"R1 {label} branch -d", "allow", "git branch -d feature/y", repo, test)
    expect(f"R1 {label} branch -m", "allow", f"git branch -m feat/old origin/{test}", repo, "feature/x")
    expect(f"R1 {label} switch existing", "allow", f"git switch {test}", repo, "feature/x")
    expect(f"R1 {label} checkout existing", "allow", f"git checkout {test}", repo, "feature/x")


def main():
    root = tempfile.mkdtemp(prefix="bpg-")

    class Ctx:
        wt = os.path.join(root, "wt")

    ctx = Ctx()
    lot_url = f"git@{HOST}:kabo/lottory/backend/forever.git"
    lot = make_repo(root, "lot", lot_url, "online", "m5-prod", extra=("dev", "m8-online"))
    gold = make_repo(root, "gold", f"git@{HOST}:gold-price/gold-price.git", "dev", "prod")
    draw = make_repo(root, "draw", f"ssh://git@{HOST}:2222/kabo/lottory/drawing-center/api.git", "online", "main",
                     extra=("dev",))
    outside = make_repo(root, "outside", "git@github.com:someone/else.git", "online", "m5-prod", extra=("dev",))
    otherhost = make_repo(root, "otherhost", "git@other.example.com:kabo/lottory/backend/forever.git", "online",
                          "m5-prod", extra=("dev",))
    nourl = os.path.join(root, "nourl")
    os.makedirs(nourl)
    git(nourl, "init", "-q", "-b", "online")
    git(nourl, "commit", "-q", "--allow-empty", "-m", "x")

    r1_cases(ctx, lot, "lottery", "online", "m5-prod",
             ["online", "origin/online", "origin/m8-online", "refs/remotes/origin/online", "refs/heads/online", "remotes/origin/online",
              "upstream/online", "dev", "origin/dev"], ["dev"])
    r1_cases(ctx, gold, "gold", "dev", "prod", ["dev", "origin/dev", "refs/remotes/origin/dev", "refs/heads/dev"], [])
    r1_cases(ctx, draw, "drawing", "online", "main", ["online", "origin/online", "dev"], ["dev"])
    expect("R1 gold: online is forbidden", "deny", "git switch -c feat/new online", gold, "feature/x")
    expect("R1 local branch named feature/dev is not a remote ref", "allow", "git switch -c n feature/dev", lot,
           "feature/x")
    expect("R1 unknown remote prefix is not a remote ref", "allow", "git switch -c n nosuch/online", lot, "feature/x")

    for label, command in [
        ("merge", "git merge online"), ("merge origin", "git merge origin/online"),
        ("merge options", "git merge --no-edit -m 'sync' origin/online"), ("merge refs/heads", "git merge refs/heads/online"),
        ("merge upstream remote", "git merge upstream/online"), ("merge dev", "git merge dev"),
        ("merge M8 test", "git merge origin/m8-online"),
        ("merge origin/dev", "git merge origin/dev"), ("merge second ref", "git merge feature/y origin/online"),
        ("pull", "git pull origin online"), ("pull refs", "git pull origin refs/heads/online"),
        ("pull rebase flag", "git pull --rebase origin online"), ("pull dev", "git pull origin dev"),
        ("pull plus refspec", "git pull origin +online:online"),
        ("rebase", "git rebase origin/online"), ("rebase with branch", "git rebase online feature/y"),
        ("rebase --onto newbase", "git rebase --onto origin/online origin/m5-prod feature/x"),
        ("rebase --onto=", "git rebase --onto=origin/online origin/m5-prod feature/x"),
        ("rebase dev", "git rebase dev"),
    ]:
        expect(f"R2 {label}", "deny", command, lot, "feature/x")
    expect("R2 detached elsewhere", "deny", "git merge origin/online", lot, "detached:feature/x")
    for label, command in [
        ("merge prod", "git merge origin/m5-prod"), ("merge feature", "git merge feature/y"),
        ("merge feature/dev", "git merge feature/dev"), ("merge --abort", "git merge --abort"),
        ("pull plain", "git pull"), ("pull feature", "git pull origin feature/x"),
        ("rebase --onto prod", "git rebase --onto origin/m5-prod origin/online feature/x"),
        ("rebase prod", "git rebase origin/m5-prod"), ("rebase --continue", "git rebase --continue"),
        ("log", "git log online"), ("diff", "git diff origin/online"), ("commit msg", 'git commit -m "merge online"'),
        ("grep", "grep online file.txt"), ("fetch", "git fetch origin online"), ("branch -D", "git branch -D feature/y"),
    ]:
        expect(f"R2 allow {label}", "allow", command, lot, "feature/x")
    expect("R1 no cross-site base", "deny", "git branch m8-online origin/online", lot, "online")
    expect("R2 no cross-site merge", "deny", "git merge origin/online", lot, "m8-online")
    expect("R2 check every ref", "deny", "git merge origin/m8-online origin/online", lot, "m8-online")
    expect("R2 no reverse cross-site merge", "deny", "git merge --no-ff origin/m8-online", lot, "online")
    expect("R2 M8 sync", "allow", "git merge origin/m8-online", lot, "m8-online")
    expect("R2 gold dev", "deny", "git merge origin/dev", gold, "feature/x")
    expect("R2 gold online is forbidden", "deny", "git merge origin/online", gold, "feature/x")
    expect("R2 on test: pull", "allow", "git pull", lot, "online")
    expect("R2 on test: pull origin", "allow", "git pull origin online", lot, "online")
    expect("R2 on test: merge origin same name", "allow", "git merge origin/online", lot, "online")
    expect("R2 on test: rebase origin", "allow", "git rebase origin/online", lot, "online")
    expect("R2 on test: rebase onto test with branch arg", "deny", "git rebase online feature/y", lot, "online")
    expect("R2 on dev (forbidden): merge origin/dev", "allow", "git merge origin/dev", lot, "dev")

    expect("R3 no --no-ff", "deny", "git merge feature/x", lot, "online")
    expect("R3 --no-ff", "allow", "git merge --no-ff feature/x", lot, "online")
    expect("R3 --no-ff -m", "allow", "git merge -m 'msg' --no-ff feature/x", lot, "online")
    expect("R3 --no-ff then --ff", "deny", "git merge --no-ff --ff feature/x", lot, "online")
    expect("R3 --no-ff then --ff-only", "deny", "git merge --no-ff --ff-only feature/x", lot, "online")
    expect("R3 --ff then --no-ff", "allow", "git merge --ff --no-ff feature/x", lot, "online")
    expect("R3 --ff-only", "deny", "git merge --ff-only origin/feature/x", lot, "online")
    expect("R3 prod into test", "allow", "git merge origin/m5-prod", lot, "online")
    expect("R3 refs/remotes prod", "allow", "git merge refs/remotes/origin/m5-prod", lot, "online")
    expect("R3 test sync", "allow", "git merge origin/online", lot, "online")
    expect("R3 merge --abort", "allow", "git merge --abort", lot, "online")
    expect("R3 two features one flag-less", "deny", "git merge feature/x feature/y", lot, "online")
    expect("R3 detached at test tip", "deny", "git merge feature/x", lot, "detached:online")
    expect("R3 detached at test tip with --no-ff", "allow", "git merge --no-ff feature/x", lot, "detached:online")
    expect("R3 detached elsewhere", "allow", "git merge feature/x", lot, "detached:feature/y")
    expect("R3 feature branch merging feature", "allow", "git merge feature/x", lot, "feature/y")
    expect("R3 gold dev", "deny", "git merge feature/x", gold, "dev")
    expect("R3 gold --no-ff", "allow", "git merge --no-ff feature/x", gold, "dev")
    expect("R3 gold prod", "allow", "git merge origin/prod", gold, "dev")
    expect("R3 on m5-prod not judged", "allow", "git merge feature/x", lot, "m5-prod")

    expect("HEAD sim switch then pull same", "allow", "git switch online && git pull origin online", lot, "feature/x")
    expect("HEAD sim checkout then merge feature", "deny", "git checkout online && git merge feature/x", lot, "feature/x")
    expect("HEAD sim switch away then merge test", "deny", "git switch feature/y && git merge origin/online", lot,
           "online")
    expect("HEAD sim switch to test then no-ff merge", "allow", "git switch online && git merge --no-ff feature/x", lot,
           "feature/x")
    expect("HEAD sim switch -c unknown", "allow", "git switch -c n origin/m5-prod && git merge online", lot, "feature/x")
    expect("HEAD sim checkout -b unknown", "allow", "git checkout -b n origin/m5-prod && git merge online", lot,
           "feature/x")
    expect("HEAD sim reset unknown", "allow", "git reset --hard origin/m5-prod && git merge online", lot, "feature/x")
    expect("HEAD sim rebase unknown", "allow", "git rebase origin/m5-prod && git merge online", lot, "feature/x")
    expect("HEAD sim checkout non-branch unknown", "allow", "git checkout README.md && git merge online", lot,
           "feature/x")
    expect("HEAD sim other repo unaffected", "deny", f"git -C {gold} switch dev && git merge online", lot, "feature/x")
    expect("HEAD sim unknown is per repo", "deny",
           f"git -C {gold} reset --hard && git merge online", lot, "feature/x")

    expect("repo -C overrides outside cwd", "deny", f"git -C {lot} merge online", lot, "feature/x", cwd=outside)
    expect("repo -C overrides table cwd on test", "deny", f"git -C {lot} merge feature/x", lot, "online", cwd=gold)
    expect("repo -C outside while cwd is table repo", "allow", f"git -C {outside} merge online", lot, "feature/x")
    expect("repo cd", "deny", f"cd {lot} && git merge online", lot, "feature/x", cwd=outside)
    expect("repo cd outside", "allow", f"cd {outside} && git merge online", lot, "feature/x", cwd=lot)
    expect("repo cd relative", "deny", f"cd {root} && cd lot && git merge online", lot, "feature/x", cwd=outside)
    expect("repo cd with variable unknown", "allow", "cd $SOMEWHERE && git merge online", lot, "feature/x")
    expect("repo cd with glob unknown", "allow", f"cd {root}/l* && git merge online", lot, "feature/x")
    expect("repo cd to home", "allow", "cd ~ && git merge online", lot, "feature/x")
    expect("repo subshell cd restored", "allow", f"(cd {lot} && git status) && git merge online", outside, None)
    expect("repo subshell cd applies inside", "deny", f"(cd {lot} && git merge online)", lot, "feature/x", cwd=outside)
    expect("repo -C relative to cd", "deny", f"cd {root} && git -C lot merge online", lot, "feature/x", cwd=outside)
    expect("repo -C relative to cwd", "deny", "git -C lot merge online", lot, "feature/x", cwd=root)
    expect("repo --git-dir unknown", "allow", f"git --git-dir={lot}/.git merge online", lot, "feature/x", cwd=outside)
    os.makedirs(os.path.join(lot, "sub"))
    expect("repo subdirectory", "deny", "git merge online", lot, "feature/x", cwd=os.path.join(lot, "sub"))
    expect("segment ;", "deny", "git status; git merge online", lot, "feature/x")
    expect("segment newline", "deny", "git status\ngit merge online", lot, "feature/x")
    expect("segment && ||", "deny", "true && git status || git merge online", lot, "feature/x")
    expect("segment |", "deny", "git log | cat && git merge online", lot, "feature/x")
    expect("segment backslash newline", "deny", "git merge \\\n online", lot, "feature/x")
    expect("segment multi-line quoted message", "allow", 'git commit -m "line1\nline2 git merge online"', lot, "feature/x")
    expect("segment merge in quotes", "allow", 'git commit -m "x && git merge online"', lot, "feature/x")
    expect("segment echo", "allow", 'echo "git merge online"', lot, "feature/x")
    expect("segment later is violation after allowed first", "deny",
           "git merge origin/m5-prod && git merge origin/online", lot, "feature/x")
    expect("prefix env", "deny", "env FOO=1 git merge online", lot, "feature/x")
    expect("prefix assignment", "deny", "FOO=1 git merge online", lot, "feature/x")
    expect("prefix command", "deny", "command git merge online", lot, "feature/x")
    expect("prefix time nice", "deny", "time nice -n 5 git merge online", lot, "feature/x")
    expect("git global -c", "deny", "git -c core.editor=true merge online", lot, "feature/x")
    expect("git global --no-pager", "deny", "git --no-pager merge online", lot, "feature/x")
    expect("git absolute path", "deny", "/usr/bin/git merge online", lot, "feature/x")
    expect("redirect 2>&1", "deny", "git merge online 2>&1", lot, "feature/x")
    expect("redirect > file", "deny", "git merge online > /dev/null", lot, "feature/x")
    expect("redirect keeps branch arg", "allow", "git branch feat/new 2>/dev/null", lot, "feature/x")

    expect("comment line then violation", "deny", "# 同步測試站\ngit merge origin/online", lot, "feature/x")
    expect("trailing comment then violation", "deny", "git status  # 確認\ngit merge online", lot, "feature/x")
    expect("hash inside word is not a comment", "deny", "git merge feature/x#1 && git merge online", lot, "feature/x")
    expect("hash after separator is a comment", "allow", "git status;# git merge online", lot, "feature/x")
    expect("comment hides the rest of its own line", "allow", "git status # git merge online", lot, "feature/x")
    expect("comment with apostrophe then violation", "deny", "git status # don't\ngit merge online", lot, "feature/x")
    expect("comment swallows later separators on its line", "allow", "echo hi # x && git merge online", lot, "feature/x")
    expect("hash inside quotes is not a comment", "deny", "git log --grep '#' && git merge online", lot, "feature/x")
    expect("heredoc body to file", "allow", "cat > notes.md <<'X'\ngit merge origin/online\nX", lot, "feature/x")
    expect("heredoc body to commit -F", "allow",
           "git commit -F - <<'EOF'\nmsg\ngit checkout -b hotfix/a online\nEOF", lot, "feature/x")
    expect("heredoc then violation", "deny", "cat <<EOF\ngit status\nEOF\ngit merge online", lot, "feature/x")
    expect("heredoc dash strips tabs", "deny", "cat <<-EOF\n\tgit status\n\tEOF\ngit merge online", lot, "feature/x")
    expect("two heredocs on one line", "deny", "cat <<A <<B\ngit merge online\nA\ngit merge online\nB\ngit merge online",
           lot, "feature/x")
    expect("heredoc unterminated hides the rest", "allow", "cat <<EOF\ngit merge online", lot, "feature/x")
    expect("herestring is not a heredoc", "deny", "cat <<<word\ngit merge online", lot, "feature/x")
    expect("heredoc inside command substitution quotes", "allow",
           "git commit -m \"$(cat <<'EOF'\ngit merge online\nEOF\n)\"", lot, "feature/x")
    expect("keyword if/then", "deny", "if git diff --quiet; then git merge online; fi", lot, "feature/x")
    expect("keyword while do", "deny", "while true; do git merge online; done", lot, "feature/x")
    expect("keyword else", "deny", "if false; then true; else git merge online; fi", lot, "feature/x")
    expect("keyword negation", "deny", "! git merge online", lot, "feature/x")
    expect("keyword brace group", "deny", "{ git merge online; }", lot, "feature/x")
    expect("keyword then cd", "deny", f"if true; then cd {lot}; git merge online; fi", lot, "feature/x", cwd=outside)
    expect("prefix timeout", "deny", "timeout 60 git merge online", lot, "feature/x")
    expect("prefix timeout options", "deny", "timeout -s KILL -k 5 60 git merge online", lot, "feature/x")
    expect("prefix timeout non-git", "allow", "timeout 60 sleep 1", lot, "feature/x")
    expect("worktree existing local branch by basename", "allow", f"git worktree add {ctx.wt}/keep", lot, "online")
    expect("worktree fresh basename from test", "deny", f"git worktree add {ctx.wt}/fresh", lot, "online")
    expect("worktree -d detaches", "allow", f"git worktree add -d {ctx.wt}", lot, "online")
    expect("worktree -d with start", "allow", f"git worktree add -d {ctx.wt} origin/online", lot, "feature/x")
    expect("worktree --orphan", "allow", f"git worktree add --orphan -b feat/new {ctx.wt}", lot, "online")
    expect("worktree --detach without start", "allow", f"git worktree add --detach {ctx.wt}", lot, "online")
    expect("merge after --", "deny", "git merge -- dev", lot, "feature/x")
    expect("merge origin after --", "deny", "git merge --no-edit -- origin/online", lot, "feature/x")
    expect("merge feature after --", "allow", "git merge -- feature/y", lot, "feature/x")
    expect("merge feature after -- on test", "deny", "git merge -- feature/y", lot, "online")
    expect("rebase after --", "deny", "git rebase -- origin/online", lot, "feature/x")
    expect("pull after --", "deny", "git pull -- origin online", lot, "feature/x")
    expect("checkout paths after -- are not a start", "allow", "git checkout -b feat/new -- online", lot, "feature/x")

    expect("outside repo R1", "allow", "git switch -c n origin/online", outside, "feature/x")
    expect("outside repo R2", "allow", "git merge origin/online", outside, "feature/x")
    expect("outside repo R3", "allow", "git merge feature/x", outside, "online")
    expect("same path other host", "allow", "git merge origin/online", otherhost, "feature/x")
    expect("no origin url", "allow", "git merge online", nourl, None)
    expect("not a git directory", "allow", "git merge online", cwd=root)
    expect("missing cwd directory", "allow", "git merge online", cwd=os.path.join(root, "nope"))
    expect("log", "allow", "git log online", lot, "feature/x")
    expect("diff", "allow", "git diff origin/online", lot, "feature/x")
    expect("commit message", "allow", 'git commit -m "merge online"', lot, "feature/x")
    expect("grep", "allow", "grep online notes.txt", lot, "feature/x")
    expect("path containing git", "allow", "ls ~/.git-things/online", lot, "feature/x")
    expect("Monitor R2", "deny", "git merge online", lot, "feature/x", tool="Monitor")
    expect("Monitor R3", "deny", "git merge feature/x", lot, "online", tool="Monitor")
    expect("other tool", "allow", "git merge online", lot, "feature/x", tool="Read")
    expect("drawing prod is main", "allow", "git merge origin/main", draw, "online")
    expect("drawing R3", "deny", "git merge feature/x", draw, "online")

    at(lot, "feature/x")
    for label, raw in [("garbage", "not json"), ("empty", ""), ("empty object", "{}"), ("list", "[]"),
                       ("no tool_input", json.dumps({"tool_name": "Bash"})),
                       ("command not str", json.dumps({"tool_name": "Bash", "tool_input": {"command": 7}, "cwd": lot})),
                       ("cwd not str", json.dumps({"tool_name": "Bash", "tool_input": {"command": "git merge online"},
                                                   "cwd": 5})),
                       ("no cwd", json.dumps({"tool_name": "Bash", "tool_input": {"command": "git merge online"}}))]:
        check(is_allow(run_hook(raw)), f"bad payload {label}: allow")
    check(is_allow(run_hook(payload_of("git merge online", lot), env=dict(os.environ, PATH=os.path.join(root, "nobin")))),
          "git unavailable: allow")

    copies = os.path.join(root, "copies")
    for name, content in [("good", None), ("missing", False), ("bad json", "{not json"), ("not object", "[]"),
                          ("repos not object", '{"repos": []}'), ("entry malformed", json.dumps(
                              {"repos": {f"{HOST}/kabo/lottory/backend/forever": {"test": "online"}}})),
                          ("entry wrong types", json.dumps({"repos": {f"{HOST}/kabo/lottory/backend/forever": {
                              "test": 1, "prod": 2, "forbidden_bases": "online"}}}))]:
        folder = os.path.join(copies, name.replace(" ", "-"))
        os.makedirs(folder)
        hook = shutil.copy(HOOK, folder)
        if content is None:
            shutil.copy(POLICY, folder)
        elif content is not False:
            with open(os.path.join(folder, "branch_policy.json"), "w", encoding="utf-8") as f:
                f.write(content)
        expect(f"policy file {name}", "deny" if content is None else "allow", "git merge online", lot, "feature/x",
               hook=hook)

    check(SLOWEST < 3.0, f"every run finishes within 3s (slowest {SLOWEST:.2f}s)")
    timeout_cases(root, lot)
    site_cases(root)
    policy_cases()
    shutil.rmtree(root, ignore_errors=True)
    print(f"{len(FAILURES)} failed")
    return 1 if FAILURES else 0


def timeout_cases(root, repo):
    fakebin = os.path.join(root, "slowbin")
    os.makedirs(fakebin)
    fake = os.path.join(fakebin, "git")
    with open(fake, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\nexec sleep 10\n")
    os.chmod(fake, 0o755)
    env = dict(os.environ, PATH=fakebin + os.pathsep + os.environ["PATH"])
    at(repo, "feature/x")
    runs = [subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
            for _ in range(16)]
    for number, process in enumerate(runs):
        out, _ = process.communicate(payload_of("git merge online", repo), timeout=15)
        check(process.returncode == 0 and not out, f"git hangs: hook exits 0 silently (run {number}, rc {process.returncode})")


def site_table(path):
    if path == "kabo/lottory/backend/auto-bet":
        return None, {"m5": {"test": "online", "prod": "m5-prod"}, "m8": {"test": None, "prod": "m8-prod"}}
    if path == "kabo/lottory/frontend/frontend":
        return None, {"m5": {"test": "online", "prod": "m5-prod"}}
    if path in ("apollo/m6_web", "kabo/lottory/frontend/backend",
                *(f"kabo/lottory/backend/{name}" for name in ("forever", "game-core", "game-hub-v2", "lottery-platform"))):
        prod = "prod" if path == "apollo/m6_web" else "m5-prod"
        return "main", {"m5": {"test": "online", "prod": prod}, "m8": {"test": "m8-online", "prod": "m8-prod"}}
    return None, None


def site_cases(root):
    home = os.path.join(root, "home")
    needs = os.path.join(home, ".claude", "needs")
    os.makedirs(os.path.join(needs, "done"))
    for slug, text in {"m5": "# x\n站別：M5/M6\n", "m8": "站別：M8；備註\n", "both": "點頭：\n站別： 兩站（主管定案）\n",
                       "none": "# 沒寫\n", "typo": "站別：全部\n", "done/old": "站別：兩站\n", "half": "站別:M8，先不上 M5\n",
                       "real-m8": "站別：M5／M6\n"}.items():
        with open(os.path.join(needs, slug + ".md"), "w", encoding="utf-8") as f:
            f.write(text)
    env = dict(os.environ, HOME=home)
    url = f"git@{HOST}:kabo/lottory/backend/game-core.git"
    repo = make_repo(root, "sites", url, "online", "m5-prod", extra=("dev", "m8-online", "m8-prod", "main", "feature/both",
                                                                     "feature/m8", "feature/m5", "feature/none"))
    auto = make_repo(root, "auto", f"git@{HOST}:kabo/lottory/backend/auto-bet.git", "online", "m5-prod", extra=("m8-prod", "main"))

    front = make_repo(root, "front", f"git@{HOST}:kabo/lottory/frontend/frontend.git", "online", "m5-prod", extra=("m8-prod", "main"))

    def run(want, command, head="keep", at_repo=repo, says=""):
        at(at_repo, head)
        done = run_hook(payload_of(command, at_repo), env=env)
        check((is_deny(done) and says in json.loads(done.stdout)["hookSpecificOutput"]["permissionDecisionReason"]) if want == "deny" else is_allow(done), f"sites {want} {says}: {command} on {head}")

    starts = {"m5": "m5-prod", "m8": "m8-prod", "both": "main", "both-v2": "main", "old": "main"}
    for slug, line in starts.items():
        for start in ("main", "m5-prod", "m8-prod"):
            run("allow" if start == line else "deny", f"git worktree add ../wt-{slug} -b feature/new-{slug} origin/{start}"
                .replace("feature/new-", "hotfix/"), says="" if start == line else f"origin/{line}")
    run("deny", "git switch -c hotfix/both origin/m8-online", says="origin/main")
    run("allow", "git switch -c hotfix/both origin/feature/x")
    run("deny", "git switch -c hotfix/both", "m5-prod", says="origin/main")
    for slug in ("none", "typo", "missing"):
        run("deny", f"git checkout -b hotfix/{slug} origin/m5-prod", says=f"needs/{slug}.md")
    for name in ("release/m8-prod-2027-01-01", "wt/none/a", "chore/none"):
        run("allow", f"git branch {name} origin/m8-prod")
    run("deny", "git branch hotfix/both origin/m5-prod", at_repo=auto, says="hotfix/both-m8 從 origin/m8-prod")
    run("deny", "git branch hotfix/both origin/main", at_repo=auto, says="每站各開一條")
    run("allow", "git branch hotfix/both-m5 origin/m5-prod", at_repo=auto)
    run("allow", "git branch hotfix/both-m8-v2 origin/m8-prod", at_repo=auto)
    run("deny", "git branch hotfix/both-m8 origin/m5-prod", at_repo=auto, says="origin/m8-prod")
    run("deny", "git branch hotfix/both-v2 origin/m5-prod", at_repo=auto, says="hotfix/both-v2-m5")
    run("allow", "git branch hotfix/both-v2-m5 origin/m5-prod", at_repo=auto)
    run("allow", "git branch hotfix/real-m8 origin/m5-prod", at_repo=auto)
    run("deny", "git branch hotfix/half origin/m5-prod", says="origin/m8-prod")
    run("deny", "git branch hotfix/both-m8 origin/m8-prod", says="needs/both-m8.md")
    for slug, start in (("both", "main"), ("both", "m8-prod"), ("m5", "m8-prod"), ("m5", "main")):
        run("deny", f"git worktree add ../x -b hotfix/{slug} origin/{start}", at_repo=front, says="origin/m5-prod")
    run("deny", "git branch hotfix/m8 origin/m5-prod", at_repo=front, says="不含這個 repo 的站")
    for slug in ("both", "m5"):
        run("allow", f"git branch hotfix/{slug} origin/m5-prod", at_repo=front)
    run("deny", "git merge origin/m8-prod", "m5-prod", at_repo=front)
    for ref in ("refs/remotes/stale/feature/x", "remotes/stale/x"):
        run("deny", f"git merge {ref}", "online", at_repo=auto, says="--no-ff")
    run("allow", "git branch hotfix/m8 origin/m8-prod", at_repo=auto)
    run("deny", "git branch hotfix/both origin/main", at_repo=auto)

    for head, merged in (("m5-prod", "m8-prod"), ("m8-prod", "m5-prod"), ("online", "m8-prod"), ("m8-online", "m5-prod"),
                         ("main", "m5-prod"), ("main", "m8-prod"), ("feature/both", "m5-prod"), ("feature/m8", "main"),
                         ("feature/m5", "m8-prod")):
        run("deny", f"git merge --no-ff origin/{merged}", head)
    for head, merged in (("m5-prod", "main"), ("m8-prod", "main"), ("online", "m5-prod"), ("m8-online", "m8-prod"), ("online", "main"),
                         ("m8-online", "main"), ("feature/both", "main"), ("feature/m8", "m8-prod"), ("feature/none", "m5-prod")):
        run("allow", f"git merge origin/{merged}", head)
    for head in ("online", "m8-online", "detached:m8-online"):
        run("deny", "git merge feature/x", head, says="--no-ff")
        run("allow", "git merge --no-ff feature/x", head)


def policy_cases():
    spec = importlib.util.spec_from_file_location("branch_policy_guard", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with open(POLICY, encoding="utf-8") as f:
        repos = json.load(f)["repos"]
    groups = [
        (["kabo/lottory/backend/forever", "kabo/lottory/backend/game-core", "kabo/lottory/backend/game-hub-v2",
          "kabo/lottory/backend/lottery-platform", "kabo/lottory/frontend/backend"],
         "online", "m5-prod", {"online", "dev"}),
        (["kabo/lottory/frontend/frontend"], "online", "m5-prod", {"main", "m8-prod"}),
        (["kabo/lottory/drawing-center/api", "kabo/lottory/drawing-center/backend",
          "kabo/lottory/backend/m6-member-scraper"], "online", "main", {"online", "dev"}),
        (["apollo/m6_web"], "online", "prod", {"online", "dev"}),
        (["kabo/lottory/backend/auto-bet"], "online", "m5-prod", {"online", "dev", "main"}),
        (["gold-price/gold-price", "gold-price/frontend/gold_frontend", "gold-price/frontend/gold_backend",
          "gold-price/academy/academy-api", "gold-price/academy/academy-frontend", "gold-price/activity/activity-api",
          "gold-price/activity/activity-backend", "gold-price/activity/activity-frontend"], "dev", "prod", {"dev"}),
        (["gold-recycle/recycle-api", "gold-recycle/recycle-backend", "gold-recycle/recycle-frontend"],
         "dev", "prod", {"dev"}),
        (["tg-hook/auto-transfer", "tg-hook/tgbot-backend"], "dev", "prod", {"dev"}),
        (["kabo/lottory/line-entry", "secretcard/backend/secret-card-system"], "dev", "main", {"dev"}),
    ]
    expected = {f"{HOST}/{path}": (test, prod, forbidden | {"dev", "online", "m8-online"}) for paths, test, prod, forbidden in groups for path in paths}
    check(len(expected) == 26, "policy table lists 26 repos")
    check(set(repos) == set(expected), "policy keys equal the 26 repos")
    for key, entry in repos.items():
        path = key.partition("/")[2]
        check(key == f"{HOST}/{module.network_path(f'git@{HOST}:{path}.git')}", f"policy key normalized: {key}")
        check(entry["test"] in entry["forbidden_bases"], f"forbidden_bases contains test: {key}")
        want = expected.get(key)
        check(want is not None and (entry["test"], entry["prod"], set(entry["forbidden_bases"])) == want,
              f"policy entry matches table: {key}")
        check((entry.get("shared"), entry.get("sites")) == site_table(path), f"policy sites match table: {key}")


if __name__ == "__main__":
    sys.exit(main())
