#!/bin/bash
# test_verify_run.sh — bin/verify-run 的 seam 測試（只經 CLI：stdout + exit code）。
# 腳本路徑由 VERIFY_RUN 決定（預設 ../verify-run）。fixture 全在 mktemp -d 底下。
set -u

VR="${VERIFY_RUN:-$(cd "$(dirname "$0")/.." && pwd)/verify-run}"

PASS_COUNT=0
FAIL_COUNT=0
TMP_ROOT="${TMPDIR:-/tmp}"
TMP="$(mktemp -d "${TMP_ROOT%/}/verify-run-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

ok() { PASS_COUNT=$((PASS_COUNT + 1)); echo "[PASS] $1"; }
bad() { FAIL_COUNT=$((FAIL_COUNT + 1)); echo "[FAIL] $1"; }

assert_eq() {
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected=$2 actual=$3)"; fi
}
assert_contains() {
  if printf '%s\n' "$2" | grep -qF -- "$3"; then ok "$1"; else bad "$1 (找不到: $3)"; fi
}
assert_not_contains() {
  if printf '%s\n' "$2" | grep -qF -- "$3"; then bad "$1 (不該出現: $3)"; else ok "$1"; fi
}
assert_line() {
  if printf '%s\n' "$2" | grep -qxF -- "$3"; then ok "$1"; else bad "$1 (沒有整行: $3)"; fi
}
assert_count() {
  local n
  n="$(printf '%s\n' "$2" | grep -cxF -- "$3")"
  if [ "$n" = "$4" ]; then ok "$1"; else bad "$1 (整行出現 $n 次，預期 $4：$3)"; fi
}
exists() { if [ -e "$1" ]; then echo yes; else echo no; fi; }

vr() { OUT="$("$VR" "$@" 2>&1)"; RC=$?; }

export VERIFY_RUN_CHECKS="$TMP/checks"

# ---------- fixture ----------
FX="$TMP/fx"
mkdir -p "$FX"
script() { cat > "$FX/$1"; }

script both.sh <<'SH'
echo out-line-1
echo err-line-2 >&2
SH
script fail_a.sh <<'SH'
echo "[FAIL] a"
echo "== done =="
exit 1
SH
script fail_aa.sh <<'SH'
echo "[FAIL] a"
echo "[FAIL] a"
echo "== done =="
exit 1
SH
script fail_ab.sh <<'SH'
echo "[FAIL] a"
echo "[FAIL] b"
echo "== done =="
exit 1
SH
script silent_fail.sh <<'SH'
echo boom
exit 3
SH
script crash.sh <<'SH'
echo "[FAIL] a"
nosuchcmd_xyz
exit 1
SH
script suffix_item.sh <<'SH'
echo "[FAIL] x [build failed]"
echo "== done =="
exit 1
SH
script go_fail.sh <<'SH'
echo "=== RUN   TestX"
echo "=== RUN   TestX/sub"
echo "--- FAIL: TestX (0.00s)"
echo "    --- FAIL: TestX/sub (0.00s)"
echo "=== RUN   TestY"
echo "--- SKIP: TestY (0.00s)"
printf 'FAIL\tpkg/a\t0.012s\n'
echo "FAIL"
exit 1
SH
script go_fail_z.sh <<'SH'
echo "=== RUN   TestX"
echo "=== RUN   TestX/sub"
echo "=== RUN   TestZ"
echo "--- FAIL: TestX (0.00s)"
echo "    --- FAIL: TestX/sub (0.00s)"
echo "--- FAIL: TestZ (0.00s)"
printf 'FAIL\tpkg/a\t0.012s\n'
exit 1
SH
script go_ok.sh <<'SH'
echo "=== RUN   TestA"
echo "--- PASS: TestA (0.00s)"
printf 'ok  \tpkg/a\t0.010s\n'
SH
script go_build_fail.sh <<'SH'
echo "=== RUN   TestOther"
echo "--- PASS: TestOther (0.00s)"
printf 'FAIL\tpkg/b [build failed]\n'
exit 1
SH
script go_noverbose.sh <<'SH'
echo "--- FAIL: TestX (0.00s)"
printf 'FAIL\tpkg/a\t0.012s\n'
exit 1
SH
script go_json.sh <<'SH'
echo '{"Action":"run","Package":"pkg/a","Test":"TestX"}'
echo '{"Action":"skip","Package":"pkg/a","Test":"TestY"}'
echo '{"Action":"fail","Package":"pkg/a","Test":"TestX"}'
exit 1
SH
script go_noresult.sh <<'SH'
echo "=== RUN   TestA"
echo "--- FAIL: TestA (0.00s)"
echo "=== RUN   TestNewFatal"
printf 'FAIL\tpkg/a\t0.100s\n'
exit 1
SH
script go_nosummary.sh <<'SH'
echo "=== RUN   TestA"
echo "--- FAIL: TestA (0.00s)"
exit 1
SH
script killed.sh <<'SH'
echo "[FAIL] a"
echo "== done =="
kill -9 $$
SH
script go_remnant.sh <<'SH'
echo "=== RUN   TestA"
echo "--- PASS: TestA (0.00s)"
echo "PASS"
printf 'ok  \tex/a\t0.100s\n'
echo "=== RUN   TestKnown"
echo "--- FAIL: TestKnown (0.00s)"
exit 1
SH
script go_cover_last.sh <<'SH'
echo "=== RUN   TestX"
echo "--- FAIL: TestX (0.00s)"
echo "FAIL"
printf 'FAIL\tpkg/a\t0.012s\n'
printf '\tpkg/c\t\tcoverage: 0.0%% of statements\n'
echo "FAIL"
exit 1
SH
script go_testmain.sh <<'SH'
echo "=== RUN   TestConfig"
echo "--- PASS: TestConfig (0.00s)"
echo "PASS"
printf 'ok  \tex/a\t0.100s\n'
echo "2026/11/26 15:25:08 setup"
printf 'FAIL\tex/b\t0.773s\n'
exit 1
SH
script go_samename.sh <<'SH'
echo "=== RUN   TestConfig"
echo "--- PASS: TestConfig (0.00s)"
echo "PASS"
printf 'ok  \tex/a\t0.100s\n'
echo "=== RUN   TestConfig"
printf 'FAIL\tex/b\t0.200s\n'
exit 1
SH
script go_mixed.sh <<'SH'
echo "=== RUN   TestA"
echo "--- PASS: TestA (0.00s)"
echo "PASS"
printf 'ok  \tex/a\t0.100s\n'
printf 'ok  \tex/b\t0.100s\n'
SH
script go_exempt.sh <<'SH'
printf '?   \tex/c\t[no test files]\n'
echo "testing: warning: no tests to run"
echo "PASS"
printf 'ok  \tex/d\t0.500s [no tests to run]\n'
echo "=== RUN   TestA"
echo "--- PASS: TestA (0.00s)"
echo "PASS"
printf 'ok  \tex/a\t0.100s\n'
SH
script go_bench.sh <<'SH'
echo "=== RUN   BenchmarkB"
echo "=== RUN   TestA"
echo "--- FAIL: TestA (0.00s)"
printf 'FAIL\tex/a\t0.100s\n'
exit 1
SH
script tsc_located.sh <<'SH'
echo "src/a.ts(1,2): error TS2322: bad"
exit 2
SH
script tsc_fail.sh <<'SH'
echo "src/a.ts(1,2): error TS2322: bad"
echo "src/b.ts(3,4): error TS2345: worse"
echo "src/c.ts(5,6): error TS2000: see x.ts(1,2): error TS9999"
echo "note: see y.ts(1,2): error TS8888"
echo "error TS6053: File 'z.ts' not found."
echo "== done =="
exit 2
SH
script py_fail.sh <<'SH'
echo "FAIL: test_one (mod.Case)"
echo "ERROR: test_two (mod.Case)"
echo "[FAIL] ignored-by-custom-pattern"
echo "== done =="
exit 1
SH
script env_fail.sh <<'SH'
printf '[FAIL] %s\n' "$X"
exit 1
SH
script cwd_fail.sh <<'SH'
printf '[FAIL] %s\n' "$(pwd -P)"
exit 1
SH

REPO="$TMP/.foo"
mkdir -p "$REPO/pkg/foo" "$REPO/sub"
printf 'package foo\n' > "$REPO/pkg/foo/foo.go"
printf 'package foo\n\nimport "os"\n\nconst addrEnv = "BAZ_TEST_ADDR"\n\nvar a = os.Getenv("FOO_TEST_DSN")\nvar b = os.Getenv("FOO_DEBUG")\nvar c = os.Getenv("BAR_TEST_URL")\nvar d = os.Getenv(addrEnv)\n' > "$REPO/pkg/foo/foo_test.go"
printf 'x\n' > "$REPO/sub/f"
(
  cd "$REPO" && git init -q && git config user.email t@example.com && git config user.name t \
    && git add . && git commit -q -m init
) >/dev/null 2>&1
BASE="$(git -C "$REPO" rev-parse HEAD)"
printf 'package foo\n\nfunc F() {}\n' > "$REPO/pkg/foo/foo.go"
git -C "$REPO" commit -q -am change >/dev/null 2>&1
WT="$TMP/linked"
git -C "$REPO" worktree add -q -b wt/x "$WT" >/dev/null 2>&1

cfg() { cat > "$TMP/cfg_$1.json"; }
DONE='"done_pattern":"^== done =="'

