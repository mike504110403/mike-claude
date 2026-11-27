#!/bin/bash
# test_lint_rules.sh — bin/lint-rules 的 seam 測試（只經 CLI：stdout + exit code）。
# 腳本路徑由 LINT_RULES 決定（預設 ../lint-rules）；每個 fixture 把腳本複製進臨時 repo 的 bin/ 再從別的目錄執行。
set -u

LINT_RULES="${LINT_RULES:-$(cd "$(dirname "$0")/.." && pwd)/lint-rules}"

PASS_COUNT=0
FAIL_COUNT=0
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lint-rules-test.XXXXXX")"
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

add_skill() {
  local root="$1" name="$2"
  mkdir -p "$root/skills/$name"
  printf -- '---\nname: %s\ndescription: d\n---\n' "$name" > "$root/skills/$name/SKILL.md"
}

new_rules_root() {
  local root="$1"
  mkdir -p "$root/agents" "$root/hooks"
  add_skill "$root" good
  printf -- '---\nname: a\ndescription: d\nmodel: sonnet\n---\n' > "$root/agents/a.md"
  printf 'x = 1\n' > "$root/hooks/ok.py"
}

new_repo() {
  local repo="$1"
  new_rules_root "$repo"
  mkdir -p "$repo/bin"
  cp "$LINT_RULES" "$repo/bin/lint-rules"
  git init -q "$repo"
}

run_lint() {
  local repo="$1" home="$2"
  OUT="$(cd "$TMP/elsewhere" && HOME="$home" bash "$repo/bin/lint-rules" 2>&1)"
  CODE=$?
}

mkdir -p "$TMP/elsewhere"

# fixture：腳本所在 repo 有壞 skill，HOME/.claude 乾淨 → 必須檢查到腳本所在 repo
REPO="$TMP/broken-repo"
HOME_CLEAN="$TMP/home-clean"
new_repo "$REPO"
mkdir -p "$REPO/skills/broken"
new_rules_root "$HOME_CLEAN/.claude"
run_lint "$REPO" "$HOME_CLEAN"
assert_eq "壞 skill 在腳本所在 repo：exit 1" "1" "$CODE"
assert_contains "壞 skill 在腳本所在 repo：報 skills/broken" "$OUT" "skills/broken 缺 SKILL.md"
assert_contains "FAIL 行帶 [FAIL] 前綴" "$OUT" "[FAIL] skills/broken 缺 SKILL.md"
assert_not_contains "失敗時不印 PASS" "$OUT" "lint-rules: PASS"

# fixture：腳本所在 repo 乾淨，HOME/.claude 有壞 skill → 不看 HOME
REPO="$TMP/clean-repo"
HOME_DIRTY="$TMP/home-dirty"
new_repo "$REPO"
new_rules_root "$HOME_DIRTY/.claude"
mkdir -p "$HOME_DIRTY/.claude/skills/synced"
run_lint "$REPO" "$HOME_DIRTY"
assert_eq "乾淨 repo＋髒 HOME：exit 0" "0" "$CODE"
assert_contains "乾淨 repo＋髒 HOME：PASS" "$OUT" "lint-rules: PASS"
assert_not_contains "乾淨 repo＋髒 HOME：不報 HOME 的 skills/synced" "$OUT" "synced"

# fixture：worktree 執行檢查該 worktree，不看主 checkout
MAIN="$TMP/main-checkout"
WT="$TMP/feature-wt"
new_repo "$MAIN"
git -C "$MAIN" add -A
git -C "$MAIN" -c user.name=t -c user.email=t@example.com commit -q -m init
git -C "$MAIN" worktree add -q -b feature "$WT"
mkdir -p "$MAIN/skills/synced"
run_lint "$WT" "$TMP/home-clean"
assert_eq "worktree 執行：exit 0" "0" "$CODE"
assert_not_contains "worktree 執行：不報主 checkout 的 skills/synced" "$OUT" "synced"
mkdir -p "$WT/skills/wt-only-broken"
run_lint "$WT" "$TMP/home-clean"
assert_contains "worktree 執行：報 worktree 自己的壞 skill" "$OUT" "[FAIL] skills/wt-only-broken 缺 SKILL.md"

