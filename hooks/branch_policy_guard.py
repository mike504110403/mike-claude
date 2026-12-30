#!/usr/bin/env python3
"""PreToolUse hook（Bash、Monitor）：公司 repo 的分支鐵則提醒，違規的 git 指令 deny 並給兩行 reason（違反哪條、改用什麼指令）。
只做政策提醒、不是安全邊界：壞 payload、解析失敗、git 失敗、判不出 repo、不在 branch_policy.json、逾時一律放行。
對照表 branch_policy.json 只從本檔所在目錄讀；key 是 origin URL 的 host/path，forbidden_bases 是不准當起點、也不准合進別的分支的分支。
分站的 repo 另有 sites（站名 → 該站的 test、prod；沒有測試線的 test 寫 null）與 shared（兩站共用、不部署的主線）；test、prod 是預設站。
需求給哪站寫在 ~/.claude/needs/<slug>.md（或 needs/done/）的一行「站別：M5／M6」「站別：M8」「站別：兩站」，slug 是分支名去掉 feature/、hotfix/ 與 -v2 這類尾碼。
有兩站而沒有 shared 的 repo（split），兩站都要的需求每站各開一條，分支名加 -m5、-m8。

判定（逐段，任一段違規即 deny）：
- R1 從禁止起點開分支：switch -c/-C、checkout -b/-B、branch <new>、worktree add 的起點指到 forbidden_bases，或省略起點而當前分支在其中。
- R2 把禁止分支合進別的分支：僅同名同步例外，merge／pull／rebase 的 ref 指到 forbidden_bases。
- R3 合進測試站沒帶 --no-ff：當前分支是任一站的測試線，merge 的 ref 不是這條線自己、該站正式線或共用主線而缺 --no-ff。
- R4 分站 repo 開 feature/、hotfix/ 的起點與站別不符、這個 repo 不給那一站，或需求檔沒寫站別；起點不是任何一條線時不判。
- R5 站別正式線互相合併：別站的正式線合進這一站的線或共用主線；需求已寫站別的功能分支，合進不是自己起點的線。

已知漏抓：upstream 為測試站的分支直接 `git pull`；在測試站上 `git pull origin feature/x`；ref 寫成 `T~0`、`T^`、`@{u}`、`-`、
`FETCH_HEAD`；`reset --hard origin/T`、`cherry-pick` 一段測試站；同一條指令內 HEAD 變動後的段；`--git-dir=`、`--work-tree=`、
`GIT_DIR=` 指定的 repo；`bash -c '…'` 內層字串；GitLab 網頁操作；功能分支合進別站的測試線或正式線（正式線由 CI 擋）。
"""
import json
import sys


def wanted_command():
    try:
        data = json.load(sys.stdin)
        command, cwd = data["tool_input"]["command"], data.get("cwd")
        if data["tool_name"] in ("Bash", "Monitor") and isinstance(command, str) and "git" in command.casefold():
            return command, cwd if isinstance(cwd, str) and cwd else None
    except Exception:
        pass
    return None


if __name__ == "__main__":
    REQUEST = wanted_command()
    if REQUEST is None:
        sys.exit(0)

import functools
import os
import re
import shlex
import signal
import subprocess
import time
from typing import NamedTuple, Optional

POLICY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "branch_policy.json")
TIME_LIMIT = 2.8
DEADLINE = time.monotonic() + TIME_LIMIT

URL_PATH = r"(?P<path>[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)/?"
NETWORK_URL = re.compile(r"(?i:https?|ssh|git)://(?:[A-Za-z0-9._-]+@)?(?P<host>[A-Za-z0-9.-]+)(?::\d+)?/" + URL_PATH)
SCP_URL = re.compile(r"(?:[A-Za-z0-9._-]+@)?(?P<host>[A-Za-z0-9.-]+):" + URL_PATH)
URL_FORBIDDEN = re.compile(r"::|[%?#\\\s\x00-\x1f\x7f]")
CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
UNEXPANDABLE = re.compile(r"[$`*?\[{]")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
GIT_LOCATION_ASSIGNMENT = re.compile(r"GIT_(DIR|WORK_TREE)=")
PUNCTUATION = frozenset("&|;()<>")

UNKNOWN = object()
WRAPPER_VALUE_OPTIONS = {"env": frozenset({"-u", "-C", "-S"}), "nice": frozenset({"-n"}), "command": frozenset(),
                         "time": frozenset(), "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"})}
