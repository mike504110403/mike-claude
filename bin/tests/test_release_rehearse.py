import importlib.machinery
import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "release-rehearse")
TRAILER = "-- Dump completed on 2026-12-15\n"

FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
data = sys.stdin.read() if "-i" in args else ""
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"tool": "docker", "args": args, "stdin": data}) + "\n")
if args[:1] == ["rm"] and os.environ.get("FAKE_DOCKER_RM_FAIL"):
    print("Cannot connect to the Docker daemon", file=sys.stderr)
    sys.exit(1)
if args[:1] == ["ps"]:
    print("abc123" if os.environ.get("FAKE_DOCKER_RM_FAIL") else "")
    sys.exit(0)
statement = args[args.index("-e", 4) + 1] if args[:1] == ["exec"] and "-e" in args[4:] else ""
fail = os.environ.get("FAKE_SQL_FAIL")
if fail and (fail in statement or fail in data):
    print("ERROR 1064", file=sys.stderr)
    sys.exit(1)
print("Warning: noise on stderr", file=sys.stderr)
if "-N" in args:
    print("1158")
elif "WHERE id >" in statement:
    print("id\tversion\n1159\t20261209_x")
elif "LIMIT 15" in statement:
    print("id\tversion\n1158\t20261208_y")
elif statement.startswith("SELECT game_id"):
    print("game_id\tCOUNT(*)\n32\t40")
'''

FAKE_GO = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"tool": "go", "args": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
if os.environ.get("FAKE_GO_FAIL"):
    sys.exit(1)
target = sys.argv[sys.argv.index("-o") + 1]
with open(target, "w") as out:
    out.write("""#!/usr/bin/env python3
import json, os, sys, time
mysql_env = {k: v for k, v in os.environ.items() if k.upper().startswith("MYSQL__")}
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"tool": "platform", "config": os.environ.get("CONFIG_FILE"), "cwd": os.getcwd(),
                          "mysql_env": mysql_env}) + "\\n")
mode = os.environ.get("FAKE_PLATFORM", "done")
if mode == "exit":
    sys.exit(3)
print("Migration 20261209_x applied", flush=True)
print("资料库迁移完成" if mode == "done" else "资料库迁移失败", flush=True)
if mode == "fail-exit":
    sys.exit(0)
time.sleep(30)
""")
os.chmod(target, 0o755)
'''

FAKE_MYSQLDUMP = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"tool": "mysqldump", "args": sys.argv[1:], "pwd": os.environ.get("MYSQL_PWD")}) + "\n")
print("-- dump")
if os.environ.get("FAKE_DUMP_FAIL") and "--no-data" in sys.argv:
    sys.exit(3)