# ---------- 1. generic 通過 + log 完整 ----------
cfg pass <<EOF
{"commands":[{"name":"ok","cmd":"bash $FX/both.sh","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_pass.json" --out "$TMP/out1"
assert_eq "pass: exit 0" 0 "$RC"
assert_line "pass: RESULT PASS" "$OUT" "RESULT PASS"
assert_eq "pass: log 存在" yes "$(exists "$TMP/out1/ok.log")"
LOGTXT="$(cat "$TMP/out1/ok.log" 2>/dev/null)"
assert_contains "pass: log 含 stdout" "$LOGTXT" "out-line-1"
assert_contains "pass: log 含 stderr" "$LOGTXT" "err-line-2"
assert_contains "pass: 結果表含 log 路徑" "$OUT" "$TMP/out1/ok.log"
assert_contains "pass: 結果表欄位" "$OUT" "ok | 0 | NEW 0 | KNOWN 0 | UNPARSED 0 | SKIP 0 | "

# ---------- 2. known_fail 吸收／新增失敗 ----------
cfg known <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/fail_a.sh","kind":"generic",$DONE,"known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_known.json" --out "$TMP/out2"
assert_eq "known: 全吸收 exit 0" 0 "$RC"
assert_line "known: RESULT PASS" "$OUT" "RESULT PASS"
assert_line "known: KNOWN_FAIL 行" "$OUT" "KNOWN_FAIL g a"
assert_contains "known: 表 KNOWN 1" "$OUT" "g | 1 | NEW 0 | KNOWN 1 | UNPARSED 0 | SKIP 0 | "

cfg newfail <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/fail_ab.sh","kind":"generic",$DONE,"known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_newfail.json" --out "$TMP/out2b"
assert_eq "newfail: exit 1" 1 "$RC"
assert_line "newfail: NEW_FAIL b" "$OUT" "NEW_FAIL g b"
assert_not_contains "newfail: a 不是 NEW_FAIL" "$OUT" "NEW_FAIL g a"
assert_line "newfail: RESULT FAIL" "$OUT" "RESULT FAIL"

# ---------- 2b. known_fail count ----------
cfg count1 <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/fail_aa.sh","kind":"generic",$DONE,"known_fail":[{"re":"^a\$","count":1}]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_count1.json" --out "$TMP/out2c"
assert_eq "count: 超出次數 exit 1" 1 "$RC"
assert_count "count: 恰 1 個 NEW_FAIL" "$OUT" "NEW_FAIL g a" 1
assert_count "count: 恰 1 個 KNOWN_FAIL" "$OUT" "KNOWN_FAIL g a" 1
assert_contains "count: 表 NEW 1 KNOWN 1" "$OUT" "g | 1 | NEW 1 | KNOWN 1 | UNPARSED 0 | SKIP 0 | "

cfg count2 <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/fail_aa.sh","kind":"generic",$DONE,"known_fail":[{"re":"^a\$","count":2}]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_count2.json" --out "$TMP/out2d"
assert_eq "count: 次數剛好吸收 exit 0" 0 "$RC"

cfg countstr <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/fail_aa.sh","kind":"generic",$DONE,"known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_countstr.json" --out "$TMP/out2e"
assert_eq "count: 字串不限次數 exit 0" 0 "$RC"

cfg countbad <<EOF
{"commands":[{"name":"g","cmd":"true","kind":"generic","known_fail":[{"re":"^a\$","count":"x"}]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_countbad.json" --out "$TMP/out2f"
assert_eq "count: count 型別錯 → 2" 2 "$RC"

# ---------- 2c. 可吸收性是欄位、不是名稱後綴 ----------
cfg suffix <<EOF
{"commands":[{"name":"s","cmd":"bash $FX/suffix_item.sh","kind":"generic",$DONE,"known_fail":["^x"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_suffix.json" --out "$TMP/out2g"
assert_eq "absorbable: generic 項目名恰好以 [build failed] 結尾仍可吸收" 0 "$RC"

# ---------- 3. exit≠0 無可抽取項 ----------
cfg unparsed <<EOF
{"commands":[{"name":"u","cmd":"bash $FX/silent_fail.sh","kind":"generic","known_fail":[".*"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_unparsed.json" --out "$TMP/out3"
assert_eq "unparsed: exit 1" 1 "$RC"
assert_contains "unparsed: UNPARSED_FAIL no_items" "$OUT" "UNPARSED_FAIL u no_items exit=3"
assert_contains "unparsed: 表 UNPARSED 1" "$OUT" "u | 3 | NEW 0 | KNOWN 0 | UNPARSED 1 | SKIP 0 | "
assert_line "unparsed: RESULT FAIL" "$OUT" "RESULT FAIL"
assert_line "unparsed: 摘要歸沒跑完" "$OUT" "FAIL_SUMMARY 測試失敗 0｜沒跑到 0｜沒跑完 1｜環境壞 0"

# ---------- 3a. 環境壞掉不算測試紅 ----------
script env_down.sh <<'SH'
echo "gate-slot: ERROR"
echo "ENV_FAIL docker 沒開"
exit "${1:-2}"
SH
cfg env <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/env_down.sh","kind":"go"},{"name":"n","cmd":"bash $FX/env_down.sh 1","kind":"generic","known_fail":[".*"]},
             {"name":"ok","cmd":"bash $FX/env_down.sh 0"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_env.json" --out "$TMP/out3env"
assert_eq "env: 只有環境壞 → exit 2" 2 "$RC"
assert_line "env: 印原因" "$OUT" "ENV_FAIL g docker 沒開"
assert_not_contains "env: exit 0 的指令不算" "$OUT" "ENV_FAIL ok"
assert_line "env: 摘要" "$OUT" "FAIL_SUMMARY 測試失敗 0｜沒跑到 0｜沒跑完 0｜環境壞 2"
assert_line "env: RESULT ENV" "$OUT" "RESULT ENV"
cfg envmix <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/env_down.sh","kind":"go"},{"name":"a","cmd":"bash $FX/fail_a.sh","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_envmix.json" --out "$TMP/out3mix"
assert_eq "env: 同時有測試紅 → exit 1" 1 "$RC"
assert_line "env: 同時有測試紅 → RESULT FAIL" "$OUT" "RESULT FAIL"
assert_line "env: 混合摘要" "$OUT" "FAIL_SUMMARY 測試失敗 1｜沒跑到 0｜沒跑完 0｜環境壞 1"
script env_after_run.sh <<'SH'
echo "=== RUN   TestA"
echo "ENV_FAIL docker 斷線"
exit 2
SH
cfg envrun <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/env_after_run.sh","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_envrun.json" --out "$TMP/out3run"
assert_eq "env: 測試已開跑才壞 → 仍算紅" 1 "$RC"
script env_real_fail.sh <<'SH'
echo "ENV_FAIL docker 沒開"
printf -- "$1"
exit 1
SH
for real in '--- FAIL: TestReal (0.00s)\nFAIL\tpkg/a\t0.1s\n' 'FAIL\tpkg/a [build failed]\n'; do
  cfg envreal <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/env_real_fail.sh \"\$REAL\"","kind":"go"}]}
EOF
  export REAL="$real"
  vr --repo "$REPO" --config "$TMP/cfg_envreal.json" --out "$TMP/out3real"
  assert_eq "env: 真的紅不被蓋掉（${real}）" 1 "$RC"
  assert_contains "env: 仍列出紅的項目（${real}）" "$OUT" "NEW_FAIL g "
done
unset REAL
cfg envslow <<EOF
{"commands":[{"name":"g","cmd":"echo ENV_FAIL early; sleep 20","kind":"generic","timeout":1}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_envslow.json" --out "$TMP/out3slow"
assert_eq "env: 逾時不算環境壞" 1 "$RC"
assert_contains "env: 逾時照印 killed" "$OUT" "UNPARSED_FAIL g killed"
cfg envsig <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/env_down.sh 137","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_envsig.json" --out "$TMP/out3sig"
assert_eq "env: 被 signal 殺掉（137）不算環境壞" 1 "$RC"

# ---------- 3b. generic fail_pattern ----------
cfg pat <<EOF
{"commands":[{"name":"py","cmd":"bash $FX/py_fail.sh","kind":"generic",$DONE,"fail_pattern":"^(?:FAIL|ERROR): (.*)","known_fail":["^test_one"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_pat.json" --out "$TMP/out3b"
assert_eq "pattern: exit 1" 1 "$RC"
assert_line "pattern: KNOWN test_one" "$OUT" "KNOWN_FAIL py test_one (mod.Case)"
assert_line "pattern: NEW test_two" "$OUT" "NEW_FAIL py test_two (mod.Case)"
assert_not_contains "pattern: 預設 [FAIL] 不再抽" "$OUT" "ignored-by-custom-pattern"

cfg patbad <<EOF
{"commands":[{"name":"py","cmd":"true","kind":"generic","fail_pattern":"^FAIL .*"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_patbad.json" --out "$TMP/out3c"
assert_eq "pattern: 無 capture group → 2" 2 "$RC"

# ---------- 3c. 管線不能遮蔽失敗 ----------
cfg pipe <<EOF
{"commands":[{"name":"p","cmd":"bash $FX/fail_a.sh | cat","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_pipe.json" --out "$TMP/out3d"
assert_eq "pipefail: 管線前段失敗 → exit 1" 1 "$RC"
assert_line "pipefail: NEW_FAIL a" "$OUT" "NEW_FAIL p a"

# ---------- 3d. 吸收需要完成標記 ----------
cfg nodone <<EOF
{"commands":[{"name":"c","cmd":"bash $FX/crash.sh","kind":"generic","known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_nodone.json" --out "$TMP/out3e"
assert_eq "done: 有吸收但未設 done_pattern → exit 1" 1 "$RC"
assert_line "done: UNPARSED_FAIL incomplete" "$OUT" "UNPARSED_FAIL c incomplete"

cfg donemiss <<EOF
{"commands":[{"name":"c","cmd":"bash $FX/crash.sh","kind":"generic",$DONE,"known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_donemiss.json" --out "$TMP/out3f"
assert_eq "done: 設了 done_pattern 但 log 無標記 → exit 1" 1 "$RC"
assert_line "done: UNPARSED_FAIL incomplete（done_pattern 版）" "$OUT" "UNPARSED_FAIL c incomplete"
assert_contains "done: 表 UNPARSED 1" "$OUT" "NEW 0 | KNOWN 1 | UNPARSED 1 | SKIP 0 | "

cfg donebad <<EOF
{"commands":[{"name":"c","cmd":"true","kind":"generic","done_pattern":"("}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_donebad.json" --out "$TMP/out3g"
assert_eq "done: done_pattern regex 壞 → 2" 2 "$RC"

# ---------- 4. go kind ----------
cfg gokind <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_fail.sh","kind":"go","skip_allow":["^TestY\$"],"known_fail":["^TestX\$","^TestX/sub\$","^pkg/a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gokind.json" --out "$TMP/out4"
assert_eq "go: 吸收後 exit 0" 0 "$RC"
assert_line "go: SKIP 行" "$OUT" "SKIP go TestY"
assert_line "go: KNOWN_FAIL TestX" "$OUT" "KNOWN_FAIL go TestX"
assert_line "go: KNOWN_FAIL 子測試" "$OUT" "KNOWN_FAIL go TestX/sub"
assert_line "go: KNOWN_FAIL pkg/a" "$OUT" "KNOWN_FAIL go pkg/a"
assert_contains "go: 表 SKIP 1" "$OUT" "NEW 0 | KNOWN 3 | UNPARSED 0 | SKIP 1 | "
assert_not_contains "go: 有 RUN 輸出不報 NO_VERBOSE" "$OUT" "NO_VERBOSE"

cfg gonew <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_fail_z.sh","kind":"go","known_fail":["^TestX\$","^TestX/sub\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gonew.json" --out "$TMP/out4b"
assert_eq "go: 未吸收的 TestZ／pkg exit 1" 1 "$RC"
assert_line "go: NEW_FAIL TestZ" "$OUT" "NEW_FAIL go TestZ"
assert_line "go: 套件區塊有未吸收失敗 → [package failed]" "$OUT" "NEW_FAIL go pkg/a [package failed]"

cfg gook <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_ok.sh","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gook.json" --out "$TMP/out4c"
assert_eq "go: 全綠 exit 0" 0 "$RC"

cfg gobuild <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_build_fail.sh","kind":"go","known_fail":[".*"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gobuild.json" --out "$TMP/out4d"
assert_eq "go: build failed 永不吸收 exit 1" 1 "$RC"
assert_line "go: NEW_FAIL 保留 build failed 後綴" "$OUT" "NEW_FAIL go pkg/b [build failed]"

cfg gonov <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_noverbose.sh -v","kind":"go","known_fail":["^TestX\$","^pkg/a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gonov.json" --out "$TMP/out4e"
assert_eq "go: 命令字串有 -v 但輸出無 RUN → exit 1" 1 "$RC"
assert_line "go: NO_VERBOSE 行" "$OUT" "NO_VERBOSE go"
assert_contains "go: 表 UNPARSED 計 NO_VERBOSE" "$OUT" "KNOWN 2 | UNPARSED 1 | SKIP 0 | "

cfg gonov0 <<EOF
{"commands":[{"name":"go","cmd":"echo hi","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gonov0.json" --out "$TMP/out4f"
assert_eq "go: 無 RUN 輸出即使 exit 0 也判失敗" 1 "$RC"

cfg gojson <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_json.sh -json","kind":"go","known_fail":[".*"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gojson.json" --out "$TMP/out4g"
assert_eq "go: -json 形狀輸出 → exit 1" 1 "$RC"
assert_line "go: -json 形狀 NO_VERBOSE" "$OUT" "NO_VERBOSE go"
assert_line "go: 無結尾行的殘段（無 RUN）→ [no package result]" "$OUT" "NEW_FAIL go - [no package result]"

cfg gonores <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_noresult.sh","kind":"go","known_fail":[".*"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gonores.json" --out "$TMP/out4h"
assert_eq "go: RUN 無結果行（即使 known_fail 全吸收）→ exit 1" 1 "$RC"
assert_line "go: NEW_FAIL TestNewFatal [no result]" "$OUT" "NEW_FAIL go TestNewFatal [no result]"
assert_line "go: 有結果行的 TestA 仍被吸收" "$OUT" "KNOWN_FAIL go TestA"

cfg gonosum <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_nosummary.sh","kind":"go","known_fail":["^TestA\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gonosum.json" --out "$TMP/out4i"
assert_eq "go: 有吸收但無套件總結行 → exit 1" 1 "$RC"
assert_line "go: UNPARSED_FAIL incomplete" "$OUT" "UNPARSED_FAIL go incomplete"

cfg gotestmain <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_testmain.sh","kind":"go","known_fail":["^ex/b\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gotestmain.json" --out "$TMP/out4j"
assert_eq "go: TestMain 失敗整包沒跑（known_fail 含該 pkg）→ exit 1" 1 "$RC"
assert_line "go: 無失敗測試的套件失敗 → [package failed]" "$OUT" "NEW_FAIL go ex/b [package failed]"

cfg gosame <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_samename.sh","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gosame.json" --out "$TMP/out4k"
assert_eq "go: 兩套件同名測試、b 無結果 → exit 1" 1 "$RC"
assert_line "go: 配對只在套件區塊內" "$OUT" "NEW_FAIL go TestConfig [no result]"

cfg gomixed <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_mixed.sh","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gomixed.json" --out "$TMP/out4l"
assert_eq "go: 混合 -v／非 -v 區塊 → exit 1" 1 "$RC"
assert_line "go: 混合區塊 NO_VERBOSE" "$OUT" "NO_VERBOSE go"

cfg goexempt <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_exempt.sh","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_goexempt.json" --out "$TMP/out4m"
assert_eq "go: no test files／no tests to run 區塊免 RUN → exit 0" 0 "$RC"
assert_not_contains "go: 免 RUN 區塊不報 NO_VERBOSE" "$OUT" "NO_VERBOSE"

cfg gobench <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_bench.sh","kind":"go","known_fail":["^TestA\$","^ex/a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gobench.json" --out "$TMP/out4n"
assert_eq "go: Benchmark 的 RUN 不做 [no result] 配對 → exit 0" 0 "$RC"
assert_not_contains "go: Benchmark 無 [no result]" "$OUT" "BenchmarkB"

cfg goremnant <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_remnant.sh","kind":"go","known_fail":["^TestKnown\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_goremnant.json" --out "$TMP/out4o"
assert_eq "go: ok 區塊後只剩已知失敗的殘段 → exit 1" 1 "$RC"
assert_line "go: 殘段 NEW_FAIL [no package result]" "$OUT" "NEW_FAIL go TestKnown [no package result]"
assert_line "go: 殘段內的已知失敗仍可吸收" "$OUT" "KNOWN_FAIL go TestKnown"

# ---------- 4b. 被殺／SIGPIPE 的指令不吸收 ----------
cfg killed <<EOF
{"commands":[{"name":"k","cmd":"bash $FX/killed.sh; exit \$?","kind":"generic",$DONE,"known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_killed.json" --out "$TMP/out4p"
assert_eq "killed: 子 shell 被 kill -9（exit 137）→ exit 1" 1 "$RC"
assert_line "killed: UNPARSED_FAIL killed" "$OUT" "UNPARSED_FAIL k killed exit=137"
assert_line "killed: 項目不吸收" "$OUT" "NEW_FAIL k a"

cfg killed2 <<EOF
{"commands":[{"name":"k","cmd":"echo '[FAIL] a'; echo '== done =='; kill -9 \$\$","kind":"generic",$DONE,"known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_killed2.json" --out "$TMP/out4q"
assert_eq "killed: 指令 shell 本身被 kill -9（returncode<0）→ exit 1" 1 "$RC"
assert_line "killed: returncode<0 也印 killed" "$OUT" "UNPARSED_FAIL k killed exit=-9"

cfg sigpipe <<EOF
{"commands":[{"name":"p","cmd":"yes '[FAIL] a' | head -n 2","kind":"generic","done_pattern":"^.FAIL","known_fail":["^a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_sigpipe.json" --out "$TMP/out4r"
assert_eq "killed: 管線 SIGPIPE（exit 141）→ exit 1" 1 "$RC"
assert_line "killed: SIGPIPE 印 killed" "$OUT" "UNPARSED_FAIL p killed exit=141"

cfg gotimeout <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_fail.sh; exit 124","kind":"go","known_fail":["^TestX\$","^TestX/sub\$","^pkg/a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gotimeout.json" --out "$TMP/out4s"
assert_eq "go: 完整已知失敗區塊後 exit 124（外部 timeout）→ exit 1" 1 "$RC"
assert_line "go: exit 124 判 killed" "$OUT" "UNPARSED_FAIL go killed exit=124"

cfg gocover <<EOF
{"commands":[{"name":"go","cmd":"bash $FX/go_cover_last.sh","kind":"go","known_fail":["^TestX\$","^pkg/a\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_gocover.json" --out "$TMP/out4t"
assert_eq "go: -cover 無測試檔套件排最後 → 不算殘段 exit 0" 0 "$RC"
assert_not_contains "go: -cover 區塊不報 no package result" "$OUT" "no package result"

# ---------- 5. vue-tsc kind ----------
cfg tsc <<EOF
{"commands":[{"name":"tsc","cmd":"bash $FX/tsc_fail.sh","kind":"vue-tsc",$DONE,"known_fail":["^src/a.ts:error TS2322\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_tsc.json" --out "$TMP/out5"
assert_eq "tsc: exit 1" 1 "$RC"
assert_line "tsc: NEW_FAIL b" "$OUT" "NEW_FAIL tsc src/b.ts:error TS2345"
assert_line "tsc: NEW_FAIL c（訊息內含誘餌）" "$OUT" "NEW_FAIL tsc src/c.ts:error TS2000"
assert_line "tsc: KNOWN_FAIL a" "$OUT" "KNOWN_FAIL tsc src/a.ts:error TS2322"
assert_not_contains "tsc: a 不是 NEW_FAIL" "$OUT" "NEW_FAIL tsc src/a.ts"
assert_not_contains "tsc: 訊息中段誘餌不抽" "$OUT" "TS9999"
assert_line "tsc: 無位置的 error TS 行 unlocated" "$OUT" "NEW_FAIL tsc error TS6053: File 'z.ts' not found. [unlocated]"
assert_line "tsc: 非行首位置格式的 error TS 行 unlocated" "$OUT" "NEW_FAIL tsc note: see y.ts(1,2): error TS8888 [unlocated]"

cfg tsclocated <<EOF
{"commands":[{"name":"tsc","cmd":"bash $FX/tsc_located.sh","kind":"vue-tsc","known_fail":["^src/a.ts:error TS2322\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_tsclocated.json" --out "$TMP/out5c"
assert_eq "tsc: 有吸收且未設 done_pattern → 不要求完成標記 exit 0" 0 "$RC"

cfg tscall <<EOF
{"commands":[{"name":"tsc","cmd":"bash $FX/tsc_fail.sh","kind":"vue-tsc",$DONE,"known_fail":[".*"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_tscall.json" --out "$TMP/out5b"
assert_eq "tsc: known_fail .* 也吸收不了 unlocated → exit 1" 1 "$RC"
assert_line "tsc: unlocated 仍是 NEW_FAIL" "$OUT" "NEW_FAIL tsc error TS6053: File 'z.ts' not found. [unlocated]"
assert_contains "tsc: 位置齊全者都吸收" "$OUT" "KNOWN 3 | UNPARSED 0 | SKIP 0 | "

# ---------- 6. --base MISSING_ENV ----------
cfg envmiss <<EOF
{"commands":[{"name":"ok","cmd":"true","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_envmiss.json" --out "$TMP/out6" --base "$BASE"
assert_line "env: 缺 DSN" "$OUT" "MISSING_ENV FOO_TEST_DSN pkg/foo"
assert_line "env: 缺 URL" "$OUT" "MISSING_ENV BAR_TEST_URL pkg/foo"
assert_line "env: const 寫法的 ADDR" "$OUT" "MISSING_ENV BAZ_TEST_ADDR pkg/foo"
assert_not_contains "env: 非 _DSN/_URL/_ADDR 不報" "$OUT" "FOO_DEBUG"
assert_eq "env: MISSING_ENV 不擋" 0 "$RC"

vr --repo "$REPO/sub" --config "$TMP/cfg_envmiss.json" --out "$TMP/out6d" --base "$BASE"
assert_line "env: --repo 指向子目錄仍掃得到" "$OUT" "MISSING_ENV FOO_TEST_DSN pkg/foo"

cfg envgiven <<EOF
{"commands":[
 {"name":"first","cmd":"true","kind":"generic"},
 {"name":"second","cmd":"true","kind":"generic","env":{"FOO_TEST_DSN":"x","BAZ_TEST_ADDR":"y"}}
]}
EOF
BAR_TEST_URL=set vr --repo "$REPO" --config "$TMP/cfg_envgiven.json" --out "$TMP/out6b" --base "$BASE"
assert_not_contains "env: 任一指令的設定檔 env 都算已提供" "$OUT" "MISSING_ENV FOO_TEST_DSN"
assert_not_contains "env: const 寫法設定檔給了不報" "$OUT" "MISSING_ENV BAZ_TEST_ADDR"
assert_not_contains "env: 當前環境有不報" "$OUT" "MISSING_ENV BAR_TEST_URL"

vr --repo "$REPO" --config "$TMP/cfg_envmiss.json" --out "$TMP/out6c"
assert_not_contains "env: 沒給 --base 不檢查" "$OUT" "MISSING_ENV"

# ---------- 7. 設定檔解析 ----------
mkdir -p "$VERIFY_RUN_CHECKS/foo"
cp "$TMP/cfg_pass.json" "$VERIFY_RUN_CHECKS/foo/verify.json"
vr --repo "$REPO" --out "$TMP/out7a"
assert_eq "key: 主 checkout .foo 去開頭點 → foo 找到設定" 0 "$RC"
vr --repo "$WT" --out "$TMP/out7b"
assert_eq "key: linked worktree 解析成主 checkout 名" 0 "$RC"
assert_line "key: worktree RESULT PASS" "$OUT" "RESULT PASS"
VERIFY_RUN_CHECKS="$TMP/nochecks" vr --repo "$REPO" --out "$TMP/out7c"
assert_eq "config: 設定檔不存在 → 2" 2 "$RC"
vr --repo "$REPO" --key other --out "$TMP/out7d"
assert_eq "key: --key 覆寫（other 無設定）→ 2" 2 "$RC"
printf '{not json' > "$TMP/cfg_broken.json"
vr --repo "$REPO" --config "$TMP/cfg_broken.json" --out "$TMP/out7e"
assert_eq "config: JSON 壞 → 2" 2 "$RC"
cfg badkind <<EOF
{"commands":[{"name":"x","cmd":"true","kind":"nope"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_badkind.json" --out "$TMP/out7f"
assert_eq "config: kind 不合法 → 2" 2 "$RC"
printf '{"commands":[]}' > "$TMP/cfg_empty.json"
vr --repo "$REPO" --config "$TMP/cfg_empty.json" --out "$TMP/out7g"
assert_eq "config: commands 為空 → 2" 2 "$RC"
for bad_name in "a b" "../x" "-x" ""; do
  printf '{"commands":[{"name":"%s","cmd":"true"}]}' "$bad_name" > "$TMP/cfg_badname.json"
  vr --repo "$REPO" --config "$TMP/cfg_badname.json" --out "$TMP/out7h"
  assert_eq "config: 指令名「${bad_name}」不合法 → 2" 2 "$RC"
done
printf '{"commands":[{"name":"unit.v2-x_1","cmd":"true"}]}' > "$TMP/cfg_goodname.json"
vr --repo "$REPO" --config "$TMP/cfg_goodname.json" --out "$TMP/out7i"
assert_eq "config: 指令名 unit.v2-x_1 合法" 0 "$RC"
for dup in '"lint","lint"' '"Lint","lint"'; do
  printf '{"commands":[{"name":%s,"cmd":"true"},{"name":%s,"cmd":"true"}]}' "${dup%%,*}" "${dup#*,}" > "$TMP/cfg_dupname.json"
  vr --repo "$REPO" --config "$TMP/cfg_dupname.json" --out "$TMP/out7j"
  assert_eq "config: 指令名 $dup 重複（不分大小寫，log 檔同名）→ 2" 2 "$RC"
done

# ---------- 7b. 預設 --out ----------
vr --repo "$REPO" --config "$TMP/cfg_pass.json"
LOGPATH="$(printf '%s\n' "$OUT" | sed -n 's/.* | \([^ ]*ok\.log\)$/\1/p')"
assert_contains "out: 預設 mkdtemp 目錄名含 key" "$LOGPATH" "/verify-run-foo-"
assert_eq "out: 預設目錄內有 log" yes "$(exists "$LOGPATH")"
LOGDIR="$(dirname "$LOGPATH")"
case "$LOGDIR" in
  "${TMP_ROOT%/}"/verify-run-* | "$TMP"/*) rm -rf "$LOGDIR" ;;
  *) bad "out: 預設輸出目錄不在 TMPDIR 底下，不刪除：$LOGDIR" ;;
esac

# ---------- 8. --only、cwd、env ----------
cfg two <<EOF
{"commands":[
 {"name":"a","cmd":"true","kind":"generic"},
 {"name":"b","cmd":"bash $FX/fail_a.sh","kind":"generic"}
]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_two.json" --out "$TMP/out8" --only a
assert_eq "only: 只跑 a → exit 0" 0 "$RC"
assert_eq "only: b 沒有 log" no "$(exists "$TMP/out8/b.log")"
assert_contains "only: 表有 a" "$OUT" "a | 0 | "
assert_not_contains "only: 表無 b" "$OUT" "b | 1 | "
vr --repo "$REPO" --config "$TMP/cfg_two.json" --out "$TMP/out8b" --only nope
assert_eq "only: 未知名稱 → 2" 2 "$RC"
vr --repo "$REPO" --config "$TMP/cfg_two.json" --out "$TMP/out8e" --only ""
assert_eq "only: 空字串篩完為空 → 2" 2 "$RC"
vr --repo "$REPO" --config "$TMP/cfg_two.json" --out "$TMP/out8f" --only ","
assert_eq "only: 只有逗號篩完為空 → 2" 2 "$RC"

cfg envrun <<EOF
{"commands":[{"name":"e","cmd":"bash $FX/env_fail.sh","kind":"generic","env":{"X":"value-from-config"}}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_envrun.json" --out "$TMP/out8c"
assert_line "env: 設定檔 env 傳進指令" "$OUT" "NEW_FAIL e value-from-config"

cfg cwdrun <<EOF
{"commands":[{"name":"c","cmd":"bash $FX/cwd_fail.sh","cwd":"sub","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_cwdrun.json" --out "$TMP/out8d"
EXPECT_CWD="$(cd "$REPO/sub" && pwd -P)"
assert_line "cwd: 相對 repo 根" "$OUT" "NEW_FAIL c $EXPECT_CWD"

# ---------- 9. --record／--check-record ----------
export VERIFY_RUN_EVIDENCE="$TMP/evidence"
LEDGER="$VERIFY_RUN_EVIDENCE/foo/verify-run.jsonl"
ledger_rows() { if [ -f "$LEDGER" ]; then wc -l < "$LEDGER" | tr -d ' '; else echo 0; fi; }
ledger_last() {
  python3 -c 'import json,sys; r=json.loads(open(sys.argv[1]).read().splitlines()[-1]); print(" ".join([r["tree"], r["head"], r["branch"], r["config"], str(bool(r["time"])), r["config_sha256"]]))' "$LEDGER"
}
WT_TREE="$(git -C "$WT" rev-parse 'HEAD^{tree}')"
WT_HEAD="$(git -C "$WT" rev-parse HEAD)"
CFG_ABS="$(cd "$VERIFY_RUN_CHECKS/foo" && pwd -P)/verify.json"
checks_with() { mkdir -p "$TMP/$1/foo"; cat > "$TMP/$1/foo/verify.json"; }

vr --repo "$WT" --out "$TMP/out9a" --record
assert_eq "record: PASS 乾淨 → exit 0" 0 "$RC"
assert_line "record: 印 RECORDED <tree>" "$OUT" "RECORDED $WT_TREE"
assert_eq "record: 帳本一列" 1 "$(ledger_rows)"
LAST="$(ledger_last)"
assert_contains "record: tree 正確" "$LAST" "$WT_TREE $WT_HEAD wt/x "
assert_contains "record: config 是絕對路徑" "$LAST" " $CFG_ABS True"
CFG_SHA="$(shasum -a 256 "$CFG_ABS" | cut -d" " -f1)"
assert_contains "record: config_sha256 是設定檔內容雜湊" "$LAST" "True $CFG_SHA"

vr --repo "$WT" --config "$TMP/cfg_pass.json" --out "$TMP/out9b"
assert_eq "record: 沒帶 --record 不寫" 1 "$(ledger_rows)"
assert_not_contains "record: 沒帶 --record 不印 RECORDED" "$OUT" "RECORDED"

printf 'dirty\n' > "$WT/untracked.txt"
vr --repo "$WT" --out "$TMP/out9c" --record
assert_eq "record: 跑之前有未 commit 檔 → exit 照判定 0" 0 "$RC"
assert_contains "record: 跑之前有未 commit 檔 → NOT_RECORDED" "$OUT" "NOT_RECORDED"
assert_eq "record: 跑之前有未 commit 檔 → 不寫" 1 "$(ledger_rows)"
rm "$WT/untracked.txt"

checks_with checks_fail <<EOF
{"commands":[{"name":"f","cmd":"bash $FX/fail_a.sh","kind":"generic"}]}
EOF
VERIFY_RUN_CHECKS="$TMP/checks_fail" vr --repo "$WT" --out "$TMP/out9d" --record
assert_eq "record: FAIL → exit 1" 1 "$RC"
assert_contains "record: FAIL → NOT_RECORDED" "$OUT" "NOT_RECORDED"
assert_eq "record: FAIL → 不寫" 1 "$(ledger_rows)"

checks_with checks_untracked <<EOF
{"commands":[{"name":"d","cmd":"printf x > made-by-check.txt"}]}
EOF
VERIFY_RUN_CHECKS="$TMP/checks_untracked" vr --repo "$WT" --out "$TMP/out9e" --record
assert_line "record: 指令產生未追蹤檔仍記錄跑之前的 tree" "$OUT" "RECORDED $WT_TREE"
assert_eq "record: 指令產生未追蹤檔 → 帳本兩列" 2 "$(ledger_rows)"
rm "$WT/made-by-check.txt"

checks_with checks_tracked <<EOF
{"commands":[{"name":"t","cmd":"printf changed >> sub/f"}]}
EOF
VERIFY_RUN_CHECKS="$TMP/checks_tracked" vr --repo "$WT" --out "$TMP/out9i" --record
assert_eq "record: 跑中改已追蹤檔 → exit 照判定 0" 0 "$RC"
assert_contains "record: 跑中改已追蹤檔 → NOT_RECORDED" "$OUT" "NOT_RECORDED"
assert_eq "record: 跑中改已追蹤檔 → 不寫" 2 "$(ledger_rows)"
git -C "$WT" show HEAD:sub/f > "$WT/sub/f"

for hide in --assume-unchanged --skip-worktree; do
  git -C "$WT" update-index "$hide" sub/f
  printf 'hidden\n' >> "$WT/sub/f"
  vr --repo "$WT" --out "$TMP/out9k" --record
  assert_contains "record: ${hide} 藏起來的改動 → NOT_RECORDED" "$OUT" "NOT_RECORDED"
  git -C "$WT" update-index "--no-${hide#--}" sub/f
  git -C "$WT" show HEAD:sub/f > "$WT/sub/f"
done
assert_eq "record: 藏起來的改動 → 不寫" 2 "$(ledger_rows)"

for extra in "--only ok" "--config $TMP/cfg_pass.json" "--key foo"; do
  # shellcheck disable=SC2086
  vr --repo "$WT" --out "$TMP/out9g" --record $extra
  assert_eq "record: 與 ${extra%% *} 併用 → 2" 2 "$RC"
done
assert_eq "record: 併用被拒 → 不寫" 2 "$(ledger_rows)"

vr --check-record --repo "$REPO" --ref wt/x
assert_line "check-record: 預設受保護分支清單" "$OUT" "PROTECTED main,master,dev"
checks_with checks_develop <<EOF
{"protected_branches":["develop"],"commands":[{"name":"ok","cmd":"true"}]}
EOF
VERIFY_RUN_CHECKS="$TMP/checks_develop" vr --check-record --repo "$REPO" --ref wt/x
assert_line "check-record: protected_branches 可配置" "$OUT" "PROTECTED develop"
checks_with checks_badprot <<EOF
{"protected_branches":"dev","commands":[{"name":"ok","cmd":"true"}]}
EOF
VERIFY_RUN_CHECKS="$TMP/checks_badprot" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: protected_branches 不是字串清單 → 2" 2 "$RC"

vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 有相符 tree → 0" 0 "$RC"
vr --check-record --repo "$WT" --ref "$WT_HEAD"
assert_eq "check-record: ref 可給 hash → 0" 0 "$RC"
vr --check-record --repo "$REPO" --ref refs/heads/wt/x
assert_eq "check-record: ref 可給完整 refname → 0" 0 "$RC"
printf 'more\n' > "$WT/more.txt"
git -C "$WT" add more.txt >/dev/null 2>&1
git -C "$WT" commit -q -m more >/dev/null 2>&1
vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 之後又 commit、tree 不符 → 1" 1 "$RC"
VERIFY_RUN_EVIDENCE="$TMP/noevidence" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 沒有帳本 → 1" 1 "$RC"
VERIFY_RUN_CHECKS="$TMP/nochecks" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 沒有設定檔 → 3" 3 "$RC"
vr --check-record --repo "$REPO" --ref no-such-branch
assert_eq "check-record: ref 解析失敗 → 2" 2 "$RC"
vr --check-record --repo "$REPO"
assert_eq "check-record: 缺 --ref → 2" 2 "$RC"
vr --repo "$REPO" --ref wt/x --out "$TMP/out9f"
assert_eq "check-record: --ref 不搭 --check-record → 2" 2 "$RC"
vr --check-record --record --repo "$REPO" --ref wt/x
assert_eq "check-record: 與 --record 併用 → 2" 2 "$RC"

cfg marker <<EOF
{"commands":[{"name":"m","cmd":"touch $TMP/marker-ran"}]}
EOF
vr --check-record --repo "$REPO" --ref wt/x --config "$TMP/cfg_marker.json"
assert_eq "check-record: 不跑任何指令" no "$(exists "$TMP/marker-ran")"

mkdir -p "$TMP/badledger/foo"
printf 'not json\n' > "$TMP/badledger/foo/verify-run.jsonl"
VERIFY_RUN_EVIDENCE="$TMP/badledger" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 帳本壞列 → 2" 2 "$RC"

cp "$VERIFY_RUN_CHECKS/foo/verify.json" "$TMP/alt.json"
checks_with checks_alt < "$TMP/alt.json"
VERIFY_RUN_EVIDENCE="$TMP/ev_alt" VERIFY_RUN_CHECKS="$TMP/checks_alt" vr --repo "$WT" --out "$TMP/out9j" --record
assert_contains "check-record: 另一份設定檔產生紀錄" "$OUT" "RECORDED "
VERIFY_RUN_EVIDENCE="$TMP/ev_alt" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 紀錄的設定檔路徑與目前解析的不同 → 1" 1 "$RC"
VERIFY_RUN_EVIDENCE="$TMP/ev_alt" VERIFY_RUN_CHECKS="$TMP/checks_alt" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 同一份設定檔 → 0" 0 "$RC"
printf '{"commands":[{"name":"ok","cmd":"true"},{"name":"strict","cmd":"true"}]}' > "$TMP/checks_alt/foo/verify.json"
VERIFY_RUN_EVIDENCE="$TMP/ev_alt" VERIFY_RUN_CHECKS="$TMP/checks_alt" vr --check-record --repo "$REPO" --ref wt/x
assert_eq "check-record: 設定檔改嚴後舊紀錄 → 1" 1 "$RC"

ROWS_BEFORE="$(ledger_rows)"
checks_with checks_commit <<EOF
{"commands":[{"name":"c","cmd":"git commit -q --allow-empty -m moved"}]}
EOF
VERIFY_RUN_CHECKS="$TMP/checks_commit" vr --repo "$WT" --out "$TMP/out9h" --record
assert_eq "record: 跑的途中 HEAD 變動 → exit 照判定 0" 0 "$RC"
assert_contains "record: 跑的途中 HEAD 變動 → NOT_RECORDED" "$OUT" "NOT_RECORDED"
assert_eq "record: 跑的途中 HEAD 變動 → 不寫" "$ROWS_BEFORE" "$(ledger_rows)"

checks_with checks_reuse <<EOF
{"commands":[{"name":"m","cmd":"touch $TMP/reuse-ran"}]}
EOF
REUSE_LEDGER="$TMP/ev_reuse/foo/verify-run.jsonl"
reuse_rows() { if [ -f "$REUSE_LEDGER" ]; then wc -l < "$REUSE_LEDGER" | tr -d ' '; else echo 0; fi; }
reuse_vr() { VERIFY_RUN_EVIDENCE="$TMP/ev_reuse" VERIFY_RUN_CHECKS="$TMP/checks_reuse" vr --repo "$WT" "$@"; }
REUSE_TREE="$(git -C "$WT" rev-parse 'HEAD^{tree}')"
reuse_vr --out "$TMP/out9r1" --record
assert_line "reuse: 第一次照跑並記錄" "$OUT" "RECORDED $REUSE_TREE"
rm -f "$TMP/reuse-ran"
reuse_vr --out "$TMP/out9r2" --record
assert_eq "reuse: 同 tree 同設定 → exit 0" 0 "$RC"
assert_contains "reuse: 印 REUSED <tree> 與命中紀錄的 head" "$OUT" "REUSED $REUSE_TREE head=$(git -C "$WT" rev-parse HEAD) time="
assert_line "reuse: 印 RESULT PASS" "$OUT" "RESULT PASS"
assert_eq "reuse: 不跑任何指令" no "$(exists "$TMP/reuse-ran")"
assert_eq "reuse: 不建輸出目錄" no "$(exists "$TMP/out9r2")"
assert_eq "reuse: 不寫帳本" 1 "$(reuse_rows)"
cp "$VR" "$TMP/vr-variant"; printf '\n# variant\n' >> "$TMP/vr-variant"
OUT="$(VERIFY_RUN_EVIDENCE="$TMP/ev_reuse" VERIFY_RUN_CHECKS="$TMP/checks_reuse" python3 "$TMP/vr-variant" --repo "$WT" --out "$TMP/out9rv" --record 2>&1)"
assert_not_contains "reuse: verify-run 改版後舊紀錄不沿用" "$OUT" "REUSED"
assert_eq "reuse: verify-run 改版後照跑" yes "$(exists "$TMP/reuse-ran")"
rm -f "$TMP/reuse-ran"
reuse_vr --out "$TMP/out9r3"
assert_not_contains "reuse: 沒帶 --record 照跑" "$OUT" "REUSED"
assert_eq "reuse: 沒帶 --record 有跑指令" yes "$(exists "$TMP/reuse-ran")"
rm -f "$TMP/reuse-ran"
reuse_vr --out "$TMP/out9r4" --record --fresh
assert_line "reuse: --fresh 照跑並記錄" "$OUT" "RECORDED $REUSE_TREE"
assert_eq "reuse: --fresh 有跑指令" yes "$(exists "$TMP/reuse-ran")"
assert_eq "reuse: --fresh 寫帳本" 3 "$(reuse_rows)"
rm -f "$TMP/reuse-ran"
printf 'dirty\n' > "$WT/reuse-dirty.txt"
reuse_vr --out "$TMP/out9r5" --record
assert_not_contains "reuse: 有未 commit 檔不沿用" "$OUT" "REUSED"
assert_eq "reuse: 有未 commit 檔照跑" yes "$(exists "$TMP/reuse-ran")"
rm -f "$WT/reuse-dirty.txt" "$TMP/reuse-ran"
git -C "$WT" update-index --assume-unchanged sub/f
reuse_vr --out "$TMP/out9r6" --record
assert_not_contains "reuse: assume-unchanged 不沿用" "$OUT" "REUSED"
git -C "$WT" update-index --no-assume-unchanged sub/f
rm -f "$TMP/reuse-ran"
printf '{"commands":[{"name":"m","cmd":"touch %s/reuse-ran"},{"name":"n","cmd":"true"}]}' "$TMP" > "$TMP/checks_reuse/foo/verify.json"
reuse_vr --out "$TMP/out9r7" --record
assert_not_contains "reuse: 設定檔改過不沿用" "$OUT" "REUSED"
assert_line "reuse: 設定檔改過照跑並記錄" "$OUT" "RECORDED $REUSE_TREE"
rm -f "$TMP/reuse-ran"
git -C "$WT" commit -q --allow-empty -m reuse-next >/dev/null 2>&1
printf 'next\n' > "$WT/reuse-next.txt"; git -C "$WT" add reuse-next.txt >/dev/null 2>&1; git -C "$WT" commit -q -m reuse-next2 >/dev/null 2>&1
reuse_vr --out "$TMP/out9r8" --record
assert_not_contains "reuse: tree 變了不沿用" "$OUT" "REUSED"
assert_eq "reuse: tree 變了照跑" yes "$(exists "$TMP/reuse-ran")"
reuse_vr --out "$TMP/out9r9" --fresh
assert_eq "reuse: --fresh 不搭 --record → 2" 2 "$RC"
assert_contains "reuse: --fresh 不搭 --record 的原因" "$OUT" "--fresh is only valid with --record"
printf 'not json\n' >> "$REUSE_LEDGER"
reuse_vr --out "$TMP/out9r10" --record
assert_eq "reuse: 帳本壞列 → 2" 2 "$RC"
assert_contains "reuse: 帳本壞列提示 --fresh" "$OUT" "--record --fresh"
reuse_vr --out "$TMP/out9r11" --record --fresh
assert_eq "reuse: 帳本壞列時 --fresh 照跑" 0 "$RC"

# ---------- 11. go SKIP 阻擋與 skip_allow ----------
script go_skip.sh <<'SH'
echo "=== RUN   TestA"
echo "--- PASS: TestA (0.00s)"
echo "=== RUN   TestSkippy"
echo "--- SKIP: TestSkippy (0.00s)"
printf 'ok  \tpkg/a\t0.010s\n'
SH
script generic_skip.sh <<'SH'
echo "--- SKIP: TestSkippy (0.00s)"
echo "5 passed, 1 skipped"
SH

cfg skipgo <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/go_skip.sh","kind":"go"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_skipgo.json" --out "$TMP/out11a"
assert_eq "skip: go SKIP 無 allow → exit 1" 1 "$RC"
assert_line "skip: SKIP_FAIL 行" "$OUT" "SKIP_FAIL g TestSkippy"
assert_line "skip: SKIP_FAIL_TOTAL 摘要" "$OUT" "SKIP_FAIL_TOTAL 1"
assert_line "skip: 摘要歸沒跑到" "$OUT" "FAIL_SUMMARY 測試失敗 0｜沒跑到 1｜沒跑完 0｜環境壞 0"
assert_line "skip: RESULT FAIL" "$OUT" "RESULT FAIL"
assert_contains "skip: 結果表欄位格式不變" "$OUT" "g | 0 | NEW 0 | KNOWN 0 | UNPARSED 0 | SKIP 0 | $TMP/out11a/g.log"

cfg skipgo_allow <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/go_skip.sh","kind":"go","skip_allow":["^TestSkip"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_skipgo_allow.json" --out "$TMP/out11b"
assert_eq "skip: 命中 skip_allow → exit 0" 0 "$RC"
assert_line "skip: 命中者印 SKIP" "$OUT" "SKIP g TestSkippy"
assert_line "skip: 命中 allow → RESULT PASS" "$OUT" "RESULT PASS"
assert_not_contains "skip: 命中 allow 不印 SKIP_FAIL" "$OUT" "SKIP_FAIL"
assert_contains "skip: 命中 allow 表 SKIP 1" "$OUT" "g | 0 | NEW 0 | KNOWN 0 | UNPARSED 0 | SKIP 1 | "

cfg skipgo_miss <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/go_skip.sh","kind":"go","skip_allow":["^Other\$"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_skipgo_miss.json" --out "$TMP/out11c"
assert_eq "skip: allow 未命中 → exit 1" 1 "$RC"
assert_line "skip: allow 未命中仍 SKIP_FAIL" "$OUT" "SKIP_FAIL g TestSkippy"

cfg skipgeneric <<EOF
{"commands":[{"name":"x","cmd":"bash $FX/generic_skip.sh","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_skipgeneric.json" --out "$TMP/out11d"
assert_eq "skip: generic 輸出含 SKIP 行 → 行為不變 exit 0" 0 "$RC"
assert_line "skip: generic RESULT PASS" "$OUT" "RESULT PASS"
assert_not_contains "skip: generic 無 SKIP_FAIL" "$OUT" "SKIP_FAIL"
assert_not_contains "skip: generic 不印 SKIP 行" "$OUT" "SKIP x"

for bad in '"^x"' '[1]' '["("]' '[""]' '[".*"]' '["^"]' '["x*"]' '[".+"]' '["."]' '["^Test"]' '["Test"]'; do
  cfg skipbad <<EOF
{"commands":[{"name":"g","cmd":"true","kind":"go","skip_allow":$bad}]}
EOF
  vr --repo "$REPO" --config "$TMP/cfg_skipbad.json" --out "$TMP/out11e"
  assert_eq "skip: skip_allow=$bad → exit 2" 2 "$RC"
done
for good in '"^TestY$"' '"^TestFoo/case_a$"'; do
  cfg skipgood <<EOF
{"commands":[{"name":"g","cmd":"bash $FX/go_ok.sh","kind":"go","skip_allow":[$good]}]}
EOF
  vr --repo "$REPO" --config "$TMP/cfg_skipgood.json" --out "$TMP/out11g"
  assert_eq "skip: skip_allow=$good 具體名稱 → 接受 exit 0" 0 "$RC"
done
cfg skipgenericcfg <<EOF
{"commands":[{"name":"g","cmd":"true","kind":"generic","skip_allow":["^x"]}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_skipgenericcfg.json" --out "$TMP/out11f"
assert_eq "skip: generic 設 skip_allow → exit 2" 2 "$RC"

script go_plain_ok.sh <<'SH'
printf 'ok  \tpkg/a\t0.010s\n'
SH
for probe in 'true|1' 'true,"allow_no_tests":false|1' 'true,"allow_no_tests":true|0' "bash $FX/go_plain_ok.sh,\"allow_no_tests\":true|1"; do
  cmd=${probe%%|*}; field=""
  case "$cmd" in *,*) field=",${cmd#*,}"; cmd=${cmd%%,*} ;; esac
  cfg notests <<EOF
{"commands":[{"name":"g","cmd":"$cmd","kind":"go"$field}]}
EOF
  vr --repo "$REPO" --config "$TMP/cfg_notests.json" --out "$TMP/out11h"
  assert_eq "no tests: $cmd $field → exit ${probe##*|}" "${probe##*|}" "$RC"
done
checks_with checks_notests <<EOF
{"commands":[{"name":"g","cmd":"true","kind":"go","allow_no_tests":true}]}
EOF
OUT="$(VERIFY_RUN_EVIDENCE="$TMP/ev_notests" VERIFY_RUN_CHECKS="$TMP/checks_notests" python3 "$VR" --repo "$WT" --out "$TMP/out11j" --record 2>&1)"
RC=$?
assert_eq "no tests: allow_no_tests 的設定不可 --record → exit 2" 2 "$RC"
assert_contains "no tests: --record 拒絕原因" "$OUT" "--record refuses a config with allow_no_tests"
for bad in '"kind":"generic","allow_no_tests":true' '"kind":"go","allow_no_tests":"yes"'; do
  cfg notestsbad <<EOF
{"commands":[{"name":"g","cmd":"true",$bad}]}
EOF
  vr --repo "$REPO" --config "$TMP/cfg_notestsbad.json" --out "$TMP/out11i"
  assert_eq "no tests: $bad → exit 2" 2 "$RC"
done

# ---------- 12. 逐指令 timeout ----------
script slow.sh <<'SH'
sleep 300 &
echo $! > "$1"
wait
SH
rm -f "$TMP/slow.pid"
cfg slow <<EOF
{"commands":[{"name":"slow","cmd":"bash $FX/slow.sh $TMP/slow.pid","kind":"generic","timeout":1}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_slow.json" --out "$TMP/out12a"
assert_eq "timeout: 逾時 → exit 1" 1 "$RC"
assert_contains "timeout: UNPARSED_FAIL killed 含秒數" "$OUT" "UNPARSED_FAIL slow killed exit=-9 timeout=1s"
assert_line "timeout: RESULT FAIL" "$OUT" "RESULT FAIL"
GRANDCHILD="$(cat "$TMP/slow.pid" 2>/dev/null)"
for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$GRANDCHILD" 2>/dev/null || break; sleep 0.3; done
if kill -0 "$GRANDCHILD" 2>/dev/null; then bad "timeout: 背景孫行程應已被殺 (pid=$GRANDCHILD)"; kill -9 "$GRANDCHILD" 2>/dev/null; else ok "timeout: 背景孫行程已被殺"; fi

for bad in 0 -5 true '"5"' 1.5; do
  cfg tobad <<EOF
{"commands":[{"name":"t","cmd":"true","timeout":$bad}]}
EOF
  vr --repo "$REPO" --config "$TMP/cfg_tobad.json" --out "$TMP/out12b"
  assert_eq "timeout: timeout=$bad → exit 2" 2 "$RC"
done
cfg tofast <<EOF
{"commands":[{"name":"t","cmd":"true","timeout":5}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_tofast.json" --out "$TMP/out12c"
assert_eq "timeout: 未逾時的指令照常通過" 0 "$RC"

script bg_exit.sh <<'SH'
sleep 300 &
echo $! > "$1"
exit 0
SH
rm -f "$TMP/bg.pid"
cfg bgexit <<EOF
{"commands":[{"name":"bg","cmd":"bash $FX/bg_exit.sh $TMP/bg.pid","kind":"generic"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_bgexit.json" --out "$TMP/out12d"
assert_eq "group: 指令正常結束 → exit 0" 0 "$RC"
BGPID="$(cat "$TMP/bg.pid" 2>/dev/null)"
for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$BGPID" 2>/dev/null || break; sleep 0.3; done
if kill -0 "$BGPID" 2>/dev/null; then bad "group: 指令正常結束後留下的背景行程應被殺 (pid=$BGPID)"; kill -9 "$BGPID" 2>/dev/null; else ok "group: 指令正常結束後留下的背景行程已被殺"; fi

# ---------- 13. --baseline-ref ----------
BR="$TMP/br"
mkdir -p "$BR"
git -C "$BR" init -q
git -C "$BR" config user.email t@example.com
git -C "$BR" config user.name t
BASEDIRS_BEFORE="$(ls -d "${TMP_ROOT%/}"/verify-run-base-* 2>/dev/null)"
br_commit() {
  cat > "$BR/t.sh"
  printf '%s\n' "$1" > "$BR/marker"
  git -C "$BR" add t.sh marker
  git -C "$BR" commit -q --allow-empty-message -m "$1" >/dev/null 2>&1
  git -C "$BR" tag "$1"
}
br_commit v_a <<'SH'
echo "[FAIL] a"
echo "== done =="
exit 1
SH
br_commit v_aaab <<'SH'
echo "[FAIL] a"
echo "[FAIL] a"
echo "[FAIL] a"
echo "[FAIL] b"
echo "== done =="
exit 1
SH
br_commit v_green <<'SH'
echo fine
SH
br_commit v_boom <<'SH'
echo boom
exit 3
SH
br_commit v_noend <<'SH'
echo "[FAIL] a"
exit 1
SH
br_commit v_killed <<'SH'
echo "[FAIL] a"
echo "== done =="
kill -9 $$
SH
br_commit v_build <<'SH'
echo "=== RUN   TestOther"
echo "--- PASS: TestOther (0.00s)"
printf 'FAIL\tpkg/b [build failed]\n'
exit 1
SH
br_commit v_noresult <<'SH'
echo "=== RUN   TestA"
echo "=== RUN   TestNewFatal"
printf 'FAIL\tpkg/a\t0.100s\n'
exit 1
SH
br_commit v_unloc <<'SH'
echo "error TS6053: File 'z.ts' not found."
exit 2
SH
for pair in v_a:v_a2 v_build:v_build2 v_noresult:v_noresult2 v_unloc:v_unloc2; do
  git -C "$BR" show "${pair%%:*}:t.sh" | br_commit "${pair##*:}"
  if [ "${pair##*:}" = v_a2 ]; then
    git -C "$BR" commit -q --allow-empty -m same_tree >/dev/null 2>&1
    git -C "$BR" tag v_a2e
  fi
done
mkdir -p "$BR/sub"
git -C "$BR" show v_a:t.sh > "$BR/sub/t.sh"
printf 'v_sub\n' > "$BR/marker"
git -C "$BR" add sub marker
git -C "$BR" commit -q -m v_sub >/dev/null 2>&1
git -C "$BR" tag v_sub
git -C "$BR" worktree prune
worktrees() { git -C "$BR" worktree list | sed 's/ .*//' | sort | tr '\n' ' '; }
at() { git -C "$BR" checkout -q "$1" >/dev/null 2>&1; }

cfg brgen <<EOF
{"commands":[{"name":"br","cmd":"bash t.sh","cwd":".","kind":"generic",$DONE}]}
EOF
WT_BEFORE="$(worktrees)"

at v_aaab
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13a" --baseline-ref v_a
assert_eq "baseline: head 新增紅 → exit 1" 1 "$RC"
assert_count "baseline: 多重集合扣減 base 的一次 a → KNOWN 1" "$OUT" "KNOWN_FAIL br a" 1
assert_count "baseline: head 3 次 a 扣 1 → NEW 2" "$OUT" "NEW_FAIL br a" 2
assert_line "baseline: base 沒有的 b → NEW" "$OUT" "NEW_FAIL br b"
assert_line "baseline: RESULT FAIL" "$OUT" "RESULT FAIL"
assert_line "baseline: 結果前印 BASELINE <commit> <ref>" "$OUT" "BASELINE $(git -C "$BR" rev-parse v_a^{commit}) v_a"
assert_eq "baseline: 成功路徑後 worktree 清單不變" "$WT_BEFORE" "$(worktrees)"
assert_eq "baseline: base log 在獨立子目錄" yes "$(exists "$TMP/out13a/baseline/br.log")"
assert_contains "baseline: head log 未被 base 覆蓋" "$(cat "$TMP/out13a/br.log")" "[FAIL] b"
assert_not_contains "baseline: base log 是 base 的輸出" "$(cat "$TMP/out13a/baseline/br.log")" "[FAIL] b"

at v_a
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13b" --baseline-ref v_a2
assert_eq "baseline: base 已紅且 head 相同 → exit 0" 0 "$RC"
assert_line "baseline: base 已紅 → KNOWN_FAIL" "$OUT" "KNOWN_FAIL br a"
assert_line "baseline: RESULT PASS" "$OUT" "RESULT PASS"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13b2"
assert_eq "baseline: 對照組不帶 --baseline-ref → exit 1" 1 "$RC"
assert_not_contains "baseline: 沒帶 --baseline-ref 不印 BASELINE 行" "$OUT" "BASELINE"

at v_noend
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13c" --baseline-ref v_a
assert_eq "baseline: head 缺完成標記不被吸收 → exit 1" 1 "$RC"
assert_line "baseline: head INCOMPLETE" "$OUT" "UNPARSED_FAIL br incomplete"

at v_killed
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13d" --baseline-ref v_a
assert_eq "baseline: head 被殺不被吸收 → exit 1" 1 "$RC"
assert_contains "baseline: head KILLED" "$OUT" "UNPARSED_FAIL br killed"
assert_not_contains "baseline: head 被殺不印 KNOWN_FAIL" "$OUT" "KNOWN_FAIL"

at v_a
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13e" --baseline-ref v_boom
assert_eq "baseline: base 跑不出失敗項 → exit 1" 1 "$RC"
assert_contains "baseline: base UNPARSED 帶原因" "$OUT" "UNPARSED_FAIL br baseline no_items exit=3"
assert_not_contains "baseline: base UNPARSED 時不吸收" "$OUT" "KNOWN_FAIL"
cfg brenv <<EOF
{"commands":[{"name":"br","cmd":"bash $FX/env_down.sh","kind":"generic",$DONE}]}
EOF
vr --repo "$BR" --config "$TMP/cfg_brenv.json" --baseline-ref v_boom --out "$TMP/outbrenv"
assert_eq "baseline: 兩邊都環境壞 → exit 2" 2 "$RC"
assert_line "baseline: 兩邊都環境壞的摘要" "$OUT" "FAIL_SUMMARY 測試失敗 0｜沒跑到 0｜沒跑完 0｜環境壞 2"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13f" --baseline-ref v_noend
assert_contains "baseline: base 缺完成標記 → 原因 incomplete" "$OUT" "UNPARSED_FAIL br baseline incomplete"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13g" --baseline-ref v_killed
assert_contains "baseline: base 被殺 → 原因 killed" "$OUT" "UNPARSED_FAIL br baseline killed"
assert_eq "baseline: 失敗路徑後 worktree 清單不變" "$WT_BEFORE" "$(worktrees)"

at v_green
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13h" --baseline-ref v_a
assert_eq "baseline: head 綠 → exit 0" 0 "$RC"

cfg brgo <<EOF
{"commands":[{"name":"br","cmd":"bash t.sh","cwd":".","kind":"go"}]}
EOF
at v_build
vr --repo "$BR" --config "$TMP/cfg_brgo.json" --out "$TMP/out13i" --baseline-ref v_build2
assert_eq "baseline: base 與 head 都有 [build failed] → exit 1" 1 "$RC"
assert_line "baseline: [build failed] 仍 NEW" "$OUT" "NEW_FAIL br pkg/b [build failed]"
assert_line "baseline: [build failed] RESULT FAIL" "$OUT" "RESULT FAIL"

at v_noresult
vr --repo "$BR" --config "$TMP/cfg_brgo.json" --out "$TMP/out13i2" --baseline-ref v_noresult2
assert_eq "baseline: base 與 head 都有 [no result] → exit 1" 1 "$RC"
assert_contains "baseline: [no result] 仍 NEW" "$OUT" "NEW_FAIL br TestA [no result]"

cfg brtsc <<EOF
{"commands":[{"name":"br","cmd":"bash t.sh","cwd":".","kind":"vue-tsc"}]}
EOF
at v_unloc
vr --repo "$BR" --config "$TMP/cfg_brtsc.json" --out "$TMP/out13j" --baseline-ref v_unloc2
assert_eq "baseline: base 與 head 都有 [unlocated] → exit 1" 1 "$RC"
assert_contains "baseline: [unlocated] 仍 NEW" "$OUT" "[unlocated]"
assert_line "baseline: [unlocated] RESULT FAIL" "$OUT" "RESULT FAIL"

at v_a
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13k" --baseline-ref v_a2 --base v_a2
assert_eq "baseline: 與 --base 並存 → exit 0" 0 "$RC"

vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13l" --baseline-ref=-x
assert_eq "baseline: --baseline-ref -x → exit 2" 2 "$RC"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13m" --baseline-ref no_such_ref
assert_eq "baseline: 解析不了的 ref → exit 2" 2 "$RC"
assert_eq "baseline: ref 錯誤後 worktree 清單不變" "$WT_BEFORE" "$(worktrees)"
vr --repo "$BR" --baseline-ref v_a --record
assert_eq "baseline: --record 搭 --baseline-ref → exit 2" 2 "$RC"
vr --repo "$BR" --check-record --ref v_a --baseline-ref v_a
assert_eq "baseline: --check-record 搭 --baseline-ref → exit 2" 2 "$RC"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13m2" --baseline-ref ""
assert_eq "baseline: --baseline-ref 空字串 → exit 2" 2 "$RC"
at v_a2
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13m3" --baseline-ref HEAD
assert_eq "baseline: base 的 tree 等於 HEAD tree（HEAD）→ exit 2" 2 "$RC"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13m4" --baseline-ref v_a2e
assert_eq "baseline: 不同 commit 同 tree → exit 2" 2 "$RC"
assert_eq "baseline: 同 tree 拒絕後 worktree 清單不變" "$WT_BEFORE" "$(worktrees)"

cfg brsub <<EOF
{"commands":[{"name":"br","cmd":"bash t.sh","cwd":"sub","kind":"generic",$DONE}]}
EOF
at v_sub
vr --repo "$BR" --config "$TMP/cfg_brsub.json" --out "$TMP/out13m6" --baseline-ref v_a2
assert_eq "baseline: base 沒有 cwd → exit 1" 1 "$RC"
assert_contains "baseline: cwd 不存在 → 原因 cwd_missing、無 exit／log" "$OUT" "UNPARSED_FAIL br baseline cwd_missing exit=- log=-"

script slow_pid.sh <<'SH'
sleep 300 &
echo $! > "$1"
wait
SH
cfg brslow <<EOF
{"commands":[{"name":"br","cmd":"bash $FX/slow_pid.sh $TMP/sig.pid","cwd":".","kind":"generic"}]}
EOF
interrupt_run() {
python3 - "$VR" "$BR" "$TMP/cfg_brslow.json" "$2" "$1" <<'PY'
import os, signal, subprocess, sys, time
vr, repo, config, out, name = sys.argv[1:6]
sig = getattr(signal, name)
def reset():
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_DFL)
proc = subprocess.Popen([vr, "--repo", repo, "--config", config, "--out", out, "--baseline-ref", "v_a2"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=reset)
deadline = time.time() + 20
while time.time() < deadline:
    if os.path.exists(os.path.join(out, "baseline", "br.log")):
        break
    time.sleep(0.1)
time.sleep(0.5)
proc.send_signal(sig)
try:
    print(proc.wait(timeout=30))
except subprocess.TimeoutExpired:
    proc.kill()
    print("hung")
PY
}
at v_a
for sigcase in SIGINT:-2 SIGTERM:143 SIGHUP:129; do
  SIGNAME="${sigcase%%:*}"
  rm -f "$TMP/sig.pid"
  INTERRUPT_RC="$(interrupt_run "$SIGNAME" "$TMP/out13n_$SIGNAME")"
  assert_eq "baseline: $SIGNAME 後 worktree 清單不變" "$WT_BEFORE" "$(worktrees)"
  assert_eq "baseline: $SIGNAME 中斷 → exit ${sigcase##*:}" "${sigcase##*:}" "$INTERRUPT_RC"
  assert_eq "baseline: $SIGNAME 後暫存目錄移除" "$BASEDIRS_BEFORE" "$(ls -d "${TMP_ROOT%/}"/verify-run-base-* 2>/dev/null)"
  SIGPID="$(cat "$TMP/sig.pid" 2>/dev/null)"
  for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$SIGPID" 2>/dev/null || break; sleep 0.3; done
  if kill -0 "$SIGPID" 2>/dev/null; then bad "baseline: $SIGNAME 後孫行程應已被殺 (pid=$SIGPID)"; kill -9 "$SIGPID" 2>/dev/null; else ok "baseline: $SIGNAME 後孫行程已被殺"; fi
done

script lock_base.sh <<'SH'
case "$PWD" in *verify-run-base-*) git worktree lock "$PWD" ;; esac
echo "[FAIL] a"
echo "== done =="
exit 1
SH
cfg brlock <<EOF
{"commands":[{"name":"br","cmd":"bash $FX/lock_base.sh","cwd":".","kind":"generic",$DONE}]}
EOF
vr --repo "$BR" --config "$TMP/cfg_brlock.json" --out "$TMP/out13o" --baseline-ref v_a2
assert_eq "baseline: base 條目被鎖定仍可清理 → exit 0" 0 "$RC"
assert_eq "baseline: 鎖定條目清理後 worktree 清單不變" "$WT_BEFORE" "$(worktrees)"
assert_eq "baseline: 鎖定條目清理後暫存目錄移除" "$BASEDIRS_BEFORE" "$(ls -d "${TMP_ROOT%/}"/verify-run-base-* 2>/dev/null)"

git -C "$BR" worktree add -q --detach "$TMP/stale_wt" v_a
mv "$TMP/stale_wt" "$TMP/stale_wt_moved"
STALE_BEFORE="$(worktrees)"
vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13p" --baseline-ref v_a2
assert_eq "baseline: 清理不碰別的暫時不在的 worktree 條目" "$STALE_BEFORE" "$(worktrees)"
mv "$TMP/stale_wt_moved" "$TMP/stale_wt"
git -C "$BR" worktree remove --force "$TMP/stale_wt" >/dev/null 2>&1

mkdir -p "$FX/fakegit"
REAL_GIT="$(command -v git)"
cat > "$FX/fakegit/git" <<SH
#!/bin/bash
for arg in "\$@"; do [ "\$arg" = remove ] && exit 1; done
exec "$REAL_GIT" "\$@"
SH
chmod +x "$FX/fakegit/git"
PATH="$FX/fakegit:$PATH" vr --repo "$BR" --config "$TMP/cfg_brgen.json" --out "$TMP/out13q" --baseline-ref v_a2
assert_eq "baseline: 清理失敗不影響結果 → exit 0" 0 "$RC"
assert_contains "baseline: base 條目清不掉 → stderr 警告" "$OUT" "warning: baseline worktree not removed"
git -C "$BR" worktree prune
assert_eq "baseline: 清掉刻意留下的條目後 worktree 清單復原" "$WT_BEFORE" "$(worktrees)"
assert_eq "baseline: 清理失敗時 scratch 目錄仍移除" "$BASEDIRS_BEFORE" "$(ls -d "${TMP_ROOT%/}"/verify-run-base-* 2>/dev/null)"

# ---------- 14. --baseline-ref 的 node_modules ----------
BN="$TMP/bn"
mkdir -p "$BN/web" "$BN/plain" "$BN/node_modules/.bin" "$BN/node_modules/.pnpm" "$BN/node_modules/.cache" \
  "$BN/node_modules/.vite" "$BN/web/node_modules"
touch "$BN/node_modules/marker" "$BN/web/node_modules/marker" "$BN/node_modules/.modules.yaml" \
  "$BN/node_modules/.package-lock.json" "$BN/node_modules/.bin/tool"
printf 'node_modules\n' > "$BN/.gitignore"
cat > "$BN/probe.sh" <<'SH'
if [ -e node_modules/marker ]; then echo "[FAIL] with-nm"; else echo "[FAIL] without-nm"; fi
echo "== done =="
exit 1
SH
cp "$BN/probe.sh" "$BN/web/probe.sh"
cp "$BN/probe.sh" "$BN/plain/probe.sh"
cat > "$BN/dots.sh" <<'SH'
for entry in .bin .pnpm .modules.yaml .package-lock.json .cache .vite .tmp; do
  if [ -e "node_modules/$entry" ]; then echo "[FAIL] has$entry"; fi
done
if [ -L node_modules ]; then echo "[FAIL] nm-is-symlink"; fi
echo "== done =="
exit 1
SH
cat > "$BN/pollute.sh" <<'SH'
case "$PWD" in *verify-run-base-*) mkdir -p node_modules/.tmp && echo polluted > node_modules/.tmp/x ;; esac
echo "[FAIL] p"
echo "== done =="
exit 1
SH
cat > "$BN/tamper.sh" <<'SH'
case "$PWD" in *verify-run-base-*) : > node_modules/.bin/evil ;; esac
echo "[FAIL] p"
echo "== done =="
exit 1
SH
git -C "$BN" init -q
git -C "$BN" config user.email t@example.com
git -C "$BN" config user.name t
git -C "$BN" add .gitignore probe.sh web/probe.sh plain/probe.sh dots.sh pollute.sh tamper.sh
git -C "$BN" commit -q -m init >/dev/null 2>&1
printf 'extra\n' > "$BN/extra"
git -C "$BN" add extra
git -C "$BN" commit -q -m second >/dev/null 2>&1
cfg nm <<EOF
{"commands":[{"name":"root","cmd":"bash probe.sh","kind":"generic",$DONE},
 {"name":"web","cmd":"bash probe.sh","cwd":"web","kind":"generic",$DONE},
 {"name":"plain","cmd":"bash probe.sh","cwd":"plain","kind":"generic",$DONE}]}
EOF
vr --repo "$BN" --config "$TMP/cfg_nm.json" --out "$TMP/out14" --baseline-ref HEAD~1
assert_eq "node_modules: head 與 base 結果一致（有連結）→ exit 0" 0 "$RC"
assert_contains "node_modules: 根目錄 base 看得到 node_modules" "$(cat "$TMP/out14/baseline/root.log")" "with-nm"
assert_contains "node_modules: cwd 子目錄 base 看得到 node_modules" "$(cat "$TMP/out14/baseline/web.log")" "with-nm"
assert_contains "node_modules: head 沒有的目錄不建連結" "$(cat "$TMP/out14/baseline/plain.log")" "without-nm"

cfg nmdots <<EOF
{"commands":[{"name":"dots","cmd":"bash dots.sh","kind":"generic",$DONE}]}
EOF
vr --repo "$BN" --config "$TMP/cfg_nmdots.json" --out "$TMP/out14b" --baseline-ref HEAD~1
BASEDOTS="$(cat "$TMP/out14b/baseline/dots.log")"
assert_contains "node_modules: base 放行 .bin" "$BASEDOTS" "[FAIL] has.bin"
assert_contains "node_modules: base 放行 .pnpm" "$BASEDOTS" "[FAIL] has.pnpm"
assert_contains "node_modules: base 放行 .modules.yaml" "$BASEDOTS" "[FAIL] has.modules.yaml"
assert_contains "node_modules: base 放行 .package-lock.json" "$BASEDOTS" "[FAIL] has.package-lock.json"
assert_not_contains "node_modules: base 不連 .cache" "$BASEDOTS" "has.cache"
assert_not_contains "node_modules: base 不連 .vite" "$BASEDOTS" "has.vite"
assert_not_contains "node_modules: base 的 node_modules 是真目錄不是 symlink" "$BASEDOTS" "nm-is-symlink"
assert_line "node_modules: head 有 .cache 而 base 沒有 → NEW" "$OUT" "NEW_FAIL dots has.cache"

cfg nmpollute <<EOF
{"commands":[{"name":"pol","cmd":"bash pollute.sh","kind":"generic",$DONE}]}
EOF
vr --repo "$BN" --config "$TMP/cfg_nmpollute.json" --out "$TMP/out14c" --baseline-ref HEAD~1
assert_eq "node_modules: base 寫的 node_modules/.tmp/x 不在 head 端" no "$(exists "$BN/node_modules/.tmp/x")"
assert_eq "node_modules: base 寫的 .tmp 目錄不在 head 端" no "$(exists "$BN/node_modules/.tmp")"

cfg nmtamper <<EOF
{"commands":[{"name":"tam","cmd":"bash tamper.sh","kind":"generic",$DONE}]}
EOF
vr --repo "$BN" --config "$TMP/cfg_nmtamper.json" --out "$TMP/out14d" --baseline-ref HEAD~1
assert_eq "node_modules: base 動了 head 的 dot entry → exit 1" 1 "$RC"
assert_contains "node_modules: head dot entry 被改 → baseline node_modules fault" "$OUT" "UNPARSED_FAIL tam baseline node_modules"
rm -f "$BN/node_modules/.bin/evil"

BU="$TMP/bu"
OUTSIDE="$TMP/outside"
mkdir -p "$BU" "$OUTSIDE/node_modules"
touch "$OUTSIDE/node_modules/marker"
ln -s "$OUTSIDE" "$BU/web"
printf 'one\n' > "$BU/f"
git -C "$BU" init -q
git -C "$BU" config user.email t@example.com
git -C "$BU" config user.name t
git -C "$BU" add f web
git -C "$BU" commit -q -m init >/dev/null 2>&1
printf 'two\n' > "$BU/f"
git -C "$BU" commit -q -am second >/dev/null 2>&1
cfg nmunsafe <<EOF
{"commands":[{"name":"web","cmd":"echo '[FAIL] x'; echo '== done =='; exit 1","cwd":"web","kind":"generic",$DONE}]}
EOF
vr --repo "$BU" --config "$TMP/cfg_nmunsafe.json" --out "$TMP/out14e" --baseline-ref HEAD~1
assert_eq "node_modules: 連結位置跑出 base 樹外 → exit 1" 1 "$RC"
assert_contains "node_modules: 連結位置不安全 → baseline node_modules fault" "$OUT" "UNPARSED_FAIL web baseline node_modules"

# ---------- 16. 平行執行（--jobs、serial） ----------
script ev.sh <<'SH'
echo "start $2" >> "$1"
sleep "$3"
echo "end $2" >> "$1"
case "$2" in f*) echo "[FAIL] $2"; exit 1 ;; esac
SH
script chain.sh <<'SH'
echo "start $2" >> "$1"
if [ -n "$3" ]; then
  for _ in $(seq 1 100); do grep -qx "end $3" "$1" && break; sleep 0.1; done
fi
echo "end $2" >> "$1"
case "$2" in f*) echo "[FAIL] $2"; exit 1 ;; esac
SH
script rendezvous.sh <<'SH'
touch "$1/$2"
for _ in $(seq 1 100); do [ -e "$1/$3" ] && exit 0; sleep 0.1; done
echo "[FAIL] $2 never met $3"
exit 1
SH
script table.sh <<'SH'
grep -E '^[A-Za-z0-9_.-]+ \| ' | sed 's/ |.*//' | tr '\n' ' '
SH
script overlaps.py <<'PY'
import sys
events, alone = open(sys.argv[1]).read().split(), sys.argv[2].split(",")
running, clashes = set(), []
for kind, name in zip(events[0::2], events[1::2]):
    if kind == "end":
        running.discard(name)
        continue
    if running and (name in alone or running.intersection(alone)):
        clashes.append("%s+%s" % (name, ",".join(sorted(running))))
    running.add(name)
print(" ".join(clashes) or "none")
PY

mkdir -p "$TMP/meet"
cfg meet <<EOF
{"commands":[{"name":"m1","cmd":"bash $FX/rendezvous.sh $TMP/meet m1 m2"},
             {"name":"m2","cmd":"bash $FX/rendezvous.sh $TMP/meet m2 m1"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_meet.json" --out "$TMP/out16a"
assert_eq "jobs: 預設同時跑多個指令（兩指令互等對方開跑）→ exit 0" 0 "$RC"

cfg order <<EOF
{"commands":[{"name":"slow_a","cmd":"bash $FX/chain.sh $TMP/ev_order slow_a mid_c"},
             {"name":"fail_b","cmd":"bash $FX/chain.sh $TMP/ev_order fail_b fast_d"},
             {"name":"mid_c","cmd":"bash $FX/chain.sh $TMP/ev_order mid_c fail_b"},
             {"name":"fast_d","cmd":"bash $FX/chain.sh $TMP/ev_order fast_d"}]}
EOF
: > "$TMP/ev_order"
vr --repo "$REPO" --config "$TMP/cfg_order.json" --out "$TMP/out16b" --jobs 4
assert_eq "order: 完成順序與設定順序不同（前提）" "fast_d fail_b mid_c slow_a " "$(sed -n 's/^end //p' "$TMP/ev_order" | tr '\n' ' ')"
assert_eq "order: 有失敗 → exit 1" 1 "$RC"
assert_eq "order: 結果表依設定檔順序" "slow_a fail_b mid_c fast_d " "$(printf '%s\n' "$OUT" | bash "$FX/table.sh")"
assert_eq "order: RESULT 是最後一行" "RESULT FAIL" "$(printf '%s\n' "$OUT" | tail -n 1)"
assert_line "failure: 失敗的指令照報 NEW_FAIL" "$OUT" "NEW_FAIL fail_b fail_b"
assert_contains "failure: 失敗後才結束的指令照常通過" "$OUT" "slow_a | 0 | NEW 0 | KNOWN 0 | UNPARSED 0 | SKIP 0 | "

cfg equiv <<EOF
{"commands":[{"name":"e1","cmd":"bash $FX/ev.sh \$EV e1 0.3"},
             {"name":"f2","cmd":"bash $FX/ev.sh \$EV f2 0"},
             {"name":"e3","cmd":"bash $FX/ev.sh \$EV e3 0.1","serial":true},
             {"name":"e4","cmd":"bash $FX/fail_a.sh","known_fail":["^a\$"],$DONE}]}
EOF
: > "$TMP/ev_par"
EV="$TMP/ev_par" vr --repo "$REPO" --config "$TMP/cfg_equiv.json" --out "$TMP/out16c"
PAR_RC="$RC"
PAR_OUT="$(printf '%s\n' "$OUT" | sed "s#$TMP/out16c#OUT#g")"
: > "$TMP/ev_one"
EV="$TMP/ev_one" vr --repo "$REPO" --config "$TMP/cfg_equiv.json" --out "$TMP/out16d" --jobs 1
assert_eq "jobs1: exit 與平行相同" "$PAR_RC" "$RC"
assert_eq "jobs1: 輸出與平行相同（log 目錄除外）" "$PAR_OUT" "$(printf '%s\n' "$OUT" | sed "s#$TMP/out16d#OUT#g")"
assert_eq "jobs1: 依設定順序逐一執行（serial 不提前）" "start e1 end e1 start f2 end f2 start e3 end e3 " "$(tr '\n' ' ' < "$TMP/ev_one")"

cfg serial <<EOF
{"commands":[
 {"name":"p1","cmd":"bash $FX/ev.sh $TMP/ev_serial p1 0.6"},
 {"name":"s1","cmd":"bash $FX/ev.sh $TMP/ev_serial s1 0.6","serial":true},
 {"name":"p2","cmd":"bash $FX/ev.sh $TMP/ev_serial p2 0.6"},
 {"name":"s2","cmd":"bash $FX/ev.sh $TMP/ev_serial s2 0.6","serial":true},
 {"name":"p3","cmd":"bash $FX/ev.sh $TMP/ev_serial p3 0.6"}]}
EOF
: > "$TMP/ev_serial"
vr --repo "$REPO" --config "$TMP/cfg_serial.json" --out "$TMP/out16e" --jobs 4
assert_eq "serial: exit 0" 0 "$RC"
assert_eq "serial: serial 指令不與任何指令重疊" none "$(python3 "$FX/overlaps.py" "$TMP/ev_serial" s1,s2)"
assert_eq "serial: 五個指令都跑完" 5 "$(grep -c '^end' "$TMP/ev_serial")"
assert_eq "serial: 結果表依設定檔順序" "p1 s1 p2 s2 p3 " "$(printf '%s\n' "$OUT" | bash "$FX/table.sh")"
printf 'start p1\nstart s1\nend s1\nend p1\n' > "$TMP/ev_clash"
assert_eq "serial: 重疊檢查器抓得到重疊（自驗）" "s1+p1" "$(python3 "$FX/overlaps.py" "$TMP/ev_clash" s1)"

for bad in '"yes"' 1 null; do
  cfg serialbad <<EOF
{"commands":[{"name":"t","cmd":"true","serial":$bad}]}
EOF
  vr --repo "$REPO" --config "$TMP/cfg_serialbad.json" --out "$TMP/out16f"
  assert_eq "serial: serial=$bad → exit 2" 2 "$RC"
done
for bad in 0 -1 abc 1.5; do
  vr --repo "$REPO" --config "$TMP/cfg_pass.json" --out "$TMP/out16g" --jobs "$bad"
  assert_eq "jobs: --jobs $bad → exit 2" 2 "$RC"
done

rm -f "$TMP/slow.pid"
cfg partimeout <<EOF
{"commands":[{"name":"slow","cmd":"bash $FX/slow.sh $TMP/slow.pid","timeout":1},
             {"name":"ok","cmd":"bash $FX/ev.sh $TMP/ev_to ok 2"}]}
EOF
vr --repo "$REPO" --config "$TMP/cfg_partimeout.json" --out "$TMP/out16h"
assert_eq "timeout: 平行時逾時 → exit 1" 1 "$RC"
assert_line "timeout: 平行時仍印 killed 與秒數" "$OUT" "UNPARSED_FAIL slow killed exit=-9 timeout=1s"
assert_contains "timeout: 逾時不影響另一指令" "$OUT" "ok | 0 | NEW 0 | KNOWN 0 | UNPARSED 0 | SKIP 0 | "
GRANDCHILD="$(cat "$TMP/slow.pid" 2>/dev/null)"
for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$GRANDCHILD" 2>/dev/null || break; sleep 0.3; done
if kill -0 "$GRANDCHILD" 2>/dev/null; then bad "timeout: 平行時背景孫行程應已被殺 (pid=$GRANDCHILD)"; kill -9 "$GRANDCHILD" 2>/dev/null; else ok "timeout: 平行時背景孫行程已被殺"; fi

cfg parslow <<EOF
{"commands":[{"name":"a","cmd":"bash $FX/slow.sh $TMP/par_a.pid"},
             {"name":"b","cmd":"bash $FX/slow.sh $TMP/par_b.pid"},
             {"name":"c","cmd":"bash $FX/slow.sh $TMP/par_c.pid"}]}
EOF
for sigcase in SIGINT:-2 SIGTERM:143 SIGHUP:129; do
  SIGNAME="${sigcase%%:*}"
  rm -f "$TMP"/par_?.pid
  SIG_RC="$(python3 - "$VR" "$REPO" "$TMP/cfg_parslow.json" "$TMP/out16i_$SIGNAME" "$SIGNAME" "$TMP" <<'PY'
import os, signal, subprocess, sys, time
vr, repo, config, out, name, tmp = sys.argv[1:7]
def reset():
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_DFL)
proc = subprocess.Popen([vr, "--repo", repo, "--config", config, "--out", out, "--jobs", "2"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=reset)
pids = [os.path.join(tmp, "par_%s.pid" % n) for n in "ab"]
deadline = time.time() + 20
while time.time() < deadline and not all(os.path.exists(p) and os.path.getsize(p) for p in pids):
    time.sleep(0.1)
proc.send_signal(getattr(signal, name))
try:
    print(proc.wait(timeout=30))
except subprocess.TimeoutExpired:
    proc.kill()
    print("hung")
PY
)"
  assert_eq "interrupt: 平行時 $SIGNAME → exit ${sigcase##*:}" "${sigcase##*:}" "$SIG_RC"
  for n in a b; do
    PID="$(cat "$TMP/par_$n.pid" 2>/dev/null)"
    for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$PID" 2>/dev/null || break; sleep 0.3; done
    if kill -0 "$PID" 2>/dev/null; then bad "interrupt: $SIGNAME 後 $n 的孫行程應已被殺 (pid=$PID)"; kill -9 "$PID" 2>/dev/null; else ok "interrupt: $SIGNAME 後 $n 的孫行程已被殺"; fi
  done
  assert_eq "interrupt: $SIGNAME 後排隊中的指令沒有啟動" no "$(exists "$TMP/par_c.pid")"
done

script drive.py <<'PY'
import os, signal, subprocess, sys, time
vr, budget, count, gap, pidfiles, args = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]), sys.argv[5].split(), sys.argv[6:]
def reset():
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_DFL)
start = time.time()
proc = subprocess.Popen([vr] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=reset)
while time.time() - start < 20 and not all(os.path.exists(p) and os.path.getsize(p) for p in pidfiles):
    time.sleep(0.05)
for _ in range(count):
    proc.send_signal(signal.SIGTERM)
    time.sleep(gap)
try:
    rc = proc.wait(timeout=max(budget - (time.time() - start), 0.1))
    print("terminated" if rc in (143, -signal.SIGTERM) else "rc=%d" % rc)
except subprocess.TimeoutExpired:
    proc.kill()
    print("hung")
PY
alive_count() {
  local n=0 pid
  for f in "$@"; do pid="$(cat "$f" 2>/dev/null)"; if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then n=$((n + 1)); kill -9 "$pid"; fi; done
  echo "$n"
}

cfg storm <<EOF
{"commands":[{"name":"a","cmd":"bash $FX/slow.sh $TMP/storm_a.pid"},
             {"name":"b","cmd":"bash $FX/slow.sh $TMP/storm_b.pid"},
             {"name":"c","cmd":"bash $FX/slow.sh $TMP/storm_c.pid"},
             {"name":"d","cmd":"bash $FX/slow.sh $TMP/storm_d.pid"}]}
EOF
for gap in 0 0.001 0.005; do
  rm -f "$TMP"/storm_?.pid
  STORM="$(python3 "$FX/drive.py" "$VR" 15 20 "$gap" "$(echo "$TMP"/storm_{a,b,c,d}.pid)" --repo "$REPO" --config "$TMP/cfg_storm.json" --out "$TMP/out16j" --jobs 4)"
  assert_eq "storm: 連送 20 個 SIGTERM（間隔 ${gap}s）→ 15 秒內因 SIGTERM 結束" terminated "$STORM"
  sleep 0.5
  assert_eq "storm: 間隔 ${gap}s 後沒有孤兒行程" 0 "$(alive_count "$TMP"/storm_?.pid)"
done

rm -f "$TMP/abort.pid"
cfg abort <<EOF
{"commands":[{"name":"a","cmd":"bash $FX/slow.sh $TMP/abort.pid"},
             {"name":"b","cmd":"true","cwd":"no-such-dir"}]}
EOF
ABORT="$(python3 "$FX/drive.py" "$VR" 15 0 0 "" --repo "$REPO" --config "$TMP/cfg_abort.json" --out "$TMP/out16k")"
assert_eq "abort: 一個指令拋例外 → 立即以 exit 2 結束、不等其他指令" rc=2 "$ABORT"
sleep 0.5
assert_eq "abort: 其他執行中的指令已被殺" 0 "$(alive_count "$TMP/abort.pid")"


# ---------- 15. --help 涵蓋新設定 ----------
vr --help
assert_contains "help: 說明 skip_allow" "$OUT" "skip_allow"
assert_contains "help: 說明 timeout" "$OUT" "timeout is the per-command limit"
assert_contains "help: 說明 --baseline-ref" "$OUT" "--baseline-ref <ref>"
assert_contains "help: 說明 head 新增測試檔使基線 UNPARSED" "$OUT" "adds test files base lacks"
assert_contains "help: 說明 generic 要設 done_pattern" "$OUT" "generic command needs done_pattern"
assert_contains "help: 說明 BASELINE 行" "$OUT" "BASELINE <commit> <ref>"
assert_contains "help: dot entry 偵測的精確範圍" "$OUT" "first-level dot entry names and mtimes"
assert_contains "help: --jobs 預設值與 DEFAULT_JOBS 一致" "$OUT" "--jobs <n> (positive integer, default $(sed -n 's/^DEFAULT_JOBS = \([0-9]*\)$/\1/p' "$VR")) runs"
assert_contains "help: 說明 serial" "$OUT" '"serial": true never runs alongside another one'

# ---------- --help ----------
vr --help
assert_eq "help: exit 0" 0 "$RC"
assert_contains "help: 有用法" "$OUT" "--repo"
assert_contains "help: 有 exit code 說明" "$OUT" "Exit codes"
assert_contains "help: 說明 --base 只掃已 commit 範圍" "$OUT" "committed range"
assert_contains "help: 說明 --check-record" "$OUT" "--check-record"
assert_contains "help: 說明 --record 帳本位置" "$OUT" "verify-run.jsonl"

echo
echo "TOTAL: $((PASS_COUNT + FAIL_COUNT))  PASS: $PASS_COUNT  FAIL: $FAIL_COUNT"
[ "$FAIL_COUNT" -eq 0 ]