# fixture：其餘檢查類別也帶 [FAIL] 前綴
REPO="$TMP/all-kinds"
new_repo "$REPO"
printf -- 'no frontmatter\n' > "$REPO/skills/good/SKILL.md"
printf -- '---\nname: b\n---\n' > "$REPO/agents/b.md"
printf 'def (:\n' > "$REPO/hooks/bad.py"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "多類失敗：exit 1" "1" "$CODE"
assert_contains "frontmatter 失敗帶前綴" "$OUT" "[FAIL] good frontmatter 開頭缺 ---"
assert_contains "agent 失敗帶前綴" "$OUT" "[FAIL] agent b 缺 model"
assert_contains "hook 語法失敗帶前綴" "$OUT" "[FAIL] hooks/bad.py 語法錯誤"
assert_eq "每行輸出都是 [FAIL] 或 [SKIP] 開頭" "" "$(printf '%s\n' "$OUT" | grep -v '^\[FAIL\] \|^\[SKIP\] ')"

# fixture：memory 索引固定讀 HOME/.claude（不在 repo 內）
MEMDIR=".claude/projects/-Users-mike/memory"
REPO="$TMP/memory-repo"
new_repo "$REPO"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "HOME 無 memory 索引：仍 exit 0" "0" "$CODE"
assert_contains "HOME 無 memory 索引：印 [SKIP]" "$OUT" "[SKIP] memory 索引不存在"
HOME_MEM="$TMP/home-mem"
new_rules_root "$HOME_MEM/.claude"
mkdir -p "$HOME_MEM/$MEMDIR"
printf -- '- [a](alive.md)\n- [d](dead-link.md)\n' > "$HOME_MEM/$MEMDIR/MEMORY.md"
printf 'x\n' > "$HOME_MEM/$MEMDIR/alive.md"
mkdir -p "$REPO/projects/-Users-mike/memory"
printf -- '- [ok](ok.md)\n' > "$REPO/projects/-Users-mike/memory/MEMORY.md"
run_lint "$REPO" "$HOME_MEM"
assert_eq "HOME memory 索引有死連結：exit 1" "1" "$CODE"
assert_contains "HOME memory 索引死連結帶前綴" "$OUT" "[FAIL] MEMORY.md 指向不存在的 dead-link.md"
assert_not_contains "HOME memory 索引活連結不報" "$OUT" "alive.md"
assert_not_contains "不讀 repo 內的 memory 索引" "$OUT" "ok.md"
assert_not_contains "有索引時不印 SKIP" "$OUT" "[SKIP]"

# fixture：主 checkout 形狀——被 gitignore 的 skills/synced、agents 快取不報
REPO="$TMP/main-shape"
new_repo "$REPO"
mkdir -p "$REPO/skills/synced/inner" "$REPO/agents/cache"
printf -- '---\nname: x\n---\n' > "$REPO/agents/cache.md"
printf 'skills/synced/\nagents/cache/\nagents/cache.md\n' > "$REPO/.gitignore"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "主 checkout 形狀：exit 0" "0" "$CODE"
assert_contains "主 checkout 形狀：PASS" "$OUT" "lint-rules: PASS"
assert_not_contains "gitignore 的 skills/synced 不報" "$OUT" "synced"
assert_not_contains "gitignore 的 agent 檔不報" "$OUT" "agent cache"

# fixture：沒有任何 hook 檔 → glob 不展開也不報
REPO="$TMP/no-hooks"
new_repo "$REPO"
rm "$REPO/hooks/ok.py"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "沒有 hook 檔：exit 0" "0" "$CODE"
assert_not_contains "沒有 hook 檔：不報 hooks/*.py" "$OUT" "hooks/*.py"

# fixture：腳本不在 git repo
NOGIT="$TMP/nogit"
mkdir -p "$NOGIT/bin"
cp "$LINT_RULES" "$NOGIT/bin/lint-rules"
run_lint "$NOGIT" "$TMP/home-clean"
assert_eq "不在 git repo：exit 1" "1" "$CODE"
assert_contains "不在 git repo：印 [FAIL] 找不到 repo toplevel" "$OUT" "[FAIL] 找不到 repo toplevel"

echo "lint-rules tests: $PASS_COUNT PASS / $FAIL_COUNT FAIL"
[ "$FAIL_COUNT" -eq 0 ]
