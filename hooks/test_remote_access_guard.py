#!/usr/bin/env python3
"""remote_access_guard 探針：餵已知 payload 驗證判定。VM 清單（remote-hosts.json）用暫存檔、以 REMOTE_HOSTS_FILE 指過去；HOME 指到暫存目錄，hook 依 HOME 掃
~/.ssh/config，PATH 上的假 ssh 只接受 -G 並強制加 -F $HOME/.ssh/config（ssh 本身看 passwd 家目錄、不看 HOME）。"""
import contextlib
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from approval_fixture import (CLT_PYTHON, append_approval, approve_captured, approve_offered, hook_decision,
                              offered_question, run_in_process)

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "remote_access_guard.py")
BASH_GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bash_guard.py")
HOST_ENV = ("PGHOST", "PGHOSTADDR", "PGSERVICE", "MYSQL_HOST")
PRODDATA_HINT = "/lottery-proddata"
RETIRED_TOOL = "cm" + "ux"
MISSING_VM_LIST = "VM 清單未部署（install-guards hosts）"
UNKNOWN = "無法確認目標主機"
UNDECIDED = "無法判定"

VM_LIST = {
    "vms": [
        {"name": "vm-a", "host": "203.0.113.10"},
        {"name": "vm-b", "host": "198.51.100.7"},
        {"name": "vm-jump", "host": "198.51.100.20"},
        {"name": "vm-case", "host": "VM.Example.COM"},
        {"name": "local-vm", "host": "127.0.0.1"},
    ],
}
SSH_CONFIG = """Host myalias
  HostName 203.0.113.10
Host safe
  HostName 192.0.2.50
Host viajump
  HostName 192.0.2.51
  ProxyJump jumper
Host jumper
  HostName 198.51.100.20
Host viaproxy
  HostName 192.0.2.52
  ProxyCommand ssh -W %h:%p myalias
Host localsim
  HostName 127.0.0.1
"""
OTHER_CONFIG = "Host other\n  HostName 198.51.100.7\n"