WRAPPER_POSITIONALS = {"timeout": 1}
SHELL_KEYWORDS = frozenset({"then", "do", "else", "elif", "if", "while", "until", "!", "{"})
COMMENT_BOUNDARY = " \t\n;&|()<>"
HEREDOC_START = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
GIT_VALUE_OPTIONS = frozenset({"-c", "--namespace", "--super-prefix", "--config-env", "--exec-path"})
GIT_LOCATION_OPTIONS = frozenset({"--git-dir", "--work-tree"})
SWITCH_VALUES = frozenset({"-c", "-C", "--create", "--force-create", "--conflict"})
CHECKOUT_VALUES = frozenset({"-b", "-B", "--conflict", "--pathspec-from-file"})
WORKTREE_VALUES = frozenset({"-b", "-B", "--reason"})
MERGE_VALUES = frozenset({"-m", "-F", "-s", "-X", "--message", "--file", "--strategy", "--strategy-option", "--into-name",
                          "--cleanup"})
PULL_VALUES = frozenset({"-s", "-X", "-j", "-o", "-m", "-F", "--strategy", "--strategy-option", "--depth", "--deepen",
                         "--shallow-since", "--shallow-exclude", "--jobs", "--server-option", "--negotiation-tip",
                         "--upload-pack", "--message", "--file", "--into-name", "--cleanup"})
REBASE_VALUES = frozenset({"--onto", "-s", "-X", "-x", "-C", "--exec", "--strategy", "--strategy-option", "--whitespace"})
WORK_BRANCH = re.compile(r"(?:feature|hotfix)/([A-Za-z0-9][A-Za-z0-9._-]*)")
SITE_FIELD = re.compile(r"^站別[：:][ \t]*([^\s；;，,。（(]+)", re.MULTILINE)
SITE_SUFFIX = re.compile(r"-(m5|m8)(?:-v\d+)?$")
SITE_CHOICES = {"M5／M6": frozenset({"m5"}), "M8": frozenset({"m8"}), "兩站": frozenset({"m5", "m8"})}
FAST_FORWARD_OPTIONS = frozenset({"--ff", "--no-ff", "--ff-only"})


class Undetermined(Exception):
    pass


class Site(NamedTuple):
    name: str
    test: Optional[str]
    prod: str


class Policy(NamedTuple):
    test: str
    prod: str
    forbidden: frozenset
    shared: Optional[str] = None
    sites: tuple = ()

    @property
    def tests(self):
        return {self.test} | {site.test for site in self.sites if site.test}

    @property
    def lines(self):
        return ({self.shared} if self.shared else set()) | {self.prod} | {site.prod for site in self.sites}

    @property
    def split(self):
        return self.shared is None and len(self.sites) > 1

    def sites_of(self, branch, names):
        """需求給 names 這些站時，這條功能分支負責這個 repo 的哪幾站。"""
        mine = tuple(site for site in self.sites if site.name in names)
        suffix = SITE_SUFFIX.search(branch) if self.split else None
        return tuple(site for site in mine if suffix and site.name == suffix.group(1)) or mine

    def start_line(self, branch, names):
        """該從哪條線開；這個 repo 不給那一站、或沒有一條線能同時給兩站時回 None。"""
        mine = self.sites_of(branch, names)
        return mine[0].prod if len(mine) == 1 else self.shared if mine else None


class GitCall(NamedTuple):
    subcommand: str
    args: list
    directory: Optional[str]


class Scan(NamedTuple):
    positional: list
    options: list

    def value(self, *names):
        found = [value for name, value in self.options if name in names]
        return (found[-1] or None) if found else None

    def has(self, *names):
        return any(name in names for name, _ in self.options)


def repo_identity(path):
    return path.casefold().rstrip("/").removesuffix(".git").rstrip("/")


def parse_remote(url):
    found = None if URL_FORBIDDEN.search(url) else NETWORK_URL.fullmatch(url) or SCP_URL.fullmatch(url)
    if not found or any(segment in (".", "..") for segment in found.group("path").split("/")):
        raise Undetermined(url)
    return found.group("host").casefold(), repo_identity(found.group("path"))


def need_slugs(branch, split):
    """功能分支可能對應的需求名，由最貼近分支名的排起；split 的 repo 分支名可帶站名尾碼。"""
    found = WORK_BRANCH.fullmatch(branch or "")
    if not found:
        return []
    return need_names(found.group(1), split)


