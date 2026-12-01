#!/bin/bash
# test_lint_rules.sh — bin/lint-rules 的 seam 測試（只經 CLI：stdout + exit code）。
# 腳本路徑由 LINT_RULES 決定（預設 ../lint-rules）；每個 fixture 把腳本複製進臨時 repo 的 bin/ 再從別的目錄執行。
set -u
unset LINT_RULES_MEMORY_DIR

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


# fixture：規則檔引用的行號漂移與片段
REPO="$TMP/refs-repo"
new_repo "$REPO"
printf 'x = 1\ny = 2\nz = 3\n' > "$REPO/hooks/ok.py"
printf 'alpha\nbeta\n' > "$REPO/skills/good/other.md"
printf 'rules\n' > "$REPO/CLAUDE.md"
append_to_skill() { printf '%s\n' "$1" >> "$REPO/skills/good/SKILL.md"; }

append_to_skill '正常引用 hooks/ok.py:3 與 hooks/ok.py:2-3，片段 hooks/ok.py:2「y = 2」。'
append_to_skill '帶家目錄前綴 ~/.claude/hooks/ok.py:3 與全形冒號 hooks/ok.py：1。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "引用都在範圍內：exit 0" "0" "$CODE"
assert_contains "引用都在範圍內：PASS" "$OUT" "lint-rules: PASS"

append_to_skill '漂移 hooks/ok.py:4。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "行號超過檔案行數：exit 1" "1" "$CODE"
assert_contains "行號超過：報來源檔與行號" "$OUT" "[FAIL] skills/good/SKILL.md:7 引用 hooks/ok.py:4 行號超出 hooks/ok.py 的行數（3）"
assert_not_contains "行號超過：範圍內的引用不報" "$OUT" "hooks/ok.py:3 "

new_repo "$TMP/refs-range"
REPO="$TMP/refs-range"
printf 'a\nb\n' > "$REPO/hooks/ok.py"
append_to_skill '區間 hooks/ok.py:1-9 超出。'
run_lint "$REPO" "$TMP/home-clean"
assert_contains "區間終點超出：報錯" "$OUT" "引用 hooks/ok.py:1-9 行號超出"

new_repo "$TMP/refs-snippet"
REPO="$TMP/refs-snippet"
printf 'x = 1\ny = 2\nz = 3\n' > "$REPO/hooks/ok.py"
append_to_skill '片段不符 hooks/ok.py:1「y = 2」。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "片段不在該行：exit 1" "1" "$CODE"
assert_contains "片段不在該行：報片段" "$OUT" "引用 hooks/ok.py:1 的行不含片段「y = 2」"

new_repo "$TMP/refs-snippet-range"
REPO="$TMP/refs-snippet-range"
printf 'x = 1\ny = 2\nz = 3\n' > "$REPO/hooks/ok.py"
append_to_skill '區間內任一行含片段 hooks/ok.py:1-2「 y = 2 」。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "片段在區間內某行（去前後空白）：exit 0" "0" "$CODE"

new_repo "$TMP/refs-skip"
REPO="$TMP/refs-skip"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
mkdir -p "$REPO/lib"
for decoy in lib/a.sh bin/G bin/12 bin/2026-09-18T10; do printf 'echo a\n' > "$REPO/$decoy"; done
mkdir -p "$REPO/skills/other"
add_skill "$REPO" other
append_to_skill '外部 repo ~/Documents/proj/docs/guide.md:999、memory ~/.claude/projects/-Users-mike/memory/foo.md:50、不存在 ghost.md:7。'
append_to_skill '同名多檔 SKILL.md:999 無法唯一解析；時間 12:30、網址 http://example.com/a.sh:80 不是引用。'
append_to_skill '絕對路徑 /elsewhere/hooks/ok.py:999、/Users/mike/.claude/hooks/ok.py:999 與 ../hooks/ok.py:999 不解析。'
append_to_skill '同名檔（bin/G、bin/12、bin/2026-09-18T10）存在時：家族 G：11-26、時間 12:30、時間戳 2026-09-18T10:21 也不是引用。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "解析不到唯一檔的引用一律跳過：exit 0" "0" "$CODE"
assert_not_contains "同名檔存在時，全形冒號／純數字／數字開頭的 token 不當 basename 引用" "$OUT" "[FAIL]"
assert_contains "跳過：PASS" "$OUT" "lint-rules: PASS"