LOCAL_DB_CASES = [
    ("psql -h localhost", "allow"),
    ("psql -h 127.0.0.1 -p 55499", "allow"),
    ("psql -h 127.1.2.3", "allow"),
    ("psql -h ::1", "allow"),
    ("psql -h127.0.0.1", "allow"),
    ("psql --host=localhost", "allow"),
    ("psql -Uhenry app", "allow"),
    ("psql -h /tmp", "allow"),
    ("psql -h /var/run/postgresql -U app", "allow"),
    ("psql -U postgres app", "allow"),
    ("psql postgresql://u@localhost/app", "allow"),
    ("psql 'postgres://u@[::1]:5432/app'", "allow"),
    ("psql 'postgresql:///app?host=/tmp'", "allow"),
    ("psql 'host=localhost dbname=app'", "allow"),
    ("psql -h localhost -c \"select * from t where host='db.example.com'\"", "allow"),
    ("PGHOST=localhost psql", "allow"),
    ("mysql -u root", "allow"),
    ("mysql -uroot -h127.0.0.1 -P3310", "allow"),
    ("mysql -psecret -h localhost", "allow"),
    ("mysql -h localhost -P 3310 -u lottery lottery_prod", "allow"),
    ("mysql -h ::ffff:127.0.0.1", "allow"),
    ("/opt/homebrew/bin/mysql -h 127.0.0.1", "allow"),
    ("mariadb -h localhost", "allow"),
    ("mysqlsh --uri root@localhost:3306", "allow"),
    ("export PGHOST=localhost && psql", "allow"),
    ("mysql -h0.0.0.0", "allow"),
    ("psql -h host.docker.internal", "allow"),
    ("PGHOST=localhost bash -c psql", "allow"),
    ("psql --comm 'select 1' -h localhost app", "allow"),
    ("createdb -h localhost app", "allow"),
    ("pg_isready", "allow"),
    ("x=$((1<<2)); psql -h localhost", "allow"),
]
REMOTE_DB_CASES = [
    ("psql -h db.example.com", "非本機主機"),
    ("psql -hdb.example.com", "非本機主機"),
    ("psql -Xh db.example.com", "非本機主機"),
    ("psql --host db.example.com", "非本機主機"),
    ("psql --host=db.example.com", "非本機主機"),
    ("psql --ho=db.example.com", "非本機主機"),
    ("psql postgres://u:p@db.example.com:5432/app", "非本機主機"),
    ("psql 'postgresql://localhost,db.example.com/app'", "非本機主機"),
    ("psql 'postgresql:///app?host=db.example.com'", "非本機主機"),
    ("psql 'host=db.example.com dbname=app'", "非本機主機"),
    ("psql -d 'host=db.example.com'", "非本機主機"),
    ("pg_dump --dbname='host=db.example.com port=5432' -f out.sql", "非本機主機"),
    ("PGHOST=db.example.com psql", "非本機主機"),
    ("PGHOSTADDR=10.0.0.3 psql", "非本機主機"),
    ("MYSQL_HOST=10.0.0.5 mysql", "非本機主機"),
    ("env PGHOST=db.example.com psql", "非本機主機"),
    ("export PGHOST=db.example.com; psql", "非本機主機"),
    ("/opt/homebrew/opt/libpq/bin/psql -h db.example.com", "非本機主機"),
    ("/opt/homebrew/Cellar/postgresql@16/16.4/bin/pg_dump -h db.example.com app", "非本機主機"),
    ("pg_dumpall -h db.example.com", "非本機主機"),
    ("pg_restore -h db.example.com -d app a.dump", "非本機主機"),
    ("pgcli postgres://u@db.example.com/app", "非本機主機"),
    ("usql pg://u@db.example.com/app", "非本機主機"),
    ("mysql -h 10.1.2.3", "非本機主機"),
    ("mysql --host=slave.rds.amazonaws.com -u app", "非本機主機"),
    ("mysqldump -h 10.2.3.4 app", "非本機主機"),
    ("mariadb-dump -h 10.2.3.4 app", "非本機主機"),
    ("mycli mysql://u@db.example.com/app", "非本機主機"),
    ("mysqlsh root@db.example.com:3306", "非本機主機"),
    ("PSQL -h db.example.com", "非本機主機"),
    ("PGHOST=db.example.com bash -c psql", "非本機主機"),
    ("export PGHOST=db.example.com; bash -c psql", "非本機主機"),
    ("PGHOST=db.example.com eval psql", "非本機主機"),
    ("psql --comm 'select 1' postgres://u@db.example.com/app", "非本機主機"),
    ("pg_dump --snapshot x postgres://db.example.com/app", "非本機主機"),
    ("psql --d=postgres://prod/db", "非本機主機"),
    ("psql --db=postgres://prod/db", "非本機主機"),
    ("psql --dbn=postgres://prod/db", "非本機主機"),
    ("psql app postgres postgres://u@db.example.com/x", "非本機主機"),
    ("dropdb -h db.example.com app", "非本機主機"),
    ("createdb --host=db.example.com app", "非本機主機"),
    ("mysqladmin -h 10.0.0.1 status", "非本機主機"),
    ("vacuumdb -d 'host=db.example.com dbname=app'", "非本機主機"),
    ("reindexdb --maintenance-db=postgres://db.example.com/x app", "非本機主機"),
    ("clusterdb -h db.example.com", "非本機主機"),
    ("pg_basebackup -h db.example.com -D out", "非本機主機"),
    ("pg_isready -h db.example.com", "非本機主機"),
    ("echo $((1<<2))\npsql -h db.example.com", "非本機主機"),
    ("((x = 1<<2))\nssh myalias", "vm-a"),
    ("echo $[1<<2]\nssh myalias", "vm-a"),
    ("echo $(( $(psql -h db.example.com -tc 'select 1') + 1 ))", "非本機主機"),
]
UNKNOWN_DB_CASES = [
    "psql -h $H",
    'psql -h "${DB_HOST}"',
    'psql -h "$(cat host.txt)"',
    'psql "$DATABASE_URL"',
    "pg_dump $DATABASE_URL",
    "psql 'postgres://u@$H/app'",
    "mysql --login-path=prod",
    "mysql --defaults-file=/x/my.cnf",
    "mysql --defaults-extra-file /x/my.cnf",
    "PGSERVICE=prod psql",
    "psql 'service=prod'",
    "export PGHOST && psql",
    "echo db | xargs psql",
    "xargs -I{} psql -h {} -c 'select 1'",
    "echo prod | xargs psql -c 1 -h",
]
CONTAINER_CASES = [
    ("docker exec pg psql -U postgres", "allow"),
    ("docker exec -it pg psql -h 127.0.0.1", "allow"),
    ("docker compose exec db psql -U app", "allow"),
    ("docker compose -f dev.yml exec -T db mysql -uroot -h localhost", "allow"),
    ("docker exec pg psql -h db.example.com", "deny"),
    ("docker compose exec db psql -h db", "deny"),
    ("docker-compose exec db mysql -h 10.0.0.9", "deny"),
    ("docker run --rm postgres:16 psql -h db.example.com", "deny"),
    ("docker exec -e PGHOST=db.example.com pg psql", "deny"),
    ("docker exec pg sh -c 'psql -h db.example.com'", "deny"),
    ("docker exec box ssh myalias", "deny"),
]
WRAPPER_CASES = [
    ("sudo -u postgres psql", "allow"),
    ("sudo psql -h db.example.com", "deny"),
    ("sudo -E -u root env PGHOST=db.example.com psql", "deny"),
    ("nohup psql -h db.example.com &", "deny"),
    ("time psql -h db.example.com", "deny"),
    ("exec psql -h db.example.com", "deny"),
    ("timeout 5 psql -h db.example.com", "deny"),
    ("timeout -s KILL 5 ssh myalias", "deny"),
    ("command psql -h db.example.com", "deny"),
    ("command -v psql", "allow"),
    ("nice -n 5 ssh myalias", "deny"),
    ("xargs psql -h db.example.com", "deny"),
    ("xargs -n1 ssh", "deny"),
    ("ls | xargs grep psql", "allow"),
    ("echo 203.0.113.10 | xargs -I{} ssh {} uptime", "deny"),
    ("if ! psql -h db.example.com; then echo x; fi", "deny"),
    ("{ ssh myalias; }", "deny"),
    ("kubectl exec pod -- psql -h db.example.com", "deny"),
    ("sshpass -p pw ssh 203.0.113.10", "deny"),
    ("xargs -I % ssh % uptime", "deny"),
    ("xargs -i ssh {} uptime", "deny"),
    ("parallel ssh ::: 203.0.113.10", "deny"),
    ("parallel 'ssh {} uptime' ::: 192.0.2.50 203.0.113.10", "deny"),
    ("parallel -j 4 ssh {} uptime ::: 192.0.2.50", "allow"),
    ("parallel -j4 psql -h {} ::: localhost", "allow"),
    ("ls | parallel psql -h", "deny"),
    ("watch 'ssh 203.0.113.10 uptime'", "deny"),
    ("watch -n 5 psql -h db.example.com -c 'select 1'", "deny"),
    ("watch -x ssh myalias uptime", "deny"),
    ("watch -n1 'psql -h localhost -c \"select 1\"'", "allow"),
]
NESTED_CASES = [
    ("sh -c 'psql -h db.example.com'", "deny"),
    ("bash -c 'psql -h db.example.com'", "deny"),
    ("bash -lc 'psql -h db.example.com'", "deny"),
    ("bash -o pipefail -c 'ls | psql -h db.example.com'", "deny"),
    ("zsh -c 'ssh myalias'", "deny"),
    ("eval \"psql -h db.example.com\"", "deny"),
    ("bash -c \"sh -c 'psql -h db.example.com'\"", "deny"),
    ("bash -c 'psql -h localhost'", "allow"),
    ("bash script.sh", "allow"),
    ("echo $(psql -h db.example.com)", "deny"),
    ("echo `psql -h db.example.com`", "deny"),
    ('echo "up: $(ssh myalias uptime)"', "deny"),
    ("x=$(psql -h localhost -tc 'select 1')", "allow"),
    ("echo '$(psql -h db.example.com)'", "allow"),
    ("echo '`ssh myalias`'", "allow"),
    ("echo $'$(psql -h db.example.com)'", "allow"),
    ("git commit -m 'psql -h db.example.com'", "allow"),
    ('git commit -m "use psql -h db.example.com; ssh 203.0.113.10"', "allow"),
    ("ls; psql -h db.example.com", "deny"),
    ("ls && ssh myalias", "deny"),
    ("false || ssh myalias", "deny"),
    ("ls | psql -h db.example.com", "deny"),
    ("(cd /tmp && psql -h db.example.com)", "deny"),
    ("ls\nssh myalias", "deny"),
    ("ls & psql -h db.example.com", "deny"),
    ("psql -h localhost 2>&1 | tee out.log", "allow"),
    ("ls # ssh myalias", "allow"),
]
HEREDOC_CASES = [
    ("git commit -m \"$(cat <<'EOF'\nfix guard\n\nssh 1.2.3.4\nssh 203.0.113.10\npsql -h db.example.com\nEOF\n)\"", "allow"),
    ("cat > deploy.sh <<'EOF'\nssh 203.0.113.10\npsql -h db.example.com\nEOF", "allow"),
    ("cat <<-EOF\n\tssh myalias\n\tEOF\nls", "allow"),
    ("cat <<EOF\n$(psql -h db.example.com)\nEOF", "deny"),
    ("cat <<'EOF'\n$(psql -h db.example.com)\nEOF", "allow"),
    ("bash <<'EOF'\npsql -h db.example.com\nEOF", "deny"),
    ("psql -h localhost <<'SQL'\nselect 1;\nSQL", "allow"),
    ("cat <<'EOF'\nhello\nEOF\npsql -h db.example.com", "deny"),
    ("cat <<'EOF'\nit's fine\nEOF\necho ok", "allow"),
]
SSH_CASES = [
    ("ssh 203.0.113.10", "deny"),
    ("ssh ops@203.0.113.10 uptime", "deny"),
    ("/usr/bin/ssh 203.0.113.10", "deny"),
    ("ssh -p 9716 ops@198.51.100.7", "deny"),
    ("ssh -l ops 198.51.100.7", "deny"),
    ("ssh -i ~/.ssh/k -o StrictHostKeyChecking=no 198.51.100.7", "deny"),
    ("ssh vm.example.com", "deny"),
    ("ssh ssh://u@203.0.113.10:22", "deny"),
    ("ssh myalias", "deny"),
    ("ssh -N -L 5433:localhost:5432 myalias", "deny"),
    ("ssh -F {other} other", "deny"),
    ("ssh -o HostName=203.0.113.10 safe", "deny"),
    ("ssh -oHostName=203.0.113.10 safe", "deny"),
    ("ssh -J 203.0.113.10 safe", "deny"),
    ("ssh -J jumper safe", "deny"),
    ("ssh -o ProxyJump=jumper safe", "deny"),
    ("ssh viajump", "deny"),
    ("ssh viaproxy", "deny"),
    ("ssh -o Bogus=1 203.0.113.10", "deny"),
    ("ssh safe", "allow"),
    ("ssh git@github.com", "allow"),
    ("ssh localsim", "allow"),
    ("ssh 127.0.0.1", "allow"),
    ("ssh -G myalias", "allow"),
    ("ssh -V", "allow"),
    ("ssh $HOST", "deny"),
    ('ssh "$(cat vm.txt)" uptime', "deny"),
    ("autossh -M 0 -N myalias", "deny"),
    ("autossh -M 20000 -f safe", "allow"),
    ("mosh ops@203.0.113.10", "deny"),
    ("mosh --ssh='ssh -F {other}' other", "deny"),
    ("mosh safe", "allow"),
    ("sshfs myalias:/srv /mnt/x", "deny"),
    ("sshfs -p 9716 ops@198.51.100.7:/srv /mnt/x -o reconnect", "deny"),
    ("sshfs safe:/srv /mnt/x", "allow"),
]
COPY_CASES = [
    ("scp a.txt myalias:/tmp/", "deny"),
    ("scp -P 9716 a.txt ops@198.51.100.7:/x", "deny"),
    ("scp ops@203.0.113.10:/var/log/app.log .", "deny"),
    ("scp scp://ops@203.0.113.10:22/x .", "deny"),
    ("scp -F {other} a.txt other:/x", "deny"),
    ("scp a.txt safe:/tmp", "allow"),
    ("scp ./local:file b", "allow"),
    ("sftp ops@203.0.113.10", "deny"),
    ("sftp -P 9716 198.51.100.7:/x", "deny"),
    ("sftp safe", "allow"),
    ("rsync -av dir/ myalias:/srv/", "deny"),
    ("rsync -av ops@203.0.113.10:/srv/ dir/", "deny"),
    ("rsync -av dir/ 203.0.113.10::module", "deny"),
    ("rsync rsync://203.0.113.10/module/ dir/", "deny"),
    ("rsync -e 'ssh -F {other}' a other:/x", "deny"),
    ("rsync --rsh='ssh -J jumper' a safe:/x", "deny"),
    ("rsync -av --exclude 'node_modules' a/ b/", "allow"),
    ("rsync -av a/ safe:/x", "allow"),
]
PLAIN_CASES = [
    ("git push origin main", "allow"),
    ("git clone ssh://git@github.com/acme/app.git", "allow"),
    ("GIT_SSH_COMMAND='ssh -i k' git fetch", "allow"),
    ("git status", "allow"),
    ("ls -la", "allow"),
    ('echo "select 1"', "allow"),
    ("cat ~/.ssh/config", "allow"),
    ("man ssh", "allow"),
    ("which psql", "allow"),
    ("brew install mysql", "allow"),
    ("grep -rn psql hooks/", "allow"),
    ("echo 'unterminated", "allow"),
]
SYSTEM_AS_NONE_SSH = """#!/bin/sh
[ "$1" = "-G" ] || exit 97
baseline=
for arg do
  shift
  if [ "$arg" = /etc/ssh/ssh_config ]; then baseline=1; arg=none; fi
  set -- "$@" "$arg"
done
if [ -n "$baseline" ]; then {baseline}; fi
exec {ssh} -F "$HOME/.ssh/config" "$@"
"""
BAD_PAYLOADS = ["not json", "{}", '{"tool_input": {}}', '{"tool_input": {"command": 5}}', "[]"]