def need_names(slug, split):
    names = [slug, re.sub(r"-v\d+$", "", slug)]
    return list(dict.fromkeys(names + ([re.sub(r"(?:-v\d+|-m5|-m8)+$", "", slug)] if split else [])))


def declared_sites(branch, split=False):
    """回 (需求檔名, 站名集合)；不是功能分支兩項都是 None，沒寫或寫錯站別時第二項是 None。"""
    slugs = need_slugs(branch, split)
    if not slugs:
        return None, None
    for slug in slugs:
        for folder in ("needs", "needs/done"):
            try:
                with open(os.path.join(os.path.expanduser("~/.claude"), folder, slug + ".md"), encoding="utf-8") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError):
                continue
            written = SITE_FIELD.search(text)
            return slug + ".md", SITE_CHOICES.get(written.group(1).replace("/", "／")) if written else None
    return slugs[-1] + ".md", None


def parse_sites(entry):
    sites, shared = entry.get("sites", {}), entry.get("shared")
    if not isinstance(sites, dict) or not isinstance(shared, (str, type(None))):
        raise ValueError("sites 或 shared 格式錯")
    parsed = tuple(Site(name, site["test"], site["prod"]) for name, site in sites.items())
    if not all(isinstance(site.prod, str) and isinstance(site.test, (str, type(None))) for site in parsed):
        raise ValueError("sites 格式錯")
    return shared, parsed


def network_path(url):
    return parse_remote(url)[1]


def load_policies(strict=False):
    """strict 給查詢工具用：sites 格式壞就報錯；hook 只提醒，壞的當沒有分站。"""
    with open(POLICY_FILE, encoding="utf-8") as f:
        repos = json.load(f)["repos"]
    policies = {}
    for key, entry in repos.items():
        try:
            test, prod, forbidden = entry["test"], entry["prod"], entry["forbidden_bases"]
        except (KeyError, TypeError):
            continue
        if isinstance(test, str) and isinstance(prod, str) and isinstance(forbidden, list) \
                and all(isinstance(name, str) for name in forbidden):
            try:
                shared, sites = parse_sites(entry)
            except (AttributeError, KeyError, TypeError, ValueError):
                if strict:
                    raise ValueError(f"branch_policy.json 的 {key} 分站設定壞了")
                shared, sites = None, ()
            policies[repo_identity(key)] = Policy(test, prod, frozenset(forbidden), shared, sites)
    return policies


def git_output(directory, *args):
    remaining = DEADLINE - time.monotonic()
    if remaining <= 0:
        raise Undetermined("timeout")
    done = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, timeout=remaining)
    return done.stdout.strip() if done.returncode == 0 else None


class Repo:
    def __init__(self, top, policy):
        self.top, self.policy, self.simulated = top, policy, None

    @functools.cached_property
    def remotes(self):
        return set((git_output(self.top, "remote") or "").split())

    @functools.cached_property
    def real_branch(self):
        branch = git_output(self.top, "symbolic-ref", "--short", "-q", "HEAD")
        if branch:
            return branch
        head = git_output(self.top, "rev-parse", "--verify", "-q", "HEAD")
        if not head:
            raise Undetermined("HEAD")
        for test in (self.policy.test, *sorted(self.policy.tests - {self.policy.test})):
            tips = git_output(self.top, "for-each-ref", "--format=%(objectname)", *self.refs_of(test))
            if head in (tips or "").split():
                return test
        return ""

    @property
    def current(self):
        if self.simulated is UNKNOWN:
            raise Undetermined("HEAD moved")
        return self.real_branch if self.simulated is None else self.simulated

    def refs_of(self, branch):
        return [f"refs/heads/{branch}", *(f"refs/remotes/{remote}/{branch}" for remote in sorted(self.remotes))]

    def branch_exists(self, branch):
        return bool(git_output(self.top, "for-each-ref", "--format=%(refname)", *self.refs_of(branch)))

    def has_local_branch(self, branch):
        return bool(git_output(self.top, "for-each-ref", "--format=%(refname)", f"refs/heads/{branch}"))

    def branch_of(self, ref):
        for prefix in ("refs/remotes/", "remotes/"):
            if ref.startswith(prefix):
                remote, _, name = ref[len(prefix):].partition("/")
                return name if remote in self.remotes and name else None
        if ref.startswith("refs/heads/"):
            return ref[len("refs/heads/"):]
        remote, _, name = ref.partition("/")
        return name if name and remote in self.remotes else ref

    def forbidden_hit(self, refs, current):
        return next((name for name in map(self.branch_of, refs) if name != current and name in self.policy.forbidden), None)


