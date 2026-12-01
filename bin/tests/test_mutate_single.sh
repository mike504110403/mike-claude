#!/bin/bash
# test_mutate_single.sh — bin/mutate 單條模式的 seam 測試（stdout + exit code + 目標檔還原）。
# 一律用 bash "$MUTATE" 呼叫，禁止裸 `mutate`。
set -u

MUTATE="${MUTATE:-$(cd "$(dirname "$0")/.." && pwd)/mutate}"

PASS_COUNT=0
FAIL_COUNT=0
TMP="$(mktemp -d "${TMPDIR:-/tmp}/mutate-single-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

ok() { PASS_COUNT=$((PASS_COUNT + 1)); echo "[PASS] $1"; }
bad() { FAIL_COUNT=$((FAIL_COUNT + 1)); echo "[FAIL] $1"; }

assert_eq() {
  local desc="$1" expected="$2" actual="$3"
  if [ "$expected" = "$actual" ]; then ok "$desc"; else bad "$desc (expected=$expected actual=$actual)"; fi
}
assert_contains() {
  local desc="$1" haystack="$2" needle="$3"
  if printf '%s\n' "$haystack" | grep -qF -- "$needle"; then ok "$desc"; else bad "$desc (找不到: $needle)"; fi
}
assert_not_contains() {
  local desc="$1" haystack="$2" needle="$3"
  if printf '%s\n' "$haystack" | grep -qF -- "$needle"; then bad "$desc (不該出現: $needle)"; else ok "$desc"; fi
}

run_mutate() {
  OUT="$(bash "$MUTATE" --cwd "$TMP" --file "$TMP/target.txt" --sed 's/original/mutated/' --test "$1" 2>&1)"
  CODE=$?
}

restored() { [ "$(cat "$TMP/target.txt")" = "original" ]; }

printf 'original\n' > "$TMP/target.txt"

run_mutate "echo 'assertion failed'; exit 1"
assert_eq "測試紅（無編譯字樣）：exit 0" "0" "$CODE"
assert_not_contains "測試紅：不印 COMPILE_RED" "$OUT" "COMPILE_RED"
restored && ok "測試紅：目標檔已還原" || bad "測試紅：目標檔未還原"

for message in 'got undefined: x' 'expected nil, got: declared and not used' 'main.ts:3:4: undefined: foo'; do
  run_mutate "echo 'FAIL: ${message}'; exit 1"
  assert_eq "測試紅且訊息含「${message}」（非 Go 編譯錯誤行）：exit 0" "0" "$CODE"
  assert_not_contains "測試紅且訊息含「${message}」：不印 COMPILE_RED" "$OUT" "COMPILE_RED"
done

run_mutate "exit 0"
assert_eq "測試綠：exit 4" "4" "$CODE"
assert_not_contains "測試綠：不印 COMPILE_RED" "$OUT" "COMPILE_RED"
restored && ok "測試綠：目標檔已還原" || bad "測試綠：目標檔未還原"

for marker in '[build failed]' '[setup failed]' 'x.go:3:2: declared and not used: y' \
  'x.go:4:2: "os" imported and not used' 'x.go:5:9: undefined: foo'; do
  run_mutate "echo 'FAIL pkg $marker'; exit 1"
  assert_eq "編譯失敗字樣「${marker}」：exit 3" "3" "$CODE"
  assert_contains "編譯失敗字樣「${marker}」：印 COMPILE_RED" "$OUT" "COMPILE_RED"
  restored && ok "編譯失敗字樣「${marker}」：目標檔已還原" || bad "編譯失敗字樣「${marker}」：目標檔未還原"
done

run_mutate "echo 'declared and not used'; exit 0"
assert_eq "測試綠即使輸出含編譯字樣：仍 exit 4" "4" "$CODE"

OUT="$(bash "$MUTATE" --cwd "$TMP" --file "$TMP/target.txt" --sed 's/nomatch/x/' --test "echo undefined: x; exit 1" 2>&1)"
CODE=$?
assert_eq "沒套上：exit 3" "3" "$CODE"
assert_not_contains "沒套上：不印 COMPILE_RED（根本沒跑測試）" "$OUT" "COMPILE_RED"

if command -v go >/dev/null 2>&1; then
  GODIR="$TMP/gomod"
  mkdir -p "$GODIR"
  printf 'module example.com/m\n\ngo 1.20\n' > "$GODIR/go.mod"
  cat > "$GODIR/m.go" <<'EOF'
package m

func Add(a, b int) int {
	return a + b
}
EOF
  cat > "$GODIR/m_test.go" <<'EOF'
package m

import "testing"

func TestAdd(t *testing.T) {
	if Add(1, 2) != 3 {
		t.Fatal("bad")
	}
}
EOF
  OUT="$(cd "$GODIR" && GOFLAGS=-mod=mod bash "$MUTATE" --cwd "$GODIR" --file "$GODIR/m.go" \
    --sed 's/return a + b/unused := 1; return a + b/' --test 'go test ./... -count=1' 2>&1)"
  CODE=$?
  assert_eq "真實 Go 編譯失敗變異：exit 3" "3" "$CODE"
  assert_contains "真實 Go 編譯失敗變異：印 COMPILE_RED" "$OUT" "COMPILE_RED"
  grep -q 'return a + b' "$GODIR/m.go" && ! grep -q unused "$GODIR/m.go" \
    && ok "真實 Go 編譯失敗變異：目標檔已還原" || bad "真實 Go 編譯失敗變異：目標檔未還原"

  OUT="$(cd "$GODIR" && bash "$MUTATE" --cwd "$GODIR" --file "$GODIR/m.go" \
    --sed 's/return a + b/return a - b/' --test 'go test ./... -count=1' 2>&1)"
  CODE=$?
  assert_eq "真實 Go 編得過且測試紅的變異：exit 0" "0" "$CODE"
  assert_not_contains "真實 Go 編得過且測試紅的變異：不印 COMPILE_RED" "$OUT" "COMPILE_RED"
else
  echo "[SKIP] 沒有 go，略過真實 Go 案例"
fi

echo "mutate single tests: $PASS_COUNT PASS / $FAIL_COUNT FAIL"
[ "$FAIL_COUNT" -eq 0 ]