print("-- Dump completed on 2026-12-15")
'''


def load_script():
    loader = importlib.machinery.SourceFileLoader("release_rehearse_script", SCRIPT)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("release_rehearse_script", loader))
    loader.exec_module(module)
    return module


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def config_text(port, slave_host=None):
    return textwrap.dedent('''\
        # Host: "10.0.0.1:3306" 註解不算
        Mysql:
          Master:
            Host: "127.0.0.1:%d"
            Username: "root"
            Port: %d # 死欄位
          Slave:
            Host: "%s"
        Redis:
          Db0:
            Host: "localhost:6679"
        ''') % (port, port, slave_host or "127.0.0.1:%d" % port)


BYPASS_CONFIGS = {
    "lowercase key": "Mysql:\n  Master:\n    Host: \"127.0.0.1:3320\"\n  Slave:\n    host: \"127.0.0.1:3310\"\n",
    "flow mapping": "Mysql:\n  Master: {Host: \"127.0.0.1:3310\"}\n",
    "merge anchor": "Prod: &prod\n  Host: \"127.0.0.1:3310\"\nMysql:\n  Master:\n    <<: *prod\n",
    "quoted key": "Mysql:\n  Master:\n    \"Host\": \"127.0.0.1:3310\"\n",
    "missing host": "Mysql:\n  Master:\n    Host: \"127.0.0.1:3320\"\n  Slave:\n    Username: root\n",
    "localhost": "Mysql:\n  Master:\n    Host: \"localhost:3320\"\n",
    "two hosts": "Mysql:\n  Master:\n    Host: \"127.0.0.1:3320\"\n    Host: \"127.0.0.1:3310\"\n",
    "second mysql block": "Mysql:\n  Master:\n    Host: \"127.0.0.1:3320\"\nmysql:\n  Master:\n    Host: \"127.0.0.1:3310\"\n",
    "other sub block": "Mysql:\n  Master:\n    Host: \"127.0.0.1:3320\"\n  Report:\n    Host: \"127.0.0.1:3310\"\n",
    "anchor value": "Mysql:\n  Master:\n    Host: *prodhost\n",
    "tab indent": "Mysql:\n  Master:\n\tHost: \"127.0.0.1:3320\"\n",
    "no mysql": "Redis:\n  Db0:\n    Host: \"localhost:6679\"\n",
}
VALID_MYSQL = "Mysql:\n  Master:\n    Host: \"127.0.0.1:3320\"\n"
BYPASS_CONFIGS.update({
    "dotted top key": VALID_MYSQL + "Mysql.Report:\n  Host: \"127.0.0.1:3310\"\n",
    "dotted leaf key": VALID_MYSQL + "mysql.report.host: \"127.0.0.1:3310\"\n",
    "escaped key": VALID_MYSQL + "\"\\x4DYSQL\":\n  Report:\n    Host: \"127.0.0.1:3310\"\n",
    "top merge": VALID_MYSQL + "<<: {MYSQL: {Report: {Host: \"127.0.0.1:3310\"}}}\n",
    "second document": VALID_MYSQL + "---\nMysql:\n  Master:\n    Host: \"127.0.0.1:3310\"\n",
})


class RehearseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.bin = os.path.join(root, "fakebin")
        os.makedirs(self.bin)
        for name, body in (("docker", FAKE_DOCKER), ("go", FAKE_GO), ("mysqldump", FAKE_MYSQLDUMP)):
            path = os.path.join(self.bin, name)
            with open(path, "w") as out:
                out.write(body.replace("#!/usr/bin/env python3", "#!" + sys.executable, 1))
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        self.log = os.path.join(root, "calls.jsonl")
        self.work = os.path.join(root, "work")
        self.src = os.path.join(root, "platform-rel")
        os.makedirs(self.work)
        os.makedirs(self.src)
        open(os.path.join(self.src, "main.go"), "w").close()
        self.port = free_port()
        self.write(os.path.join(self.work, "platform-rehearsal.yml"), config_text(self.port))
        for name in ("small.sql", "big-schema.sql"):
            self.write(os.path.join(self.work, name), "-- %s\n%s" % (name, TRAILER))
        self.env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_LOG=self.log)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as out:
            out.write(text)

    def read(self, *parts):
        with open(os.path.join(*parts), encoding="utf-8") as handle:
            return handle.read()

    def cli(self, *args, **env):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True,
                              env=dict(self.env, **env), timeout=60)

    def calls(self, tool=None):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle]
        return [row for row in rows if tool is None or row["tool"] == tool]

    def run_args(self, *extra):
        return ("run", self.work, "--src", self.src, "--port", str(self.port), *extra)

    def test_run_applies_ddl_in_order_and_writes_result(self):
        first = os.path.join(self.tmp.name, "01-backfill.sql")
        second = os.path.join(self.tmp.name, "02-batch.sql")
        checks = os.path.join(self.tmp.name, "checks.sql")
        self.write(first, "ALTER TABLE bet_record MODIFY odds decimal(11,4);\n")
        self.write(second, "ALTER TABLE bet_record ADD COLUMN odds_detail JSON NULL;\n")
        self.write(checks, "--- M6 新賠率筆數\nSELECT game_id, COUNT(*) FROM game_odds GROUP BY game_id;\n")
        done = self.cli(*self.run_args("--ddl", first, "--ddl", second, "--checks", checks))
        self.assertEqual(done.returncode, 0, done.stderr)
        stdins = [row["stdin"] for row in self.calls("docker") if row["stdin"]]
        self.assertEqual(stdins, [self.read(self.work, "small.sql"), self.read(self.work, "big-schema.sql"),
                                  self.read(first), self.read(second)])
        run_call = next(row for row in self.calls("docker") if row["args"][0] == "run")
        self.assertIn("127.0.0.1:%d:3306" % self.port, run_call["args"])
        ready_call = next(row for row in self.calls("docker") if "SELECT 1" in row["args"])
        self.assertIn("-h127.0.0.1", ready_call["args"])
        platform = self.calls("platform")[0]
        self.assertEqual(platform["config"], os.path.join(os.path.realpath(self.work), "platform-rehearsal.yml"))
        self.assertEqual(os.path.realpath(platform["cwd"]), os.path.realpath(self.src))
        result = self.read(self.work, "result.txt")
        self.assertIn("--- migration：完成", result)
        self.assertIn("--- 彩排前最後 15 筆（max id 1158）\nid\tversion\n1158\t20261208_y", result)
        self.assertIn("--- 本次新跑的 migration\nid\tversion\n1159\t20261209_x", result)
        self.assertIn("--- M6 新賠率筆數\ngame_id\tCOUNT(*)\n32\t40", result)
        self.assertNotIn("noise", result)
        statements = [row["args"][-1] for row in self.calls("docker") if "-e" in row["args"]]
        self.assertTrue(any(text.startswith("UPDATE providers SET status=0") for text in statements))
        self.assertIn("资料库迁移完成", self.read(self.work, "migrate-log.txt"))
        self.assertIn("收尾：release-rehearse clean", done.stdout)

    def test_platform_env_drops_overrides_and_forces_container_host(self):
        done = self.cli(*self.run_args(), MYSQL__MASTER__HOST="127.0.0.1:3310", mysql__report__host="rds:3306")
        self.assertEqual(done.returncode, 0, done.stderr)
        expected = "127.0.0.1:%d" % self.port
        self.assertEqual(self.calls("platform")[0]["mysql_env"],
                         {"MYSQL__MASTER__HOST": expected, "MYSQL__SLAVE__HOST": expected})

    def test_config_pointing_elsewhere_stops_before_docker(self):
        for host in ("127.0.0.1:3310", "slave-wx-prod-rds.example.com:3306"):
            with self.subTest(host=host):
                self.write(os.path.join(self.work, "platform-rehearsal.yml"), config_text(self.port, host))
                done = self.cli(*self.run_args())
                self.assertEqual(done.returncode, 2)
                self.assertIn(host, done.stderr)
                self.assertEqual(self.calls(), [])

    def test_config_accepts_template_shape_only(self):
        module = load_script()
        self.assertEqual(module.mysql_sub_blocks(config_text(3320), 3320), ["Master", "Slave"])
        for label, text in BYPASS_CONFIGS.items():
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    module.mysql_sub_blocks(text, 3320)

    def test_port_in_use_stops_before_container(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", self.port))
            busy.listen()
            done = self.cli(*self.run_args())
        self.assertEqual(done.returncode, 2)
        self.assertIn("已被占用", done.stderr)
        self.assertEqual([row["args"][0] for row in self.calls("docker")], ["rm"])

    def test_name_without_rehearsal_is_refused(self):
        done = self.cli(*self.run_args("--name", "lottery_mysql_dev"))
        self.assertEqual(done.returncode, 2)
        done = self.cli("clean", self.work, "--name", "lottery_mysql_dev")
        self.assertEqual(done.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_missing_or_incomplete_dump_and_missing_ddl_stop_before_docker(self):
        done = self.cli(*self.run_args("--ddl", os.path.join(self.tmp.name, "nope.sql")))
        self.assertEqual(done.returncode, 2)
        self.write(os.path.join(self.work, "big-schema.sql"), "CREATE TABLE bet_record (\n")
        done = self.cli(*self.run_args())
        self.assertEqual(done.returncode, 2)
        self.assertIn("dump 不完整", done.stderr)
        os.remove(os.path.join(self.work, "small.sql"))
        done = self.cli(*self.run_args())
        self.assertEqual(done.returncode, 2)
        self.assertIn("先跑 release-rehearse dump", done.stderr)
        self.assertEqual(self.calls(), [])

    def test_ddl_error_stops_before_platform_and_prints_cleanup(self):
        ddl = os.path.join(self.tmp.name, "bad.sql")
        self.write(ddl, "ALTER TABLE broken;\n")
        done = self.cli(*self.run_args("--ddl", ddl), FAKE_SQL_FAIL="broken")
        self.assertEqual(done.returncode, 2)
        self.assertIn("SQL 失敗", done.stderr)
        self.assertIn("收尾：release-rehearse clean", done.stdout)
        self.assertEqual(self.calls("go"), [])

    def test_migration_failure_and_early_exit_return_1(self):
        cases = (("fail", "失敗"), ("fail-exit", "失敗"), ("exit", "platform 先退出（exit 3）"))
        for mode, word in cases:
            with self.subTest(mode=mode):
                done = self.cli(*self.run_args(), FAKE_PLATFORM=mode)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn("--- migration：" + word + "\n", self.read(self.work, "result.txt"))

    def test_build_failure_stops(self):
        done = self.cli(*self.run_args(), FAKE_GO_FAIL="1")
        self.assertEqual(done.returncode, 2)
        self.assertEqual(self.calls("platform"), [])

    def test_wait_times_out_and_rereads_log_after_exit(self):
        module = load_script()
        ticks = iter(range(0, 1000, 5))

        class Alive:
            returncode = None

            def poll(self):
                return None

        outcome = module.wait_migration(os.path.join(self.work, "none.log"), Alive(), 10,
                                        clock=lambda: next(ticks), sleep=lambda _: None)
        self.assertEqual(outcome, "逾時（10 秒）")
        log_path = os.path.join(self.work, "late.log")

        class ExitsAfterWriting:
            returncode = 0

            def poll(inner):
                self.write(log_path, "资料库迁移失败\n")
                return 0

        self.assertEqual(module.wait_migration(log_path, ExitsAfterWriting(), 10), "失敗")

    def test_checks_file_needs_sections_with_sql(self):
        checks = os.path.join(self.tmp.name, "checks.sql")
        self.write(checks, "SELECT 1;\n")
        self.assertEqual(self.cli(*self.run_args("--checks", checks)).returncode, 2)
        self.write(checks, "--- 空段\n--- 有 SQL\nSELECT 1;\n")
        self.assertEqual(self.cli(*self.run_args("--checks", checks)).returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_clean_removes_dump_and_binary_only(self):
        for name in ("platform", "small.sql.partial", "result.txt", "migrate-log.txt", "platform.log"):
            self.write(os.path.join(self.work, name), "x")
        done = self.cli("clean", self.work)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(os.listdir(self.work)),
                         ["migrate-log.txt", "platform-rehearsal.yml", "platform.log", "result.txt"])
        self.assertEqual(self.calls("docker")[0]["args"], ["rm", "-f", "lottery-rehearsal"])

    def test_clean_fails_when_container_survives(self):
        done = self.cli("clean", self.work, FAKE_DOCKER_RM_FAIL="1")
        self.assertEqual(done.returncode, 2)
        self.assertIn("還在", done.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.work, "small.sql")))

    def test_dump_reads_local_base_and_keeps_failed_output_out(self):
        os.remove(os.path.join(self.work, "small.sql"))
        os.remove(os.path.join(self.work, "big-schema.sql"))
        done = self.cli("dump", self.work)
        self.assertEqual(done.returncode, 0, done.stderr)
        first, second = self.calls("mysqldump")
        self.assertEqual(first["args"][first["args"].index("-h") + 1], "127.0.0.1")
        self.assertEqual(first["args"][first["args"].index("-P") + 1], "3312")
        self.assertIn("--ignore-table=lottery.bet_record", first["args"])
        self.assertIn("--no-data", second["args"])
        self.assertIn("bet_record", second["args"])
        self.assertTrue(self.read(self.work, "small.sql").endswith(TRAILER))
        done = self.cli("dump", self.work, FAKE_DUMP_FAIL="1")
        self.assertEqual(done.returncode, 2)
        self.assertEqual([name for name in os.listdir(self.work) if ".sql" in name], [])
        done = self.cli(*self.run_args())
        self.assertEqual(done.returncode, 2)
        self.assertIn("先跑 release-rehearse dump", done.stderr)


if __name__ == "__main__":
    unittest.main()