class Registry:
    def __init__(self, policies):
        self.policies, self.tops, self.repos = policies, {}, {}

    def open(self, directory):
        if directory not in self.tops:
            self.tops[directory] = git_output(directory, "rev-parse", "--show-toplevel")
        top = self.tops[directory]
        if top and top not in self.repos:
            self.repos[top] = self.identify(top)
        return self.repos.get(top)

    def identify(self, top):
        url = git_output(top, "config", "--get", "remote.origin.url")
        if not url:
            return None
        try:
            host, path = parse_remote(url)
        except Undetermined:
            return None
        policy = self.policies.get(f"{host}/{path}")
        return Repo(top, policy) if policy else None


def scan(args, value_options, refs_after_separator=False):
    positional, options, queue = [], [], list(args)
    while queue:
        arg = queue.pop(0)
        if arg == "--":
            if refs_after_separator:
                positional.extend(queue)
            break
        if arg.startswith("--"):
            name, has_value, value = arg.partition("=")
            if not has_value and name in value_options and queue:
                value = queue.pop(0)
            options.append((name, value))
        elif arg.startswith("-") and len(arg) > 1:
            for index, letter in enumerate(arg[1:], 1):
                name = "-" + letter
                if name in value_options:
                    options.append((name, arg[index + 1:] or (queue.pop(0) if queue else "")))
                    break
                options.append((name, ""))
        else:
            positional.append(arg)
    return Scan(positional, options)


def bad_start(repo, new, start, command):
    policy = repo.policy
    source = repo.current if start is None else repo.branch_of(start)
    need, names = declared_sites(new, policy.split) if policy.sites else (None, None)
    line = policy.start_line(new, names) if names else policy.prod
    if names and line is None and source in policy.lines | policy.forbidden:
        return no_single_start(policy, new, need, names)
    if source != new and source in policy.forbidden:
        return f"分支鐵則：不得從測試站／禁用分支 {source} 開新分支。", f"請改用：{command} origin/{line}"
    if not need or source not in policy.lines:
        return None
    if not names:
        return (f"分支鐵則：這個 repo 分站，開 {new} 前要先寫明需求給哪站。",
                f"請先在 ~/.claude/needs/{need} 寫一行「站別：M5／M6」「站別：M8」或「站別：兩站」（行首開始、取值照抄，不確定就問 Mike），再重跑")
    if source == line:
        return None
    return (f"分支鐵則：{need} 寫的站別要從 {line} 開，不是 {source}（開錯會夾帶別站內容或漏上一站）。",
            f"請改用：{command} origin/{line}")


def no_single_start(policy, new, need, names):
    if not policy.sites_of(new, names):
        return (f"分支鐵則：{need} 寫的站別不含這個 repo 的站（它只給 {'、'.join(site.name for site in policy.sites)}）。",
                "這個 repo 不用開分支；站別寫錯就先改需求檔（不確定就問 Mike）")
    return (f"分支鐵則：這個 repo 沒有兩站共用的主線，{need} 要每站各開一條。",
            "請改開：" + "、".join(f"{new}-{site.name} 從 origin/{site.prod}" for site in policy.sites))


def create_rule(value_options, create_flags, command):
    def rule(repo, args):
        found = scan(args, value_options)
        new = found.value(*create_flags)
        if new is None:
            return None
        start = found.positional[0] if found.positional else None
        return bad_start(repo, new, start, f"{command} {new}")

    return rule


def branch_rule(repo, args):
    if not 1 <= len(args) <= 2 or any(arg.startswith("-") for arg in args):
        return None
    start = args[1] if len(args) == 2 else None
    return bad_start(repo, args[0], start, f"git branch {args[0]}")


def worktree_rule(repo, args):
    if args[:1] != ["add"]:
        return None
    found = scan(args[1:], WORKTREE_VALUES)
    if not found.positional or found.has("--detach", "-d", "--orphan"):
        return None
    path = found.positional[0]
    start = found.positional[1] if len(found.positional) > 1 else None
    new = found.value("-b", "-B")
    if new is None:
        if start is not None:
            return None
        new = os.path.basename(path.rstrip("/"))
        if repo.has_local_branch(new):
            return None
    return bad_start(repo, new, start, f"git worktree add -b {new} {path}")


