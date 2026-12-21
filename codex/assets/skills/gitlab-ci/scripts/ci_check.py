#!/usr/bin/env python3
"""GitLab CI 規範的唯讀檢查：不連網、不改檔、不執行專案程式。規則見同 skill 的 SKILL.md。"""
import argparse
import copy
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

PROTECTED = {"SSH_PRIVATE_KEY", "PROD_SSH_PRIVATE_KEY", "ONLINE_SSH_PRIVATE_KEY"}
RESERVED = {"variables", "workflow", "default", "stages", "include", "spec", "image", "services",
            "before_script", "after_script", "cache", "types"}
DEFAULT_KEYS = {"after_script", "artifacts", "before_script", "cache", "hooks", "id_tokens", "image",
                "interruptible", "retry", "services", "tags", "timeout"}
SCRIPT_KEYS = ("before_script", "script", "after_script")
PROD_WORDS = {"prod", "production"}
NEGATIONS = {"pre", "non", "not", "no"}
TEST_WORDS = {"dev", "develop", "test", "staging", "uat", "sandbox", "preview", "qa", "preprod", "nonprod"}
BUILD_WORDS = {"build", "compile", "test", "tests", "lint", "typecheck", "check", "validate", "verify",
               "unit", "integration", "package"}
DEPLOY_WORDS = {"deploy", "deployment", "rollback"}
QUERY_WORDS = {"list", "validate", "verify", "inspect", "check", "query", "status"}
QUERY_ACTIONS = {"prepare", "verify", "access"}
CHINESE = {"非正式": "nonprod", "正式": "prod", "生產": "prod", "生产": "prod", "部署": "deploy", "發布": "deploy",
           "发布": "deploy", "回滾": "rollback", "回滚": "rollback", "建置": "build", "构建": "build",
           "測試": "test", "测试": "test"}
SITES = {"hk": "hk", "hongkong": "hk", "china": "cn", "cn": "cn", "mainland": "cn", "tw": "tw", "sg": "sg",
         "jp": "jp", "us": "us", "eu": "eu"}
COMMAND = (r"(?m)(?:^|[;&|({`]|-c\s+[\"'])[ \t]*(?:(?:sudo|exec|if|!|while|until|then|do|else|time|env|eval|nohup|command"
           r"|timeout\s+\S+|sshpass(?:\s+-\S+(?:\s+[^-\s]\S*)?)*|\w+=\S*)\s+)*")
REMOTE = re.compile(COMMAND + r"(?:(?:ssh|scp|sftp)\s|rsync\b[^\n]*:"
                    r"|kubectl\b(?![^\n;&|]*--dry-run)[^\n;&|]*\s(?:apply|set|rollout|delete|patch|replace|scale|create)\b"
                    r"|helm\b(?![^\n;&|]*(?:--dry-run|\s(?:plugin|repo)\s))[^\n;&|]*\s(?:upgrade|install|rollback|uninstall)\b"
                    r"|aws\b[^\n;&|]*\s(?:ecs|cloudfront|lambda)\s|ansible-playbook\s|terraform\b[^\n;&|]*\s(?:apply|destroy)\b"
                    r"|docker\s+(?:--context|-c|-H|--host|stack\s+deploy)\b|(?:make|npm|pnpm|yarn)\b[^\n;&|]*\bdeploy)")
STORAGE = re.compile(COMMAND + r"aws\b[^\n;&|]*\ss3\s")
DEPLOY_SCRIPT = re.compile(COMMAND + r"(?:(?:bash|sh|python3?)\s+)?((?:\S*/)?deploy/\S+|\S*deploy\S*\.(?:sh|py))\b")
SECRET_WORD = re.compile(r"KEY|TOKEN|SECRET|PASS|KUBECONFIG|CREDENTIAL")
SECRET_VARIABLE = re.compile(r"PASSWORD|PASSWD|TOKEN|SECRET|PRIVATE_KEY|ACCESS_KEY")
VARIABLE = re.compile(r"(?:\$\{?#?|\bprintenv\s+)([A-Za-z_]\w*)")
HARDCODED = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bglpat-[\w-]{15,}|\bAKIA[0-9A-Z]{16}\b")
SOURCES = {"pushes": "push", "web": "web", "schedules": "schedule", "api": "api", "triggers": "trigger",
           "pipelines": "pipeline", "external": "external", "chat": "chat"}
FEATURE = "feature/ci-check-sample"
BRANCH_SAMPLES = ("hotfix/ci-check-sample", "fix/ci-check-sample", "bugfix/ci-check-sample", "release/2026-01-01")
TAG_SAMPLES = ("prod-2026-01-01.1", "v1.2.3", "1.2.3", "release-1.2.3")
MR_SOURCE = "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME"
UNKNOWN = object()
Outcome = namedtuple("Outcome", "when certain values extra", defaults=({},))
Hit = namedtuple("Hit", "outcome environment unresolved prod keys")


class CannotCheck(Exception):
    pass


class Reference(list):
    pass


def load_yaml(text, name):
    class Loader(yaml.SafeLoader):
        pass

    Loader.add_constructor("!reference", lambda l, n: Reference(l.construct_sequence(n, deep=True)))
    try:
        documents = [d for d in yaml.load_all(text, Loader) if d is not None]
    except yaml.YAMLError as err:
        raise CannotCheck(f"{name} 不是合法 YAML：{str(err).splitlines()[0]}")
    if len(documents) > 1 and "spec" in documents[0]:
        documents = documents[1:]
    document = documents[0] if documents else {}
    if not isinstance(document, dict):
        raise CannotCheck(f"{name} 頂層不是物件")
    return {str(k): v for k, v in document.items()}


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if done.returncode:
        raise CannotCheck(f"git {args[0]} 失敗：{done.stderr.strip()[:200]}")
    return done.stdout


