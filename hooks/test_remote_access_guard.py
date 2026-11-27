#!/usr/bin/env python3
"""remote_access_guard 探針：餵已知 payload 驗證判定。connections.json 用暫存檔；HOME 指到暫存目錄，hook 依 HOME 掃
~/.ssh/config，PATH 上的假 ssh 只接受 -G 並強制加 -F $HOME/.ssh/config（ssh 本身看 passwd 家目錄、不看 HOME）。"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "remote_access_guard.py")
HOST_ENV = ("PGHOST", "PGHOSTADDR", "PGSERVICE", "MYSQL_HOST")
CMUX_HINT = "cmux-debug-cli.sh db query"
UNKNOWN = "無法確認目標主機"
UNDECIDED = "無法判定"

CONNECTIONS = {
    "connections": [
        {"kind": "vm", "name": "vm-a", "host": "203.0.113.10", "port": 22},
        {"kind": "vm", "name": "vm-b", "host": "198.51.100.7", "port": 9716},
        {"kind": "vm", "name": "vm-jump", "host": "198.51.100.20", "port": 22},
        {"kind": "vm", "name": "vm-case", "host": "VM.Example.COM", "port": 22},
        {"kind": "vm", "name": "local-vm", "host": "127.0.0.1", "port": 2222},
        {"kind": "db", "name": "prod-db", "host": "192.0.2.200", "port": 3306},
    ],
    "credentials": [],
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
    ('cmux db query dev-gold "select 1"', "allow"),
    ("cat ~/.ssh/config", "allow"),
    ("man ssh", "allow"),
    ("which psql", "allow"),
    ("brew install mysql", "allow"),
    ("grep -rn psql hooks/", "allow"),
    ("echo 'unterminated", "allow"),
]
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
        self.connections = self.write("connections.json", json.dumps(CONNECTIONS))
        self.broken = self.write("broken.json", '{"connections": [')
        self.wrong_shape = self.write("wrong.json", '{"connections": 5}')
        fake = os.path.join(root, "fakebin")
        slow = os.path.join(root, "slowbin")
        os.makedirs(fake)
        os.makedirs(slow)
        self.executable(os.path.join(fake, "ssh"),
                        f'#!/bin/sh\n[ "$1" = "-G" ] || exit 97\nexec {shlex.quote(real_ssh)} -F "$HOME/.ssh/config" "$@"\n')
        self.executable(os.path.join(slow, "ssh"), "#!/bin/sh\nexec sleep 10\n")
        base = {k: v for k, v in os.environ.items() if k not in HOST_ENV}
        base["HOME"] = self.home
        self.real_ssh = real_ssh
        self.env = dict(base, CMUX_CONNECTIONS_FILE=self.connections, PATH=fake + os.pathsep + base["PATH"])
        self.slow_env = dict(self.env, PATH=slow + os.pathsep + base["PATH"])
        self.missing_env = dict(self.env, CMUX_CONNECTIONS_FILE=os.path.join(root, "absent.json"))
        self.broken_env = dict(self.env, CMUX_CONNECTIONS_FILE=self.broken)
        self.wrong_env = dict(self.env, CMUX_CONNECTIONS_FILE=self.wrong_shape)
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
        reason = h.expect("psql -h db.example.com", "deny", CMUX_HINT)
        h.check("正式版 cmux.app 沒有" in reason and "CMUX_TAG=conn bash" in reason, "DB reason 註明 DEV build 與可執行形式")
        h.check("! psql -h db.example.com" in reason, "DB reason 附 ! <原指令>")
        reason = h.expect("ssh myalias", "deny", "vm-a")
        h.check(CMUX_HINT not in reason and "! ssh myalias" in reason, "ssh reason 不帶 cmux 提示、附 ! <原指令>")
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
        h.expect("ssh 203.0.113.10", "allow", env=h.missing_env)
        h.expect("ssh myalias", "allow", env=h.missing_env)
        h.expect("psql -h db.example.com", "deny", "非本機主機", env=h.missing_env)
        h.expect("ssh 203.0.113.10", "deny", UNDECIDED, env=h.broken_env)
        h.expect("ssh 203.0.113.10", "deny", "格式不符", env=h.wrong_env)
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

        print(f"\n{'ALL PASS' if h.fails == 0 else str(h.fails) + ' FAILURES'}")
        sys.exit(1 if h.fails else 0)


if __name__ == "__main__":
    main()