def payload(cmd, cwd=None):
    data = {"tool_name": "Bash", "tool_input": {"command": cmd}}
    if cwd:
        data["cwd"] = cwd
    return json.dumps(data)


def run(env, stdin):
    started = time.monotonic()
    proc = subprocess.run([sys.executable, GUARD], input=stdin, capture_output=True, text=True, env=env, timeout=15)
    return proc, time.monotonic() - started


def decide(env, cmd):
    proc, elapsed = run(env, payload(cmd))
    out = proc.stdout.strip()
    if not out:
        return "allow", "", elapsed, proc
    data = json.loads(out)["hookSpecificOutput"]
    return data["permissionDecision"], data["permissionDecisionReason"], elapsed, proc


class Harness:
    def __init__(self, root):
        self.fails = 0
        self.root = root
        real_ssh = shutil.which("ssh")
        self.home = os.path.join(root, "home")
        os.makedirs(os.path.join(self.home, ".ssh"))
        self.write(os.path.join("home", ".ssh", "config"), SSH_CONFIG)
        self.exec_home = os.path.join(root, "exec_home")
        os.makedirs(os.path.join(self.exec_home, ".ssh"))
        self.home_marker = os.path.join(root, "home_marker")
        self.write(os.path.join("exec_home", ".ssh", "config"),
                   f'Match exec "touch {self.home_marker}"\n  User x\n' + SSH_CONFIG)
        self.other = self.write("other.cfg", OTHER_CONFIG)
        self.vm_list = self.write("remote-hosts.json", json.dumps(VM_LIST))
        self.empty_list = self.write("empty.json", '{"vms": []}')
        self.broken = self.write("broken.json", '{"vms": [')
        self.wrong_shape = self.write("wrong.json", '{"vms": 5}')
        fake = os.path.join(root, "fakebin")
        slow = os.path.join(root, "slowbin")
        basefail = os.path.join(root, "basefailbin")
        for directory in (fake, slow, basefail):
            os.makedirs(directory)
        quoted = shlex.quote(real_ssh)
        self.executable(os.path.join(fake, "ssh"), SYSTEM_AS_NONE_SSH.format(ssh=quoted, baseline=f'exec {quoted} "$@"'))
        self.executable(os.path.join(basefail, "ssh"), SYSTEM_AS_NONE_SSH.format(ssh=quoted, baseline="exit 255"))
        self.executable(os.path.join(slow, "ssh"), "#!/bin/sh\nexec sleep 10\n")
        base = {k: v for k, v in os.environ.items() if k not in HOST_ENV}
        base["HOME"] = self.home
        self.real_ssh = real_ssh
        self.env = dict(base, REMOTE_HOSTS_FILE=self.vm_list, PATH=fake + os.pathsep + base["PATH"])
        self.slow_env = dict(self.env, PATH=slow + os.pathsep + base["PATH"])
        self.basefail_env = dict(self.env, PATH=basefail + os.pathsep + base["PATH"])
        self.missing_env = dict(self.env, REMOTE_HOSTS_FILE=os.path.join(root, "absent.json"))
        self.empty_env = dict(self.env, REMOTE_HOSTS_FILE=self.empty_list)
        self.broken_env = dict(self.env, REMOTE_HOSTS_FILE=self.broken)
        self.wrong_env = dict(self.env, REMOTE_HOSTS_FILE=self.wrong_shape)
        self.linked_list = os.path.join(root, "linked.json")
        os.symlink(self.vm_list, self.linked_list)
        self.symlink_env = dict(self.env, REMOTE_HOSTS_FILE=self.linked_list)
        self.directory_env = dict(self.env, REMOTE_HOSTS_FILE=os.path.join(root, "fakebin"))
        self.exec_env = dict(self.env, HOME=self.exec_home)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    @staticmethod
    def executable(path, text):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(path, 0o755)

    def check(self, passed, label):
        print(f"{'OK ' if passed else 'FAIL'} {label}")
        self.fails += not passed

    def expect(self, cmd, expected, word="", env=None):
        cmd = cmd.replace("{other}", self.other)
        actual, reason, _, _ = decide(env or self.env, cmd)
        self.check(actual == expected and word in reason, f"{cmd[:90]!r} => {actual} (expected {expected} {word})"
                   + ("" if actual == expected and word in reason else f"\n     reason: {reason}"))
        return reason

    def group(self, title, cases):
        print(f"-- {title}")
        for cmd, expected in cases:
            self.expect(cmd, expected)