new_repo "$TMP/refs-suffix"
REPO="$TMP/refs-suffix"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
append_to_skill '只寫檔名 ok.py:5 且唯一。'
run_lint "$REPO" "$TMP/home-clean"
assert_contains "只寫檔名但 repo 內唯一：照樣檢查" "$OUT" "引用 ok.py:5 行號超出 hooks/ok.py 的行數（1）"

new_repo "$TMP/refs-bin"
REPO="$TMP/refs-bin"
append_to_skill '無副檔名腳本 bin/lint-rules:99999。'
run_lint "$REPO" "$TMP/home-clean"
assert_contains "bin/<名>:行號（無副檔名）：行號超出報錯" "$OUT" "引用 bin/lint-rules:99999 行號超出 bin/lint-rules 的行數"

new_repo "$TMP/refs-sources"
REPO="$TMP/refs-sources"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
printf '見 hooks/ok.py:50\n' > "$REPO/CLAUDE.md"
printf '見 hooks/ok.py:60\n' >> "$REPO/agents/a.md"
run_lint "$REPO" "$TMP/home-clean"
assert_contains "掃 CLAUDE.md" "$OUT" "[FAIL] CLAUDE.md:1 引用 hooks/ok.py:50"
assert_contains "掃 agents/*.md" "$OUT" "[FAIL] agents/a.md:6 引用 hooks/ok.py:60"

new_repo "$TMP/refs-ignored"
REPO="$TMP/refs-ignored"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
mkdir -p "$REPO/skills/synced"
printf -- '---\nname: synced\n---\n見 hooks/ok.py:77\n' > "$REPO/skills/synced/SKILL.md"
printf 'skills/synced/\n' > "$REPO/.gitignore"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "gitignore 的規則檔不掃：exit 0" "0" "$CODE"

# fixture：不帶副檔名的 basename 引用
new_repo "$TMP/refs-stem"
REPO="$TMP/refs-stem"
printf '#!/bin/bash\necho a\necho b\n' > "$REPO/bin/tool-x"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
append_to_skill '腳本 tool-x:3 在範圍內；漂移 tool-x:9；有副檔名檔的 basename ok:5。'
append_to_skill '無關的 12:30、G：11-26、2026-09-18T10:21 不是引用。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "basename 引用：exit 1" "1" "$CODE"
assert_contains "無副檔名 basename 解析到 bin/tool-x：行號超出" "$OUT" "引用 tool-x:9 行號超出 bin/tool-x 的行數（3）"
assert_contains "basename 省略副檔名解析到唯一檔：行號超出" "$OUT" "引用 ok:5 行號超出 hooks/ok.py 的行數（1）"
assert_not_contains "basename 引用在範圍內不報" "$OUT" "tool-x:3"
assert_not_contains "時間與非檔名的冒號數字不報" "$OUT" "12:30"
assert_eq "只有兩條 FAIL" "2" "$(printf '%s\n' "$OUT" | grep -c '^\[FAIL\]')"

new_repo "$TMP/refs-stem-ambiguous"
REPO="$TMP/refs-stem-ambiguous"
printf 'x = 1\n' > "$REPO/hooks/dup.py"
printf 'echo a\n' > "$REPO/bin/dup"
append_to_skill '同名多檔 dup:99 無法唯一解析。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "basename 對應多個檔：跳過，exit 0" "0" "$CODE"

new_repo "$TMP/refs-mirror"
REPO="$TMP/refs-mirror"
mkdir -p "$REPO/windows/hooks"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
printf 'a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\n' > "$REPO/windows/hooks/ok.py"
append_to_skill 'basename ok.py:5 同時存在 windows 鏡像。'
run_lint "$REPO" "$TMP/home-clean"
assert_contains "鏡像樹（windows/、codex/）不參與唯一性：對照主樹檔" "$OUT" "引用 ok.py:5 行號超出 hooks/ok.py 的行數（1）"