def crosses_sites(policy, current, merged):
    owner = next((site for site in policy.sites if site.prod == merged), None)
    if owner is None:
        return False
    if current == policy.shared:
        return True
    return any(current in (site.test, site.prod) for site in policy.sites) and current not in (owner.test, owner.prod)


def merged_into_other(repo, current, refs):
    policy = repo.policy
    names = declared_sites(current, policy.split)[1] if policy.sites else None
    line = (policy.start_line(current, names) if names else None) or policy.prod
    hit = repo.forbidden_hit(refs, current)
    if hit is not None:
        return (f"分支鐵則：{hit} 不得合進其他分支（目前在 {current or 'detached HEAD'}）。",
                f"請改用：git fetch origin && git merge origin/{line}")
    for merged in map(repo.branch_of, refs) if policy.sites else ():
        if crosses_sites(policy, current, merged):
            return (f"分支鐵則：{merged} 是單一站的正式線，不得合進 {current}。",
                    f"兩站都要的改動從 {policy.shared or policy.prod} 開功能分支，分別合進各站")
        if names and merged in policy.lines and merged != line:
            return (f"分支鐵則：{current} 的站別對應 {line}，不得合進 {merged}（會夾帶別站內容或漏上一站）。",
                    f"請改用：git fetch origin && git merge origin/{line}")
    return None


def merge_rule(repo, args):
    found = scan(args, MERGE_VALUES, refs_after_separator=True)
    refs = found.positional
    if not refs:
        return None
    current = repo.current
    violation = merged_into_other(repo, current, refs)
    if violation or current not in repo.policy.tests:
        return violation
    exempt = {current, repo.policy.shared} | {site.prod for site in repo.policy.sites if site.test == current}
    if current == repo.policy.test:
        exempt.add(repo.policy.prod)
    exempt.discard(None)
    fast_forward = [name for name, _ in found.options if name in FAST_FORWARD_OPTIONS]
    if all(repo.branch_of(ref) in exempt for ref in refs) or fast_forward[-1:] == ["--no-ff"]:
        return None
    return (f"分支鐵則：功能分支合進測試站 {current} 必須帶 --no-ff。",
            f"請改用：git merge --no-ff {' '.join(refs)}")


def pull_rule(repo, args):
    refspecs = [spec.lstrip("+").partition(":")[0] for spec in scan(args, PULL_VALUES, refs_after_separator=True).positional[1:]]
    return merged_into_other(repo, repo.current, refspecs)


def rebase_rule(repo, args):
    found = scan(args, REBASE_VALUES, refs_after_separator=True)
    onto = found.value("--onto")
    upstream = [onto] if onto else found.positional[:1]
    rebased = found.positional[1] if len(found.positional) > 1 else repo.current
    return merged_into_other(repo, rebased, upstream)


RULES = {"switch": create_rule(SWITCH_VALUES, ("-c", "-C", "--create", "--force-create"), "git switch -c"),
         "checkout": create_rule(CHECKOUT_VALUES, ("-b", "-B"), "git checkout -b"), "branch": branch_rule, "worktree": worktree_rule,
         "merge": merge_rule, "pull": pull_rule, "rebase": rebase_rule}
HEAD_MOVERS = frozenset({"switch", "checkout", "reset", "rebase"})


def head_after(repo, subcommand, args):
    sole = args[0] if len(args) == 1 and not args[0].startswith("-") else None
    follows_branch = subcommand in ("switch", "checkout") and sole and repo.branch_exists(sole)
    repo.simulated = sole if follows_branch else UNKNOWN


def resolve_dir(base, target):
    if UNEXPANDABLE.search(target):
        return None
    if target.startswith("~"):
        target = os.path.expanduser(target)
        if target.startswith("~"):
            return None
    if os.path.isabs(target):
        return target
    return os.path.join(base, target) if base else None


def skip_heredoc_bodies(command, index, heredocs):
    for strip_tabs, word in heredocs:
        while index < len(command):
            end = command.find("\n", index)
            end = len(command) if end < 0 else end
            line = command[index:end]
            index = min(end + 1, len(command))
            if (line.lstrip("\t") if strip_tabs else line) == word:
                break
    return index