class Tree:
    WILDCARDS = {"**/": "(?:.+/)?", "**": ".*", "*": "[^/]*"}

    def __init__(self, repo, ref=None):
        self.repo, self.ref = Path(repo), ref
        self.files = set(git(repo, "ls-tree", "-r", "-z", "--name-only", ref).split("\0")) if ref else None

    def match(self, pattern):
        pattern = pattern.lstrip("/")
        if "*" not in pattern:
            known = pattern in self.files if self.ref else (self.repo / pattern).is_file()
            return [pattern] if known else []
        if self.files is None:
            self.files = set()
            for folder, folders, names in os.walk(self.repo):
                folders[:] = [f for f in folders if f not in (".git", "node_modules")]
                self.files |= {(Path(folder) / n).relative_to(self.repo).as_posix() for n in names}
        regex = "".join(self.WILDCARDS.get(p) or re.escape(p) for p in re.split(r"(\*\*/|\*\*|\*)", pattern))
        return sorted(f for f in self.files if re.fullmatch(regex, f))

    def read(self, path):
        if self.ref:
            return git(self.repo, "show", f"{self.ref}:{path}")
        return (self.repo / path).read_text(encoding="utf-8")


def merged(base, extra):
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merged(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def fingerprint(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


class Report:
    def __init__(self):
        self.rows = []

    def add(self, level, rule, where, message, mark=""):
        row = (level, rule, where, message, mark)
        if row not in self.rows:
            self.rows.append(row)


def load_config(tree, path, report, seen=()):
    if path in seen:
        raise CannotCheck(f"include 互相引用：{path}")
    if not tree.match(path):
        raise CannotCheck(f"找不到 {path}")
    text = tree.read(path)
    for found in HARDCODED.findall(text):
        report.add("ERROR", "secret-in-file", path, "檔案內有疑似寫死的金鑰或 Token", fingerprint(found))
    document = load_yaml(text, path)
    base = {}
    for item in as_list(document.pop("include", None)):
        local = item if isinstance(item, str) and not re.match(r"https?://", item) else None
        if isinstance(item, dict):
            local = item.get("local")
        if not local or "$" in local:
            report.add("INCOMPLETE", "external-include", path, f"外部 include 看不到內容：{dump(item)}")
            continue
        if isinstance(item, dict) and item.get("rules"):
            report.add("INCOMPLETE", "conditional-include", path, f"{local} 只在符合條件時載入；這裡當成一律載入，要逐種情況核對")
        found = tree.match(local)
        if not found:
            report.add("ERROR", "missing-include", path, f"include 的檔案不存在：{local}")
        for name in found:
            base = merged(base, load_config(tree, name, report, (*seen, path)))
    return merged(base, document)


def expand(config, name, trail=()):
    if name in trail:
        raise CannotCheck(f"extends 互相引用：{' → '.join((*trail, name))}")
    if not isinstance(config.get(name), dict):
        raise CannotCheck(f"extends 指向不存在的工作：{name}")
    job, base = config[name], {}
    for parent in as_list(job.get("extends")):
        base = merged(base, expand(config, parent, (*trail, name)))
    return merged(base, {k: v for k, v in job.items() if k != "extends"})


def dereference(config, value, depth=0):
    if depth > 10:
        raise CannotCheck("!reference 巢狀過深")
    if isinstance(value, Reference):
        target = expand(config, value[0]) if value[0] in config and value[0] not in RESERVED else config.get(value[0])
        for key in value[1:]:
            if not isinstance(target, dict) or key not in target:
                raise CannotCheck(f"!reference 指向不存在的內容：{list(value)}")
            target = target[key]
        return dereference(config, target, depth + 1)
    if isinstance(value, list):
        out = []
        for item in value:
            item_value = dereference(config, item, depth)
            out.extend(item_value if isinstance(item, list) and isinstance(item_value, list) else [item_value])
        return out
    if isinstance(value, dict):
        return {k: dereference(config, v, depth) for k, v in value.items()}
    return value


def script_text(value):
    if isinstance(value, list):
        return "\n".join(script_text(v) for v in value)
    return "" if value is None else str(value)


class Expression:
    TOKEN = re.compile(r"\s*(?:(&&|\|\||==|!=|=~|!~|\(|\))|\$\{?(\w+)\}?|\"([^\"]*)\"|'([^']*)'"
                       r"|/((?:\\.|[^/\\])+)/([a-zA-Z]*)|(null)\b)")

    def __init__(self, text, values):
        self.values, self.tokens, self.index = values, [], 0
        position = 0
        text = str(text).strip()
        while position < len(text):
            match = self.TOKEN.match(text, position)
            if not match:
                raise ValueError(text)
            operator, variable, double, single, regex, flags, null = match.groups()
            if operator:
                self.tokens.append(("op", operator))
            elif variable:
                self.tokens.append(("value", values.get(variable, UNKNOWN)))
            elif regex is not None:
                self.tokens.append(("regex", (regex, flags)))
            else:
                self.tokens.append(("value", None if null else double if double is not None else single))
            position = match.end()

    def result(self):
        value = self.either()
        if self.index != len(self.tokens):
            raise ValueError("多餘的內容")
        return value

    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else (None, None)

    def take(self):
        token = self.peek()
        self.index += 1
        return token

    def either(self):
        left = self.both()
        while self.peek() == ("op", "||"):
            self.take()
            right = self.both()
            left = True if True in (left, right) else None if None in (left, right) else False
        return left

    def both(self):
        left = self.compare()
        while self.peek() == ("op", "&&"):
            self.take()
            right = self.compare()
            left = False if False in (left, right) else None if None in (left, right) else True
        return left

    def compare(self):
        kind, left = self.take()
        if (kind, left) == ("op", "("):
            inner = self.either()
            if self.take() != ("op", ")"):
                raise ValueError("括號不成對")
            return inner
        if kind != "value":
            raise ValueError("條件開頭不是變數或字串")
        operator = self.peek()
        if operator[0] != "op" or operator[1] not in ("==", "!=", "=~", "!~"):
            return None if left is UNKNOWN else bool(left)
        self.take()
        right_kind, right = self.take()
        if operator[1] in ("==", "!="):
            if right_kind != "value":
                raise ValueError("== 右側不是值")
            if left is UNKNOWN or right is UNKNOWN:
                return None
            return (left == right) == (operator[1] == "==")
        if right_kind == "value" and isinstance(right, str):
            parsed = re.fullmatch(r"/(.*)/([a-zA-Z]*)", right)
            right_kind, right = ("regex", parsed.groups()) if parsed else ("value", UNKNOWN)
        if left is UNKNOWN or right_kind != "regex":
            return None
        return (left is not None and ruby_match(right, left)) == (operator[1] == "=~")


def ruby_match(regex, text):
    pattern, flags = regex
    try:
        return bool(re.search(pattern.replace(r"\A", "^").replace(r"\z", "$"), text, re.I if "i" in flags else 0))
    except re.error as err:
        raise ValueError(f"無法解析的正規表示式：{pattern}（{err}）")


class Scenario:
    def __init__(self, name, kind, ref, source="push", target=None, label=None):
        self.name, self.kind, self.ref, self.source, self.label = name, kind, ref, source, label or ref
        mr = kind == "mr"
        self.values = {
            "CI": "true", "GITLAB_CI": "true", "CI_PIPELINE_SOURCE": source, "CI_COMMIT_REF_NAME": ref,
            "CI_COMMIT_BRANCH": ref if kind == "branch" else None,
            "CI_COMMIT_TAG": ref if kind == "tag" else None,
            "CI_PROJECT_ID": "1", "CI_MERGE_REQUEST_PROJECT_ID": "1" if mr else None,
            "CI_MERGE_REQUEST_SOURCE_PROJECT_ID": "1" if mr else None,
            "CI_MERGE_REQUEST_ID": "1" if mr else None, "CI_MERGE_REQUEST_IID": "1" if mr else None,
            "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME": ref if mr else None,
            "CI_MERGE_REQUEST_TARGET_BRANCH_NAME": target,
            "CI_MERGE_REQUEST_EVENT_TYPE": "detached" if mr else None,
        }


def variable_values(variables):
    out = {}
    for key, value in (variables or {}).items():
        value = value.get("value", "") if isinstance(value, dict) else value
        if value is not None:
            text = str(value).lower() if isinstance(value, bool) else str(value)
            out[key] = UNKNOWN if "$" in text else text
    return out


def condition(text, values):
    try:
        return Expression(text, values).result()
    except ValueError:
        return None


def rule_outcomes(rules, values, default):
    found, certain = [], True
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        matched = condition(rule["if"], values) if "if" in rule else True
        if matched is False:
            continue
        certain = certain and matched is True
        found.append(Outcome(str(rule.get("when", default)), certain,
                             variable_values(rule.get("variables")), rule.get("variables") or {}))
        if matched and rule.get("changes") is None and rule.get("exists") is None:
            return found
    return [*found, Outcome("never", certain, {})]


def present(outcomes):
    return [o for o in outcomes if o.when != "never"]


def reach(outcomes, wanted):
    if not wanted:
        return "no"
    return "sure" if len(wanted) == len(outcomes) or any(o.certain for o in wanted) else "maybe"


def ref_matches(item, scenario):
    item = str(item)
    project = re.match(r"(/.*/[a-zA-Z]*)@", item)
    item = project[1] if project else item if item.startswith("/") else item.split("@")[0]
    if item in ("branches", "tags", "merge_requests"):
        return scenario.kind == {"branches": "branch", "tags": "tag", "merge_requests": "mr"}[item]
    if item in SOURCES:
        return scenario.source == SOURCES[item]
    if scenario.kind == "mr":
        return False
    regex = re.fullmatch(r"/(.*)/([a-zA-Z]*)", item)
    if regex:
        try:
            return ruby_match(regex.groups(), scenario.ref)
        except ValueError:
            return None
    return item == scenario.ref


def filter_matches(value, scenario, values, combine):
    if not isinstance(value, dict):
        value = {"refs": value}
    checks = []
    if value.get("refs") is not None:
        hits = [ref_matches(i, scenario) for i in as_list(value["refs"])]
        checks.append(True if True in hits else None if None in hits else False)
    elif combine is all:
        checks.append(scenario.kind != "mr")
    if value.get("variables") is not None:
        hits = [condition(i, values) for i in as_list(value["variables"])]
        checks.append(True if True in hits else None if None in hits else False)
    if value.get("kubernetes") is not None:
        checks.append(None)
    if combine is all:
        return False if False in checks else None if None in checks else True
    return True if True in checks else None if None in checks else False


def by_files(value):
    return isinstance(value, dict) and value.get("changes") is not None


class Pipeline:
    def __init__(self, tree, path, report):
        self.config = load_config(tree, path, report)
        self.external = any(row[1] == "external-include" for row in report.rows)
        self.unseen_level = "INCOMPLETE" if self.external else "ERROR"
        self.memo = {}
        self.variables = variable_values(self.config.get("variables"))
        self.workflow = dereference(self.config, self.config.get("workflow") or {})
        self.stages = [".pre", *(self.config.get("stages") or ["build", "test", "deploy"]), ".post"]
        self.defaults = {k: self.config[k] for k in DEFAULT_KEYS if k in self.config}
        self.defaults.update(self.config.get("default") or {})
        self.defaults = dereference(self.config, self.defaults)
        self.jobs = {}
        for name, value in self.config.items():
            if name in RESERVED or name.startswith(".") or not isinstance(value, dict):
                continue
            try:
                job = dereference(self.config, expand(self.config, name))
            except CannotCheck as err:
                if not self.external:
                    raise
                report.add("INCOMPLETE", "external-base", name, f"{err}；可能定義在外部 include，這個工作沒檢查")
                continue
            if not any(job.get(k) for k in ("script", "trigger", "run")):
                report.add(self.unseen_level, "no-script", name, "展開後沒有 script")
                continue
            job["_text"] = "\n".join([*(script_text(job.get(k)) for k in SCRIPT_KEYS), hook_text(job)])
            inherit = (job.get("inherit") or {}).get("default", True)
            for key, default in self.defaults.items():
                if key not in job and (inherit is True or isinstance(inherit, list) and key in inherit):
                    job[key] = default
            self.jobs[name] = job

    def starting_values(self, job, extra):
        variables = {**self.variables, **extra}
        inherited = (job.get("inherit") or {}).get("variables", True)
        if inherited is not True:
            variables = {k: v for k, v in variables.items() if isinstance(inherited, list) and k in inherited}
        return {**variables, **variable_values(job.get("variables"))}

    def starts(self, scenario):
        if self.workflow.get("rules") is None:
            return [Outcome("always", True, {})]
        return rule_outcomes(as_list(self.workflow["rules"]), {**self.variables, **scenario.values}, "always")

    def outcomes(self, name, scenario):
        key = (name, scenario.name)
        if key not in self.memo:
            self.memo[key] = list(self.simulate(self.jobs[name], scenario))
        return self.memo[key]

    def simulate(self, job, scenario):
        for start in self.starts(scenario):
            if start.when == "never":
                yield start
                continue
            values = {**self.starting_values(job, start.values), **scenario.values}
            for found in job_outcomes(job, scenario, values):
                yield Outcome(found.when, start.certain and found.certain,
                              {**values, **found.values, **scenario.values}, found.extra)


def hook_text(value):
    return script_text((value.get("hooks") or {}).get("pre_get_sources_script"))


def job_outcomes(job, scenario, values):
    when = str(job.get("when") or "on_success")
    if job.get("rules") is not None:
        return rule_outcomes(as_list(job["rules"]), values, when)
    only, excluded = job.get("only") or {}, job.get("except")
    allowed = filter_matches(only, scenario, values, all)
    denied = filter_matches(excluded, scenario, values, any) if excluded is not None else False
    if allowed is False or denied:
        return [Outcome("never", True, {})]
    if allowed is None or denied is None:
        return [Outcome(when, False, {}), Outcome("never", False, {})]
    absent = [Outcome("never", True, {})] if by_files(only) or by_files(excluded) else []
    return [Outcome(when, True, {}), *absent]


def words(text):
    text = str(text or "")
    for chinese, english in CHINESE.items():
        text = text.replace(chinese, f" {english} ")
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", text)]


def has_prod(text):
    found = words(text)
    return any(w in PROD_WORDS and (i == 0 or found[i - 1] not in NEGATIONS) for i, w in enumerate(found))


def site_of(text):
    return next((SITES[w] for w in words(text) if w in SITES), None)


def is_prod_key(name):
    return has_prod(name) and bool(SECRET_WORD.search(name.upper()))


def sensitive_names(text, aliases):
    names = set(VARIABLE.findall(text))
    found = {n for n in names if n in PROTECTED or is_prod_key(n)}
    return sorted(found.union(*(aliases.get(n, ()) for n in names)))


def rule_variables(rules):
    return [r["variables"] for r in as_list(rules) if isinstance(r, dict) and r.get("variables")]


def key_aliases(pipeline):
    aliases = {}
    sources = [pipeline.config.get("variables") or {}, *rule_variables(pipeline.workflow.get("rules"))]
    for _ in range(5):
        for variables in sources:
            for name, value in variables.items():
                keys = sensitive_names(dump(value), aliases)
                if keys:
                    aliases[name] = keys
    return aliases


def matrix_values(parallel):
    rows = []
    for row in as_list(parallel.get("matrix") if isinstance(parallel, dict) else None):
        if isinstance(row, dict):
            rows += [dict(zip(row, map(str, values))) for values in itertools.product(*map(as_list, row.values()))]
    return rows or [{}]


class Job:
    def __init__(self, pipeline, name, prod, test, aliases):
        self.name, self.raw, self.pipeline = name, pipeline.jobs[name], pipeline
        self.text = self.raw["_text"]
        environment = self.raw.get("environment")
        self.declared = environment if isinstance(environment, dict) else {"name": environment} if environment else {}
        self.action = self.declared.get("action", "start")
        self.recording = self.action not in QUERY_ACTIONS
        self.query = next(iter(words(name)), None) in QUERY_WORDS
        self.aliases, self.matrix = aliases, matrix_values(self.raw.get("parallel"))
        self.keys = self.keys_with(self.raw.get("variables"), rule_variables(self.raw.get("rules")))
        self.trigger = dump([[self.raw.get(k) for k in ("rules", "only", "except", "when")], pipeline.workflow])
        self.kind = self.classify()
        self.on_prod = self.runs_on(prod)
        only_prod = bool(test) and self.on_prod and not self.runs_on(test)
        self.signal = self.kind == "deploy" and (has_prod(name) or has_prod(self.raw.get("stage")) or only_prod)

    def keys_with(self, *variables):
        return sensitive_names(self.text + "\n" + dump([*variables, self.matrix]), self.aliases)

    def runs_on(self, branch):
        return self.reach(Scenario(f"推送 {branch}", "branch", branch)) != "no"

    def classify(self):
        if REMOTE.search(self.text):
            return "deploy"
        if any(not set(words(path.rsplit("/", 1)[-1])) & BUILD_WORDS for path in DEPLOY_SCRIPT.findall(self.text)):
            return "deploy"
        first = next((w for w in words(self.name) if w in BUILD_WORDS | DEPLOY_WORDS), None)
        if first in DEPLOY_WORDS:
            return "deploy"
        if first or set(words(self.raw.get("stage"))) & BUILD_WORDS:
            return "build"
        return "deploy" if STORAGE.search(self.text) else "other"

    def unsure(self):
        named_deploy = set(words(self.name) + words(self.raw.get("stage"))) & DEPLOY_WORDS
        return "trigger" not in self.raw and (self.kind == "other" or self.kind == "build" and bool(named_deploy))

    def hit(self, outcome, matrix):
        name, values = self.declared.get("name"), {**outcome.values, **matrix}

        def value(match):
            found = values.get(match[1])
            return match[0] if found is UNKNOWN or found is None else found

        name = re.sub(r"\$\{?(\w+)\}?", value, str(name)) if name is not None else None
        prod = has_prod(name) or self.declared.get("deployment_tier") == "production"
        keys = self.keys_with({**(self.raw.get("variables") or {}), **outcome.extra})
        return Hit(outcome, name, "$" in (name or ""), prod, keys)

    def static_hits(self):
        outcome = Outcome("never", True, self.pipeline.starting_values(self.raw, {}))
        return [self.hit(outcome, m) for m in self.matrix]

    def hits(self, scenario):
        return [self.hit(o, m) for o in present(self.pipeline.outcomes(self.name, scenario)) for m in self.matrix]

    def on_site(self, hit):
        return hit.prod or self.signal or self.kind == "deploy" and any(is_prod_key(k) for k in hit.keys)

    def reach_if(self, scenario, wanted):
        outcomes = self.pipeline.outcomes(self.name, scenario)
        return reach(outcomes, [o for o in present(outcomes) if any(wanted(self.hit(o, m)) for m in self.matrix)])

    def prod_reach(self, scenario):
        return self.reach_if(scenario, self.on_site)

    def key_reach(self, scenario):
        return self.reach_if(scenario, lambda hit: hit.keys)

    def reach(self, scenario):
        outcomes = self.pipeline.outcomes(self.name, scenario)
        return reach(outcomes, present(outcomes))


def trigger_texts(job, workflow):
    only = job.get("only")
    refs = as_list(only.get("refs") if isinstance(only, dict) else only)
    rules = [*as_list(job.get("rules")), *as_list(workflow.get("rules"))]
    conditions = [str(r["if"]) for r in rules if isinstance(r, dict) and "if" in r]
    if isinstance(only, dict):
        conditions += [str(v) for v in as_list(only.get("variables"))]
    return [str(r) for r in refs], conditions


def literal_refs(pipeline, variable):
    name = r"\$\{?" + variable + r"\}?"
    found = set()
    for job in pipeline.jobs.values():
        refs, conditions = trigger_texts(job, pipeline.workflow)
        if variable != MR_SOURCE:
            found |= {r for r in refs if re.fullmatch(r"[\w.-][\w./-]*", r)}
        for text in conditions:
            for after, before in re.findall(name + r"\s*==\s*[\"']([^\"']+)|[\"']([^\"']+)[\"']\s*==\s*" + name, text):
                found.add(after or before)
    return found - set(SOURCES) - {"branches", "tags", "merge_requests"}


def unseen_patterns(job, workflow, scenarios):
    refs, conditions = trigger_texts(job, workflow)
    found = [("CI_COMMIT_REF_NAME", *m.groups()) for m in (re.match(r"/(.*)/([a-zA-Z]*)(?:@.*)?$", r) for r in refs) if m]
    for text in conditions:
        found += re.findall(r"\$\{?(CI_COMMIT_BRANCH|CI_COMMIT_TAG|CI_COMMIT_REF_NAME|" + MR_SOURCE + r")\}?"
                            r"\s*=~\s*/((?:\\.|[^/\\])+)/([a-zA-Z]*)", text)

    def alternatives(regex):
        group = re.fullmatch(r"(\^?)\(([\w|/\\.-]+)\)(.*)", regex)
        return [f"{group[1]}{part}{group[3]}" for part in group[2].split("|")] if group else [regex]

    def matches(variable, regex, flags, scenario):
        try:
            return scenario.values[variable] is not None and ruby_match((regex, flags), scenario.values[variable])
        except ValueError:
            return False

    return sorted({f"/{part}/" for variable, regex, flags in found for part in alternatives(regex)
                   if not any(matches(variable, part, flags, s) for s in scenarios)})


def check(tree, path, prod, test, registered):
    report = Report()
    pipeline = Pipeline(tree, path, report)
    aliases = key_aliases(pipeline)
    closed = [Scenario("推送功能分支", "branch", FEATURE), Scenario("功能分支手動開 pipeline", "branch", FEATURE, "web"),
              Scenario("MR 進正式分支", "mr", FEATURE, "merge_request_event", prod)]
    if test:
        closed.append(Scenario("MR 進測試分支", "mr", FEATURE, "merge_request_event", test))
    triggered = ("schedule", "trigger", "api", "pipeline")
    test_push = [Scenario(f"推送測試分支 {test}", "branch", test),
                 *(Scenario(f"測試分支由 {s} 觸發", "branch", test, s, label=f"{test}（{s} 觸發）") for s in ("web", *triggered))] if test and test != prod else []
    prod_runs = [Scenario(f"推送正式分支 {prod}", "branch", prod), Scenario("正式分支的排程", "branch", prod, "schedule"),
                 Scenario("正式分支手動開 pipeline", "branch", prod, "web"),
                 *(Scenario(f"正式分支由 {s} 觸發", "branch", prod, s) for s in ("trigger", "api", "pipeline"))]
    tags = [Scenario(f"推送 Tag（例 {t}）", "tag", t) for t in TAG_SAMPLES]
    named = literal_refs(pipeline, "CI_COMMIT_(?:BRANCH|REF_NAME)")
    others = [Scenario(f"推送分支 {b}", "branch", b) for b in sorted((named | set(BRANCH_SAMPLES)) - {prod, test})]
    others += [Scenario(f"從 {b} 開 MR 進 {target}", "mr", b, "merge_request_event", target, f"{b} 開進 {target} 的 MR")
               for b in sorted((literal_refs(pipeline, MR_SOURCE) | set(BRANCH_SAMPLES)) - {FEATURE})
               for target in (prod, test) if target and target != b]
    others += [Scenario(f"功能分支由 {s} 觸發", "branch", FEATURE, s, label=f"功能分支（{s} 觸發）") for s in triggered]
    scenarios = [*closed, *test_push, *prod_runs, *tags, *others]
    jobs = {name: Job(pipeline, name, prod, test, aliases) for name in pipeline.jobs}

    shared = sensitive_names("\n".join([script_text(pipeline.defaults.get("before_script")), hook_text(pipeline.defaults),
                                        script_text(pipeline.defaults.get("after_script"))]), aliases)
    if shared:
        report.add("ERROR", "global-key", path, f"全域 before_script／after_script／hooks 載入部署金鑰：{'、'.join(shared)}")
    if aliases:
        report.add("ERROR", "global-key", path, f"全域變數引用部署金鑰，每個工作都拿得到：{'、'.join(sorted(aliases))}")
    check_literals(report, path, pipeline.config.get("variables"))

    prod_jobs, unsure = [], []
    for job in jobs.values():
        check_literals(report, job.name, job.raw.get("variables"))
        reached = [s for s in scenarios if job.reach(s) != "no"]
        exposed = not reached or any(s not in test_push for s in reached)
        hits = [h for s in reached for h in job.hits(s)] or job.static_hits()
        is_prod = any(job.on_site(h) for h in hits)
        check_job(report, job, hits, prod_runs, exposed)
        check_reach(report, job, is_prod, prod, closed, test_push, others, tags)
        if is_prod:
            prod_jobs.append((job, hits))
            check_prod_flow(report, job, prod_runs, tags)
        elif job.unsure() and exposed and (job.on_prod or not job.declared):
            unsure.append(job.name)
        if not reached:
            report.add("MANUAL", "condition-not-simulated", job.name, "模擬過的情況都不會跑到這個工作，自己核對觸發條件", job.trigger)
    if unsure:
        report.add("MANUAL", "unclassified-job", path, f"看不出是不是部署，讀腳本確認有沒有碰正式站：{'、'.join(unsure)}")
    check_needs(report, pipeline, scenarios)
    check_sites(report, jobs, prod_jobs, prod_runs[0], registered)

    used = sorted(set(shared) | {k for j in jobs.values() for k in j.keys})
    if used or prod_jobs:
        names = "、".join(used) or "設定檔裡沒看到金鑰名稱"
        report.add("MANUAL", "gitlab-variables", path, f"到 GitLab 核對 Protected、Environment Scope 與同名變數的生效層級：{names}；部署腳本檔裡用到的變數要另外看")
        report.add("MANUAL", "branch-protection", path, f"到 GitLab 核對分支保護：{'、'.join(b for b in (prod, test) if b)}")
    return report


def check_literals(report, where, variables):
    for name, value in (variables or {}).items():
        value = value.get("value") if isinstance(value, dict) else value
        if value is None or isinstance(value, bool) or str(value) == "" or "$" in str(value):
            continue
        if SECRET_VARIABLE.search(str(name).upper()):
            report.add("ERROR" if has_prod(name) else "MANUAL", "secret-in-file", where,
                       f"變數 {name} 的值直接寫在設定檔，確認不是真的密碼或 Token", fingerprint(value))


def check_job(report, job, hits, prod_runs, exposed):
    stage = job.raw.get("stage", "test")
    if "$[[" in str(stage):
        report.add("INCOMPLETE", "component-input", job.name, f"stage 由 include 的 inputs 決定，看不到值：{stage}")
    elif stage not in job.pipeline.stages:
        report.add(job.pipeline.unseen_level, "unknown-stage", job.name, f"stage {stage} 沒有宣告")
    if "trigger" in job.raw:
        report.add("INCOMPLETE", "child-pipeline", job.name, "會觸發另一條 pipeline，內容不在檢查範圍")
    for name in sorted({h.environment for h in hits if h.unresolved}):
        report.add("INCOMPLETE", "environment-variable", job.name, f"environment 含看不到值的變數：{name}")
    prod_names = sorted({str(h.environment) for h in hits if h.prod})
    if job.kind == "build":
        if prod_names and job.recording:
            report.add("ERROR", "build-in-prod-environment", job.name,
                       f"建置或測試工作不得宣告正式環境 {'、'.join(prod_names)}；要正式權限做驗證就加 action: prepare／verify／access")
        keys = [k for k in job.keys if is_prod_key(k)]
        if keys and (job.recording or not prod_names):
            report.add("ERROR", "build-uses-prod-key", job.name, f"建置或測試工作用到正式金鑰：{'、'.join(keys)}")
    if job.kind == "deploy":
        check_deploy_environment(report, job, hits, prod_runs, exposed)
        if prod_names and job.action == "start" and job.query:
            report.add("ERROR", "query-records-deployment", job.name, "只查詢或驗證的工作要用 action: prepare／verify／access，否則會留下錯誤的部署紀錄")
        if not job.recording and not job.query:
            report.add("MANUAL", "deploy-with-query-action", job.name, f"有遠端或部署動作，卻用 action: {job.action}；真的會改變主機就要用 start")
    check_log(report, job)


def check_deploy_environment(report, job, hits, prod_runs, exposed):
    on_prod = [h for s in prod_runs for h in job.hits(s)]
    if not job.declared.get("name"):
        if exposed:
            sure = any(job.on_site(h) for h in hits) or on_prod and not set(words(job.name)) & TEST_WORDS
            report.add("ERROR" if sure else "MANUAL", "deploy-without-environment", job.name,
                       "會在測試分支以外跑的部署沒有宣告 environment"
                       + ("；只查詢或驗證的要加 action: prepare／verify／access" if job.query else ""))
        return
    wrong = sorted({h.environment for h in hits if job.on_site(h) and not h.prod and not h.unresolved})
    doubtful = sorted({h.environment for h in on_prod if not h.prod and not h.unresolved})
    if wrong:
        report.add("ERROR", "wrong-environment", job.name, f"碰正式站的工作宣告成非正式環境 {'、'.join(wrong)}")
    elif doubtful:
        report.add("MANUAL", "wrong-environment", job.name, f"在正式分支上部署到 {'、'.join(doubtful)}，核對是否真的不是正式站")


def check_log(report, job):
    if job.keys and re.search(r"(?m)^\s*(?:set -\w*x|printenv\s*$|env\s*$)", job.text):
        report.add("MANUAL", "key-in-log", job.name, "開了 set -x 或列出環境變數；金鑰若是文字型變數會印進日誌")
    for key in job.keys:
        value = r"(?<!\\)\$(?:" + key + r"\b|\{" + key + r"(?:\}|:?-))"
        shown = r"(?:(?:echo|printf|cat)\b[^|>\n;&]*" + value + r"[^|>\n;&]*|printenv\s+" + key + r"[ \t]*)(?=$|;|&&|\|\|)"
        if re.search(COMMAND + shown, job.text):
            report.add("ERROR", "key-in-log", job.name, f"把 {key} 印到日誌")


def check_reach(report, job, is_prod, prod_branch, closed, test_push, others, tags):
    def prod(scenario):
        return job.prod_reach(scenario) if is_prod else "no"

    def key(scenario):
        return job.key_reach(scenario) if job.keys else "no"

    def names(kind):
        return "、".join(s.label for s in (*others, *test_push[2:]) if kind(s) != "no")

    if not is_prod and not job.keys:
        return
    keys, open_already = "、".join(job.keys), False
    for scenario in closed:
        for hit, rule, text in ((prod(scenario), "prod-reachable", "會出現正式部署"),
                                (key(scenario), "key-on-unprotected-ref", f"會用到受保護金鑰 {keys}")):
            if hit != "no":
                open_already = True
                report.add("ERROR" if hit == "sure" else "INCOMPLETE", rule, job.name, f"{scenario.name}時{text}"
                           + ("" if hit == "sure" else "（條件含看不到值的變數，可能會）"), job.trigger)
    on_test = next((s for s in test_push[:2] if prod(s) != "no"), None)
    if on_test:
        report.add("ERROR" if prod(on_test) == "sure" else "INCOMPLETE", "prod-reachable", job.name,
                   f"{on_test.name}時會出現正式部署", job.trigger)
    if open_already:
        return
    if names(prod):
        report.add("MANUAL", "prod-reachable", job.name, f"這些情況也會出現正式部署，核對是否該有：{names(prod)}", job.trigger)
    if names(key):
        report.add("MANUAL", "branch-protection", job.name, f"這些情況會用到 {keys}，核對分支是否受保護：{names(key)}", job.trigger)
    if not is_prod and any(key(t) != "no" for t in tags):
        report.add("MANUAL", "branch-protection", job.name, f"推 Tag 時會用到 {keys}，核對 Tag 是否受保護", job.trigger)
    real = Scenario("", "branch", prod_branch)
    patterns = unseen_patterns(job.raw, job.pipeline.workflow, [real, *closed, *test_push, *others, *tags])
    if patterns:
        report.add("MANUAL", "condition-not-simulated", job.name, f"這些分支或 Tag 樣式沒有模擬到，自己核對：{'、'.join(patterns)}", job.trigger)


def check_prod_flow(report, job, prod_runs, tags):
    if job.recording and not job.query:
        if not job.raw.get("resource_group"):
            report.add("WARN", "no-resource-group", job.name, "沒有 resource_group，同一環境的部署可能同時跑")
        if job.raw.get("interruptible") is True:
            report.add("ERROR", "interruptible-deploy", job.name, "正式部署不得設成可中斷")
    tagged = [t for t in tags if job.prod_reach(t) != "no"][:1]
    if tagged:
        report.add("MANUAL", "deploy-on-tag", job.name, "推 Tag 會出現正式部署，核對 Tag 保護與發版授權", job.trigger)
    automatic = [s.name for s in (*prod_runs, *tagged) if any(job.on_site(h) and h.outcome.when != "manual" for h in job.hits(s))]
    if automatic:
        report.add("MANUAL", "automatic-prod-deploy", job.name, f"不需要人工按下就會執行，核對是否為既定流程：{'、'.join(automatic)}", job.trigger)


def check_needs(report, pipeline, scenarios):
    for name, job in pipeline.jobs.items():
        for need in as_list(job.get("needs")):
            if isinstance(need, dict) and (need.get("pipeline") or need.get("project") or need.get("optional")):
                continue
            target = str(need.get("job") if isinstance(need, dict) else need)
            if target not in pipeline.jobs:
                report.add(pipeline.unseen_level, "missing-needs", name, f"needs 指向不存在的工作 {target}")
                continue
            for scenario in scenarios:
                mine, theirs = pipeline.outcomes(name, scenario), pipeline.outcomes(target, scenario)
                certainty = reach(mine, present(mine))
                if certainty == "maybe" and not present(theirs):
                    report.add("MANUAL", "missing-needs", name, f"{scenario.name}時 needs 的 {target} 不存在，這個工作若出現，pipeline 會建立失敗")
                if certainty != "sure":
                    continue
                if not present(theirs):
                    report.add("ERROR", "missing-needs", name, f"{scenario.name}時 needs 的 {target} 不存在，pipeline 會建立失敗")
                elif len(present(mine)) == len(mine) and len(present(theirs)) < len(theirs):
                    report.add("MANUAL", "missing-needs", name, f"needs 的 {target} 有時不會出現，那時 pipeline 會建立失敗")


def check_sites(report, jobs, prod_jobs, prod_push, registered):
    for name, target in registered.items():
        if name not in jobs:
            report.add("ERROR", "wrong-environment", name, "登記的部署工作不存在")
            continue
        hits = jobs[name].hits(prod_push) or jobs[name].static_hits()
        for environment in sorted({str(h.environment or "未宣告") for h in hits} - {target}):
            report.add("ERROR", "wrong-environment", name, f"環境是 {environment}，登記的部署目標是 {target}")
    unregistered = {}
    for job, hits in prod_jobs:
        if job.name in registered or job.action != "start":
            continue
        for environment in sorted({h.environment for h in hits if h.environment and job.on_site(h)}):
            site, environment_site = site_of(job.name), site_of(environment)
            if site and environment_site and site != environment_site:
                report.add("ERROR", "wrong-environment", job.name, f"工作名稱指向 {site}，環境卻是 {environment}")
            if "rollback" not in words(job.name):
                unregistered.setdefault(environment, []).append(job)
    mixed = sorted({h.environment for job, hits in prod_jobs if job.name not in registered for h in hits if h.prod and h.environment})
    roots = {e.split("/")[0] for e in mixed}
    if len(roots & PROD_WORDS) > 1 or any(e in roots and any(o.startswith(e + "/") for o in mixed) for e in mixed):
        report.add("MANUAL", "mixed-environment-names", "、".join(mixed), "正式環境名稱混用；prod、production、prod/* 是不同範圍，核對變數範圍對得上")
    for environment, group in unregistered.items():
        if len(group) < 2:
            continue
        names = "、".join(j.name for j in group)
        if len({site_of(j.name) for j in group} - {None}) > 1:
            report.add("ERROR", "shared-site-environment", names, f"不同站點共用環境 {environment}")
        else:
            report.add("MANUAL", "shared-environment", names, f"多個部署共用環境 {environment}，核對是否為同一個部署目標")


def origin_path(repo):
    url = subprocess.run(["git", "-C", str(repo), "config", "--get", "remote.origin.url"], capture_output=True, text=True).stdout.strip()
    match = re.fullmatch(r"(?:\w+://)?(?:[^@/]+@)?([^:/]+)(?::\d+(?=/))?[:/](.+?)(?:\.git)?/?", url)
    return f"{match[1]}/{match[2]}".lower() if match else None


def branches(repo, policy_path, prod, test):
    entry = None
    if policy_path.is_file():
        entry = json.loads(policy_path.read_text(encoding="utf-8")).get("repos", {}).get(origin_path(repo))
    if entry and prod in (None, entry["prod"]):
        return entry["prod"], test or entry["test"]
    if not prod:
        raise CannotCheck("不知道這個專案的正式分支，請用 --prod 與 --test 指定，不要用猜的")
    return prod, test


def show(rows, mark=""):
    for level, rule, where, message, _ in rows:
        print(f"{level}{mark} {rule} [{where}] {message}")


def command_check(args):
    if yaml is None:
        raise CannotCheck("這個 Python 沒有 PyYAML")
    repo = Path(args.repo).resolve()
    prod, test = branches(repo, Path(args.policy).expanduser(), args.prod, args.test)
    test = None if args.no_test else test
    registered = json.loads(Path(args.targets).read_text(encoding="utf-8")) if args.targets else {}
    report = check(Tree(repo), args.file, prod, test, registered)
    if not test and not args.no_test:
        report.add("INCOMPLETE", "no-test-branch", args.file, "沒有指定測試分支，部分檢查沒做；用 --test 指定，真的沒有就加 --no-test")
    rows, existing = report.rows, []
    if args.base:
        base_tree = Tree(repo, args.base)
        try:
            old = set(check(base_tree, args.file, prod, test, {}).rows) if base_tree.match(args.file) else set()
        except CannotCheck as err:
            raise CannotCheck(f"比對用的舊版 {args.base} 本身讀不懂：{err}；拿掉 --base 只看新版")
        existing = [r for r in rows if r in old and r[0] in ("ERROR", "WARN")]
        rows = [r for r in rows if r not in existing]
    print(f"正式分支 {prod}，測試分支 {test or '沒有'}")
    show(rows)
    show(existing, "(既有)")
    count = {level: sum(r[0] == level for r in rows) for level in ("ERROR", "INCOMPLETE", "WARN", "MANUAL")}
    result = "FAIL" if count["ERROR"] else "INCOMPLETE" if count["INCOMPLETE"] else "PASS"
    print(f"RESULT {result} 錯誤 {count['ERROR']}、看不到 {count['INCOMPLETE']}、提醒 {count['WARN']}、待人工核對 {count['MANUAL']}"
          + (f"、既有問題 {len(existing)}" if args.base else ""))
    print("只檢查設定檔；沒有實際部署，也沒有讀 GitLab 上的設定。")
    return {"FAIL": 1, "INCOMPLETE": 3, "PASS": 0}[result]


def read_statuses(text):
    try:
        data = json.loads(text)
    except ValueError:
        lines = re.finditer(r"(?m)^\s*\((\w+)\) • [^\t\n]*\t+[^\t\n]+\t+([^\t\n]+?)\s*$", text)
        found = [(0, m[2], m[1]) for m in lines]
        if not found:
            raise CannotCheck("讀不懂輸入，要的是 glab ci status 的輸出或工作清單 JSON")
        return found
    data = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(data, list):
        raise CannotCheck("輸入不是工作清單")
    return [(j.get("id", 0), j["name"], j["status"]) for j in data]


def command_result(args):
    found = [(number, status) for number, name, status in read_statuses(sys.stdin.read()) if name == args.job]
    if not found:
        print(f"RESULT NOT_CREATED {args.job}：pipeline 裡沒有這個工作，核對觸發條件")
        return 3
    latest = max(number for number, _ in found)
    statuses = sorted({status for number, status in found if number == latest})
    if len(statuses) > 1:
        raise CannotCheck(f"{args.job} 有多筆不同狀態，分不出哪筆最新：{'、'.join(statuses)}")
    status = statuses[0]
    meaning = {"success": "實際執行成功；仍要核對服務健康狀態", "failed": "執行失敗，查日誌找原因",
               "manual": "等人按下，還沒部署", "skipped": "被跳過，沒有部署"}.get(status, "還沒完成或沒有成功")
    print(f"RESULT {status.upper()} {args.job}：{meaning}")
    return 0 if status == "success" else 1 if status == "failed" else 3


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    checking = commands.add_parser("check", help="檢查 CI 設定檔")
    checking.add_argument("--repo", default=".")
    checking.add_argument("--file", default=".gitlab-ci.yml")
    checking.add_argument("--prod", help="正式分支；省略時查分支登記檔")
    checking.add_argument("--test", help="測試分支；省略時查分支登記檔")
    checking.add_argument("--no-test", action="store_true", help="這個專案沒有測試分支")
    checking.add_argument("--base", help="和這個 commit 比，分出這次新增的問題")
    checking.add_argument("--targets", help='登記部署目標的 JSON：{"工作名稱": "環境名稱"}')
    checking.add_argument("--policy", default=os.environ.get("CI_BRANCH_POLICY", "~/.claude/hooks/branch_policy.json"))
    checking.set_defaults(run=command_check)
    result = commands.add_parser("result", help="從 stdin 讀工作狀態，判斷指定工作是否真的成功")
    result.add_argument("--job", required=True)
    result.set_defaults(run=command_result)
    args = parser.parse_args(argv)
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    try:
        return args.run(args)
    except (CannotCheck, AttributeError, OSError, KeyError, TypeError, ValueError) as err:
        print(f"RESULT CANNOT_CHECK {err}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