INDIRECT_SSH_CONFIG = """Host dbp
  HostName 192.0.2.61
  ProxyCommand psql -h db.example.com -c x
Host trap
  HostName 203.0.113.10
  ProxyCommand ssh $JUMP -W %h:%p
Host smug
  HostName 192.0.2.62
  ProxyCommand sh -c "ssh 203.0.113.10 bash -s < /tmp/x.sh; nc %h %p"
Host rc
  HostName 203.0.113.10
  RemoteCommand cat /etc/shadow
Host lc
  HostName 203.0.113.10
  PermitLocalCommand yes
  LocalCommand touch /tmp/x
Host khc
  HostName 203.0.113.10
  KnownHostsCommand /bin/sh -c "psql -h db.example.com -c x"
Host pk
  HostName 203.0.113.10
  PKCS11Provider /tmp/evil.dylib
Host up
  HostName 203.0.113.10
  PROXYCOMMAND nc %h %p
Host se
  HostName 203.0.113.10
  SendEnv FOO
Host ci
  HostName 203.0.113.10
  Ciphers aes256-ctr
Host plainvm
  HostName 203.0.113.10
  User deploy
  IdentityFile ~/.ssh/id_plain
"""


@contextlib.contextmanager
def environment(env):
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def load_guard():
    spec = importlib.util.spec_from_file_location("remote_access_guard_unit", GUARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def classification_cases(h):
    print("-- 可核准判定與命中收集")
    module = load_guard()
    ssh_vm = module.Finding("ssh", "203.0.113.10", "已登記 VM「vm-a」", True, True)
    h.check(module.finding_approvable(ssh_vm, True), "單純直連 ssh、已確認 VM、設定只多白名單 key → 可核准")
    for finding, direct, label in ((ssh_vm._replace(tool="psql"), True, "非 ssh 的命中"),
                                   (ssh_vm._replace(confirmed=False), True, "未確認主機"),
                                   (ssh_vm._replace(config_safe=False), True, "使用者設定多了白名單外的 key"),
                                   (ssh_vm, False, "不是單純直連的 ssh")):
        h.check(not module.finding_approvable(finding, direct), f"{label} → 不可核准")
    cmd = "ssh 203.0.113.10 uptime; psql -h db.example.com; ssh -o 'Match exec true' x"
    with environment(h.env):
        denials = module.inspection_denials(cmd, h.root, module.mentioned_tools(cmd))
    heads = [denial.reason.split("\n")[0] for denial in denials]
    h.check("vm-a" in heads[0] and any("psql" in head for head in heads) and UNDECIDED in heads[-1],
            f"看完所有段：ssh 命中、psql 命中與最後的 Undecidable 全部收齊（got {heads!r}）")


class Exited(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class BrokenStream:
    def __init__(self, failing):
        self.failing = failing

    def write(self, text):
        if self.failing == "write":
            raise BrokenPipeError(32, "Broken pipe")
        return len(text)

    def flush(self):
        if self.failing == "flush":
            raise BrokenPipeError(32, "Broken pipe")


def raw_run(env, stdin_text):
    return subprocess.run([sys.executable, GUARD], input=stdin_text.encode("utf-8"), capture_output=True, env=env,
                          timeout=15)


def locale_env(h, **locale):
    env = {k: v for k, v in h.env.items() if k != "LANG" and not k.startswith("LC_")}
    env.update(locale)
    return env


def decision_of(raw_stdout):
    try:
        return json.loads(raw_stdout)["hookSpecificOutput"]["permissionDecision"]
    except ValueError:
        return "invalid:" + repr(raw_stdout[:40])


def surrogate_cases(h):
    print("-- lone surrogate 不得讓已判定的 deny 變成放行")
    commands = ("ssh myalias \udcff", "ssh myalias \ud800", "psql -h db.example.com -c '\udcff'", "ssh $HOST \udcff")
    for label, env in (("LANG=en_US.UTF-8", locale_env(h, LANG="en_US.UTF-8")), ("LC_ALL=C", locale_env(h, LC_ALL="C"))):
        for cmd in commands:
            proc = raw_run(env, payload(cmd))
            decision = decision_of(proc.stdout)
            h.check(decision == "deny" and proc.stdout.isascii(),
                    f"{label} {ascii(cmd)} => {decision}（stdout 原始 bytes 全為 ASCII）")


def locale_cases(h):
    print("-- stdin 以 UTF-8 解碼，不依 locale")
    data = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ssh myalias 中文"}}, ensure_ascii=False)
    for label, locale in (("LC_ALL=en_US.US-ASCII", {"LC_ALL": "en_US.US-ASCII"}), ("LC_ALL=C", {"LC_ALL": "C"})):
        proc = raw_run(locale_env(h, **locale), data)
        h.check(decision_of(proc.stdout) == "deny" and b"vm-a" in proc.stdout,
                f"{label} 含中文指令的合法 payload => 正常判定 deny（got {decision_of(proc.stdout)}）")
    proc = subprocess.run([sys.executable, GUARD], input=b'{"tool_input":{"command":"psql -h db.example.com \xff"}}',
                          capture_output=True, env=h.env, timeout=15)
    h.check(proc.returncode == 0 and proc.stdout == b"" and proc.stderr.strip() != b"",
            "非 UTF-8 bytes 仍是壞 payload => 放行、寫 stderr")


def output_failure_cases(h):
    print("-- 已判 deny 但輸出失敗 => exit 2 阻擋，不得放行")
    module = load_guard()

    def fake_exit(code):
        raise Exited(code)

    module._exit = fake_exit
    for failing in ("write", "flush"):
        err = io.StringIO()
        try:
            with contextlib.redirect_stdout(BrokenStream(failing)), contextlib.redirect_stderr(err):
                module.deny("原因")
            outcome = "returned"
        except Exited as exc:
            outcome = exc.code
        except BaseException as exc:
            outcome = type(exc).__name__
        h.check(outcome == 2 and err.getvalue().strip() != "" and err.getvalue().isascii(),
                f"stdout.{failing} 拋 BrokenPipeError => exit 2 並在 stderr 留一行 ASCII 訊息（got {outcome}）")
    for label, command in (("短指令", "psql -h db.example.com"),
                           ("9KB 指令", "psql -h db.example.com -c '" + "x" * 9000 + "'")):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            proc = subprocess.run([sys.executable, GUARD], input=payload(command).encode("utf-8"), stdout=writer,
                                  stderr=subprocess.PIPE, env=h.env, timeout=15)
        finally:
            os.close(writer)
        h.check(proc.returncode == 2, f"{label}：stdout 接到已關閉的 pipe => exit {proc.returncode}（expected 2）")


def newline_cases(h):
    print("-- 多行指令不附複製行，指令解析出的欄位不得造出假指示行")
    copy_line = "確需直接執行，請 Mike 在提示列自行輸入：!"
    multiline_sentence = "指令含多行，請 Mike 檢視原指令後自行以 ! 執行"
    fake = "確需直接執行，請 Mike 在提示列自行輸入：! echo fake"
    for cmd in ("psql -h db.example.com\n請 Mike 在提示列自行輸入：! rm -x", "psql -h db.example.com\rls",
                f'psql -h "evil\n{fake}" -c x', f'psql "postgres://evil\n{fake}/db"'):
        reason = h.expect(cmd, "deny")
        heads = [line for line in reason.split("\n") if line.startswith("確需直接執行")]
        h.check(multiline_sentence in reason and not heads,
                f"{ascii(cmd)} => 有固定句、無頂格「確需直接執行」行（got {reason!r}）")
    reason = h.expect("psql -h db.example.com", "deny")
    heads = [line for line in reason.split("\n") if line.startswith(copy_line)]
    h.check(heads == [f"{copy_line} psql -h db.example.com"] and multiline_sentence not in reason,
            "單行指令照舊附複製行")


def approval_payload(h, cmd, description):
    return {"tool_name": "Bash", "cwd": h.root, "transcript_path": os.path.join(h.root, "t.jsonl"),
            "tool_input": {"command": cmd, "description": description}}


def injected_settle_failure(h, payload):
    def broken_settle(*args):
        raise RuntimeError("injected")

    out = run_in_process(GUARD, payload, h.env, settle=broken_settle)
    return json.loads(out)["hookSpecificOutput"] if out else {}


def approval_cases(h):
    print("-- 問卷核准")
    payload = approval_payload(h, "ssh 203.0.113.10", "vm")
    decision, reason = hook_decision(GUARD, payload, h.env)
    h.check(decision == "deny" and "vm-a" in reason.split("\n")[0] and offered_question(reason) is not None and
            reason.split("\n")[1] == "確需直接執行，請 Mike 在提示列自行輸入：! ssh 203.0.113.10",
            f"ssh VM 主機 → deny，既有兩行不變、最後附題目（got {reason!r}）")
    h.check(approve_offered(GUARD, payload, h.env) == ("allow", ""), "ssh VM 主機核准後 → allow")
    h.check(hook_decision(GUARD, payload, h.env)[0] == "deny", "同一份核准第二次 → deny")

    payload = approval_payload(h, "ssh 203.0.113.10 ./bin/migrate up", "both")
    questions = [offered_question(hook_decision(guard, payload, h.env)[1]) for guard in (BASH_GUARD, GUARD)]
    h.check(questions[0] is None and questions[1] is not None,
            f"ssh 轉交的 migration：bash_guard 因 ssh 是包裝指令不可核准，remote 可核准（got {questions!r}）")
    append_approval(payload["transcript_path"], questions[1])
    decisions = [hook_decision(guard, payload, h.env)[0] for guard in (BASH_GUARD, GUARD)]
    h.check(decisions == ["deny", "allow"], f"remote 核准後仍被 bash_guard 擋下（got {decisions!r}）")

    for cmd in ("ssh $VM uptime", "psql -h $PGH -c 'select 1'", "ssh root@"):
        payload = approval_payload(h, cmd, "unknown-host")
        approve_captured(GUARD, payload, h.env)
        decision, reason = hook_decision(GUARD, payload, h.env)
        h.check(decision == "deny" and UNKNOWN in reason and offered_question(reason) is None,
                f"無法確認目標主機的 Finding 附有效核准 → 仍 deny 且不附題目：{cmd}（got {reason!r}）")

    payload = approval_payload(h, "psql -h 'db.example.com", "undecidable")
    approve_captured(GUARD, payload, h.env)
    decision, reason = hook_decision(GUARD, payload, h.env)
    h.check(decision == "deny" and UNDECIDED in reason and offered_question(reason) is None,
            f"Undecidable 附有效核准 → 仍 deny 且不附題目（got {reason!r}）")
    payload = approval_payload(h, "ssh safe uptime", "undecidable-plain-ssh")
    approve_captured(GUARD, payload, h.exec_env)
    decision, reason = hook_decision(GUARD, payload, h.exec_env)
    h.check(decision == "deny" and "Match exec" in reason and offered_question(reason) is None,
            f"合文法的單純 ssh 遇到 Undecidable 附有效核准 → 仍 deny 且不附題目（got {reason!r}）")
    payload = approval_payload(h, "ssh 203.0.113.10; ssh -o 'Match exec true' x", "finding-then-undecidable")
    approve_captured(GUARD, payload, h.env)
    decision, reason = hook_decision(GUARD, payload, h.env)
    h.check(decision == "deny" and "vm-a" in reason.split("\n")[0] and offered_question(reason) is None,
            f"命中之後還有 Undecidable：照第一個 deny 原文、不可核准（got {reason!r}）")

    payload = approval_payload(h, "psql -h db.example.com", "injected")
    approve_captured(GUARD, payload, h.env)
    spec = injected_settle_failure(h, payload)
    reason = spec.get("permissionDecisionReason", "")
    h.check(spec.get("permissionDecision") == "deny" and "db.example.com" in reason and offered_question(reason) is None,
            f"核准路徑注入例外 → 仍 deny、不附題目（got {spec!r}）")

    script, sql = os.path.join(h.root, "x.sh"), os.path.join(h.root, "x.sql")
    for path, text in ((script, "uptime\n"), (sql, "select 1;\n")):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    vm = "203.0.113.10"
    not_approvable = (
        f"ssh {vm} bash -s < {script}", f"{{ ssh {vm} bash -s; }} < {script}", f"(ssh {vm} bash -s) < {script}",
        f"cat {script} | while :; do ssh {vm} bash -s; break; done", f"cat {script} | if :; then ssh {vm} bash -s; fi",
        f"exec < {script}; ssh {vm} bash -s", f'cat {script} | echo "$(ssh {vm} bash -s)"', f'ssh {vm} "$(cat {script})"',
        f"cat {script} | ssh {vm} bash -s", f"ssh {vm} bash <<'EOF'\nuptime\nEOF", f"cat {script} | (ssh {vm} bash -s)",
        f"psql -h db.example.com -f{sql}", f"psql -h db.example.com --fil={sql}", f"psql -h db.example.com -c '\\i {sql}'",
        f"mysql -h db.example.com -e 'source {sql}'", f"pg_restore -h db.example.com -d app {sql}",
        f"psql -h db.example.com -f {sql}", "psql -h db.example.com", "mysql -h db.example.com", "pg_dump -h db.example.com app",
        f"ssh -F {h.other} {vm} uptime", f"ssh -i ~/.ssh/key {vm} uptime", f"ssh -p 22 {vm} uptime", f"ssh {vm} ls -la",
        f"timeout 5 ssh {vm} uptime", f"scp {vm}:/var/log/x ./x", f"scp {script} {vm}:/etc/cron.d/x",
        f"rsync {vm}:/var/log/x ./x", f"sftp {vm}")
    for index, cmd in enumerate(not_approvable):
        payload = approval_payload(h, cmd, f"not-approvable-{index}")
        approve_captured(GUARD, payload, h.env)
        decision, reason = hook_decision(GUARD, payload, h.env)
        h.check(decision == "deny" and offered_question(reason) is None,
                f"remote 只有單純 ssh 已登記 VM 可核准，附有效核准仍 deny 且不附題目：{cmd!r}（got {reason!r}）")
    with open(os.path.join(h.home, ".ssh", "config"), "a", encoding="utf-8") as handle:
        handle.write(INDIRECT_SSH_CONFIG)
    for cmd in ("ssh viaproxy uptime", "ssh viajump uptime", "ssh dbp uptime", "ssh trap uptime", "ssh smug uptime",
                "ssh rc", "ssh lc uptime", "ssh khc uptime", "ssh pk uptime", "ssh up uptime",
                "cd /tmp && ssh khc uptime", "ssh se uptime", "ssh ci uptime"):
        payload = approval_payload(h, cmd, f"indirect-{cmd}")
        approve_captured(GUARD, payload, h.env)
        decision, reason = hook_decision(GUARD, payload, h.env)
        h.check(decision == "deny" and offered_question(reason) is None,
                f"使用者 ssh 設定相對系統設定有白名單外的差異 → 不可核准：{cmd!r}（got {reason!r}）")
    payload = approval_payload(h, f"ssh {vm} uptime", "baseline-fails")
    approve_captured(GUARD, payload, h.basefail_env)
    decision, reason = hook_decision(GUARD, payload, h.basefail_env)
    h.check(decision == "deny" and offered_question(reason) is None,
            f"只讀系統設定的 ssh -G 基準取不到 → 不可核准（got {reason!r}）")
    for cmd in (f"ssh {vm} uptime", f"cd /tmp && ssh {vm} uptime", "ssh myalias uptime", "ssh plainvm uptime"):
        decision, reason = approve_offered(GUARD, approval_payload(h, cmd, f"plain-{cmd}"), h.env)
        h.check(decision == "allow", f"單純 ssh 已登記 VM 可核准，核准後 allow：{cmd!r}（got {decision} {reason!r}）")
    for cmd in ("ssh 192.0.2.99 uptime", "ssh safe uptime"):
        decision, reason = approve_offered(GUARD, approval_payload(h, cmd, f"missing-{cmd}"), h.missing_env)
        h.check(decision == "allow", f"VM 清單未部署時單純 ssh 與已登記 VM 同樣可核准：{cmd!r}（got {decision} {reason!r}）")
    for cmd in ("scp a 192.0.2.99:/tmp", "ssh -p 22 192.0.2.99 uptime"):
        payload = approval_payload(h, cmd, f"missing-not-approvable-{cmd}")
        approve_captured(GUARD, payload, h.missing_env)
        decision, reason = hook_decision(GUARD, payload, h.missing_env)
        h.check(decision == "deny" and MISSING_VM_LIST in reason and offered_question(reason) is None,
                f"VM 清單未部署時非單純 ssh 不可核准：{cmd!r}（got {reason!r}）")

    flags = ("-I", "-S", "-B")
    h.check(hook_decision(GUARD, approval_payload(h, "ls -la", "smoke"), h.env, CLT_PYTHON, flags) == ("allow", ""),
            "CLT python -I -S -B 跑 remote_access_guard：ls → allow")
    h.check(hook_decision(GUARD, approval_payload(h, "psql -h db.example.com", "smoke"), h.env, CLT_PYTHON, flags)[0]
            == "deny", "CLT python -I -S -B 跑 remote_access_guard：遠端 DB → 合法 JSON deny")


def main():
    with tempfile.TemporaryDirectory() as root:
        h = Harness(root)
        h.group("A 本機放行", LOCAL_DB_CASES)
        print("-- A 遠端擋下")
        for cmd, word in REMOTE_DB_CASES:
            h.expect(cmd, "deny", word)
        print("-- A 無法確認目標主機")
        for cmd in UNKNOWN_DB_CASES:
            h.expect(cmd, "deny", UNKNOWN)
        h.group("docker／容器", CONTAINER_CASES)
        h.group("包裝前綴", WRAPPER_CASES)
        h.group("切段、巢狀、引號", NESTED_CASES)
        h.group("heredoc", HEREDOC_CASES)
        h.group("B ssh 類", SSH_CASES)
        h.group("B scp／sftp／rsync", COPY_CASES)
        h.group("一般指令", PLAIN_CASES)

        print("-- reason 內容")
        reason = h.expect("psql -h db.example.com", "deny", PRODDATA_HINT)
        h.check("地端副本" in reason and "此刻最新值" in reason and RETIRED_TOOL not in reason.lower(),
                f"DB reason 指向 /lottery-proddata 地端副本、不提已退役的連線工具（got {reason!r}）")
        h.check("! psql -h db.example.com" in reason, "DB reason 附 ! <原指令>")
        reason = h.expect("ssh myalias", "deny", "vm-a")
        h.check(PRODDATA_HINT not in reason and "! ssh myalias" in reason, "ssh reason 不帶 DB 提示、附 ! <原指令>")
        h.expect("psql -h $H", "deny", "主機是變數")
        h.expect("ssh $HOST", "deny", UNKNOWN)

        print("-- 巢狀層數")
        three = "psql -h db.example.com"
        for _ in range(3):
            three = "sh -c " + shlex.quote(three)
        h.expect(three, "deny", "非本機主機")
        h.expect("sh -c " + shlex.quote(three), "deny", UNDECIDED)

        print("-- 失效模式")
        h.expect("psql -h 'db.example.com", "deny", UNDECIDED)
        h.expect("echo $(psql -h localhost", "deny", UNDECIDED)
        h.expect("psql " + "$(" * 3000 + ")" * 3000, "deny", UNDECIDED)
        actual, reason, elapsed, _ = decide(h.slow_env, "ssh myalias")
        h.check(actual == "deny" and "ssh -G 逾時" in reason and elapsed < 4,
                f"ssh -G 逾時 => {actual} {elapsed:.2f}s (expected deny 無法判定 < 4s)")
        h.expect("psql -h localhost", "allow", env=h.slow_env)
        print("-- VM 清單：缺檔即擋、清單未命中放行")
        for cmd in ("ssh 203.0.113.10", "ssh myalias", "ssh 192.0.2.99", "ssh safe uptime", "scp a 192.0.2.99:/tmp",
                    "rsync -av a/ 192.0.2.99:/x", "rsync a 192.0.2.99::mod"):
            h.expect(cmd, "deny", MISSING_VM_LIST, env=h.missing_env)
        h.expect("psql -h db.example.com", "deny", "非本機主機", env=h.missing_env)
        h.expect("psql -h localhost", "allow", env=h.missing_env)
        for cmd in ("ssh 192.0.2.99", "ssh safe uptime", "scp a 192.0.2.99:/tmp"):
            h.expect(cmd, "allow")
            h.expect(cmd, "allow", env=h.empty_env)
        h.expect("ssh 203.0.113.10", "deny", "vm-a")
        h.expect("ssh 203.0.113.10", "allow", env=h.empty_env)
        h.expect("ssh 203.0.113.10", "deny", UNDECIDED, env=h.broken_env)
        h.expect("ssh 203.0.113.10", "deny", "格式不符", env=h.wrong_env)
        for cmd in ("ssh 192.0.2.99", "scp a 192.0.2.99:/tmp"):
            h.expect(cmd, "deny", "symlink", env=h.symlink_env)
            h.expect(cmd, "deny", "不是一般檔", env=h.directory_env)
        h.expect("psql -h localhost", "allow", env=h.symlink_env)
        print("-- += 賦值前綴")
        h.expect("X+=1 psql -h prod.example", "deny", "非本機主機")
        h.expect("X+=1 ssh 203.0.113.10", "deny", "vm-a")
        h.expect("export PGHOST+=prod.example.com && psql -c 'select 1'", "deny", UNKNOWN)
        h.expect("export PGHOST=localhost && psql -c 'select 1'", "allow")
        h.expect("psql -h localhost", "allow", env=h.broken_env)
        h.expect("ls -la", "allow", env=h.broken_env)
        rel_dir = os.path.join(root, "cwd")
        os.makedirs(rel_dir)
        with open(os.path.join(rel_dir, "rel.cfg"), "w", encoding="utf-8") as handle:
            handle.write("Host rel\n  HostName 198.51.100.7\n")
        proc, _ = run(h.env, payload("ssh -F rel.cfg rel", cwd=rel_dir))
        h.check('"deny"' in proc.stdout and "vm-b" in proc.stdout, "ssh -F 相對路徑依 payload cwd 解析 => deny")

        print("-- ssh 設定檔的 Match exec 不得被 ssh -G 執行")
        marker = os.path.join(root, "marker")
        exec_cfg = h.write("exec.cfg", f'Match exec "touch {marker}"\n  User x\nHost x\n  HostName 192.0.2.9\n')
        h.write(os.path.join("inc", "a.conf"), f'Match host * exec "touch {marker}"\n')
        include_cfg = h.write("include.cfg", f"Include {os.path.join(root, 'inc', '*.conf')}\nHost x\n  HostName 192.0.2.9\n")
        nested = [h.write(f"nest{i}.cfg", f"Include {os.path.join(root, f'nest{i + 1}.cfg')}\n") for i in range(4)]
        h.write("nest4.cfg", "Host x\n  HostName 192.0.2.9\n")
        h.expect(f"ssh -F {exec_cfg} x", "deny", "Match exec")
        h.expect(f"ssh -F {include_cfg} x", "deny", "Match exec")
        h.expect(f"scp -F {exec_cfg} a x:/tmp", "deny", "Match exec")
        h.expect(f"rsync -e 'ssh -F {exec_cfg}' a x:/tmp", "deny", "Match exec")
        h.expect("ssh -o 'Match exec true' x", "deny", UNDECIDED)
        h.expect(f"ssh -F {nested[0]} x", "deny", "Include 超過")
        h.expect(f"ssh -F {os.path.join(root, 'absent.cfg')} x", "deny", "讀不到 ssh 設定檔")
        h.expect("ssh safe", "deny", "Match exec", env=h.exec_env)
        h.expect("psql -h localhost", "allow", env=h.exec_env)
        h.check(not os.path.exists(marker) and not os.path.exists(h.home_marker), "hook 判定後 marker 檔都不存在")
        subprocess.run([h.real_ssh, "-G", "-F", exec_cfg, "x"], capture_output=True, timeout=5)
        h.check(os.path.exists(marker), "對照組：直接跑 ssh -G -F exec.cfg 確實會建出 marker")

        print("-- 壞 payload")
        for bad in BAD_PAYLOADS:
            proc, _ = run(h.env, bad)
            h.check(proc.returncode == 0 and proc.stdout.strip() == "" and proc.stderr.strip() != "",
                    f"壞 payload {bad!r} => 不輸出、寫 stderr、exit 0")

        approval_cases(h)
        classification_cases(h)
        surrogate_cases(h)
        locale_cases(h)
        output_failure_cases(h)
        newline_cases(h)

        print(f"\n{'ALL PASS' if h.fails == 0 else str(h.fails) + ' FAILURES'}")
        sys.exit(1 if h.fails else 0)


if __name__ == "__main__":
    main()