def to_single_line(command):
    out, quote, heredocs, index = [], None, [], 0
    while index < len(command):
        char = command[index]
        if char == "\\" and quote != "'" and index + 1 < len(command):
            out.append(" " if command[index + 1] == "\n" else command[index:index + 2])
            index += 2
        elif quote:
            quote = None if char == quote else quote
            out.append(char)
            index += 1
        elif char in "'\"":
            quote = char
            out.append(char)
            index += 1
        elif char == "#" and (index == 0 or command[index - 1] in COMMENT_BOUNDARY):
            end = command.find("\n", index)
            index = len(command) if end < 0 else end
        elif char == "\n":
            out.append(" ; ")
            index = skip_heredoc_bodies(command, index + 1, heredocs)
            heredocs = []
        elif command.startswith("<<<", index):
            out.append("<<<")
            index += 3
        else:
            started = HEREDOC_START.match(command, index) if char == "<" else None
            if started:
                heredocs.append((bool(started.group(1)), started.group(3)))
            text = started.group(0) if started else char
            out.append(text)
            index += len(text)
    return "".join(out)


def segments(command):
    lexer = shlex.shlex(to_single_line(command), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    segment, skip_next = [], False
    for token in [*lexer, ";"]:
        punctuation = bool(token) and all(char in PUNCTUATION for char in token)
        if skip_next:
            skip_next = False
        elif punctuation and ("<" in token or ">" in token):
            if segment and segment[-1].isdigit():
                segment.pop()
            skip_next = True
        elif punctuation:
            yield segment, token
            segment = []
        else:
            segment.append(token)


def git_call(tokens, cwd):
    index = 0
    while index < len(tokens) and ASSIGNMENT.match(tokens[index]):
        index += 1
    while index < len(tokens) and tokens[index] in WRAPPER_VALUE_OPTIONS:
        wrapper = tokens[index]
        values = WRAPPER_VALUE_OPTIONS[wrapper]
        index += 1
        while index < len(tokens) and (tokens[index].startswith("-") or ASSIGNMENT.match(tokens[index])):
            index += 2 if tokens[index] in values else 1
        index += WRAPPER_POSITIONALS.get(wrapper, 0)
    if index >= len(tokens) or os.path.basename(tokens[index]) != "git":
        return None
    located = not any(GIT_LOCATION_ASSIGNMENT.match(token) for token in tokens[:index])
    base, index = cwd, index + 1
    while index < len(tokens) and tokens[index].startswith("-"):
        option, has_value, _ = tokens[index].partition("=")
        takes_next = not has_value and (option == "-C" or option in GIT_VALUE_OPTIONS | GIT_LOCATION_OPTIONS)
        if option == "-C" and takes_next and index + 1 < len(tokens):
            base = resolve_dir(base, tokens[index + 1])
        elif option in GIT_LOCATION_OPTIONS:
            located = False
        index += 2 if takes_next else 1
    if index >= len(tokens):
        return None
    return GitCall(tokens[index], tokens[index + 1:], base if located else None)


def next_cwd(tokens, cwd):
    if tokens[:1] in (["cd"], ["pushd"]):
        targets = [token for token in tokens[1:] if not token.startswith("-")]
        target = targets[0] if targets else "~"
        return None if target == "-" else resolve_dir(cwd, target)
    return None if tokens[:1] == ["popd"] else cwd


def without_keywords(tokens):
    start = 0
    while start < len(tokens) and tokens[start] in SHELL_KEYWORDS:
        start += 1
    return tokens[start:]


def violation(command, cwd, policies):
    registry, saved = Registry(policies), []
    for words, closer in segments(command):
        tokens = without_keywords(words)
        call = git_call(tokens, cwd) if tokens else None
        if call and call.directory and (call.subcommand in RULES or call.subcommand in HEAD_MOVERS):
            repo = registry.open(call.directory)
            if repo:
                try:
                    found = RULES[call.subcommand](repo, call.args) if call.subcommand in RULES else None
                except Undetermined:
                    found = None
                if found:
                    return found
                if call.subcommand in HEAD_MOVERS:
                    head_after(repo, call.subcommand, call.args)
        cwd = next_cwd(tokens, cwd) if tokens else cwd
        for char in closer:
            if char == "(":
                saved.append(cwd)
            elif char == ")" and saved:
                cwd = saved.pop()
    return None


def main(command, cwd):
    signal.signal(signal.SIGALRM, lambda *_: os._exit(0))
    signal.setitimer(signal.ITIMER_REAL, TIME_LIMIT)
    try:
        found = violation(command, cwd, load_policies())
    except Exception:
        found = None
    signal.setitimer(signal.ITIMER_REAL, 0)
    if found:
        headline, fix = (CONTROL_CHARACTER.sub("?", text) for text in found)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": f"{headline}\n{fix}"}}))


if __name__ == "__main__":
    main(*REQUEST)