# fixture：memory 目錄的引用只印 [WARN]、不影響 exit code
new_repo "$TMP/refs-memory"
REPO="$TMP/refs-memory"
printf 'x = 1\ny = 2\n' > "$REPO/hooks/ok.py"
MEM="$TMP/refs-memory-dir"
mkdir -p "$MEM"
printf '漂移 ok:9、範圍內 ok:2、片段不符 hooks/ok.py:1「y = 2」、外部 other.go:500。\n' > "$MEM/note.md"
printf '不是 md 的檔\n' > "$MEM/ignored.txt"
printf '見 ok:77\n' > "$MEM/sub.md.bak"
export LINT_RULES_MEMORY_DIR="$MEM"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "memory 漂移只 WARN：exit 0" "0" "$CODE"
assert_contains "memory 漂移：[WARN] 帶 memory/ 來源" "$OUT" "[WARN] memory/note.md:1 引用 ok:9 行號超出 hooks/ok.py 的行數（2）"
assert_contains "memory 片段不符也只 WARN" "$OUT" "[WARN] memory/note.md:1 引用 hooks/ok.py:1 的行不含片段「y = 2」"
assert_not_contains "memory 範圍內引用不報" "$OUT" "ok:2"
assert_not_contains "memory 外部檔引用不報" "$OUT" "other.go"
assert_not_contains "只掃 *.md" "$OUT" "ok:77"
assert_not_contains "memory 有 WARN 時不印 FAIL" "$OUT" "[FAIL]"
assert_contains "memory 有 WARN 時仍印 PASS" "$OUT" "lint-rules: PASS"

append_to_skill '規則檔內漂移 hooks/ok.py:8。'
run_lint "$REPO" "$TMP/home-clean"
assert_eq "規則檔 FAIL 與 memory WARN 並存：exit 1" "1" "$CODE"
assert_contains "並存時 FAIL 仍報" "$OUT" "[FAIL] skills/good/SKILL.md:5 引用 hooks/ok.py:8 行號超出"
assert_contains "並存時 WARN 仍報" "$OUT" "[WARN] memory/note.md:1"

new_repo "$TMP/refs-memory-odd"
REPO="$TMP/refs-memory-odd"
MEM="$TMP/refs-memory-odd-dir"
mkdir -p "$MEM/x.md"
ln -s "$MEM/does-not-exist" "$MEM/broken.md"
printf '見 ok:1\n' > "$MEM/fine.md"
printf 'x = 1\n' > "$REPO/hooks/ok.py"
export LINT_RULES_MEMORY_DIR="$MEM"
run_lint "$REPO" "$TMP/home-clean"
assert_eq "memory 下有名為 x.md 的目錄與壞 symlink：exit 0" "0" "$CODE"
assert_contains "memory 下的目錄 x.md：WARN 略過" "$OUT" "[WARN] memory/x.md 不是可讀取的檔案"
assert_contains "memory 下的壞 symlink：WARN 略過" "$OUT" "[WARN] memory/broken.md 不是可讀取的檔案"
assert_contains "memory 異常項不影響其他檔與 PASS" "$OUT" "lint-rules: PASS"
assert_not_contains "memory 異常項不印 FAIL" "$OUT" "[FAIL]"

export LINT_RULES_MEMORY_DIR="$TMP/no-such-memory-dir"
new_repo "$TMP/refs-memory-missing"
run_lint "$TMP/refs-memory-missing" "$TMP/home-clean"
assert_eq "memory 目錄不存在：跳過，exit 0" "0" "$CODE"
assert_not_contains "memory 目錄不存在：不報 WARN" "$OUT" "[WARN]"
unset LINT_RULES_MEMORY_DIR
echo "lint-rules tests: $PASS_COUNT PASS / $FAIL_COUNT FAIL"
[ "$FAIL_COUNT" -eq 0 ]
