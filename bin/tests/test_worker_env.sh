#!/bin/bash
# test_worker_env.sh — bin/worker-env 的 seam 測試（只經 CLI：stdout、stderr、exit code）。
set -u

WORKER_ENV="${WORKER_ENV:-$(cd "$(dirname "$0")/.." && pwd)/worker-env}"

PASS_COUNT=0
FAIL_COUNT=0
TMP="$(mktemp -d "${TMPDIR:-/tmp}/worker-env-test.XXXXXX")"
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

FAKE_HOME="$TMP/home"
NODE_ROOT="$FAKE_HOME/.nvm/versions/node"
for v in v18.20.8 v20.1.0 v22.9.0 v22.20.0 v24.12.0; do mkdir -p "$NODE_ROOT/$v/bin"; done
printf '#!/bin/sh\n' > "$NODE_ROOT/v22.20.0/bin/only22tool"
chmod +x "$NODE_ROOT/v22.20.0/bin/only22tool"
mkdir -p "$NODE_ROOT/not-a-version/bin"

run() {
  local home="$1"; shift
  OUT="$(HOME="$home" bash "$WORKER_ENV" "$@" 2>"$TMP/stderr")"
  CODE=$?
  ERR="$(cat "$TMP/stderr")"
}

new_repo() { mkdir -p "$TMP/$1"; }

new_repo nvmrc-major
printf '22\n' > "$TMP/nvmrc-major/.nvmrc"
run "$FAKE_HOME" "$TMP/nvmrc-major"
assert_eq ".nvmrc 22：exit 0" "0" "$CODE"
assert_eq ".nvmrc 22：挑 major 22 的最高版（數值排序，v22.20.0 > v22.9.0）" \
  'export PATH=$HOME/.nvm/versions/node/v22.20.0/bin:/usr/local/bin:/opt/homebrew/bin:$PATH' "$OUT"
assert_eq ".nvmrc 22：stderr 無警告" "" "$ERR"

new_repo nvmrc-full
printf 'v20.1.0\n' > "$TMP/nvmrc-full/.nvmrc"
run "$FAKE_HOME" "$TMP/nvmrc-full"
assert_contains ".nvmrc v20.1.0：取 major 20" "$OUT" "/v20.1.0/bin:"

new_repo nvmrc-lts
printf 'lts/*\n' > "$TMP/nvmrc-lts/.nvmrc"
run "$FAKE_HOME" "$TMP/nvmrc-lts"
assert_eq ".nvmrc lts/*：exit 0" "0" "$CODE"
assert_contains ".nvmrc lts/*：退回最高版 v24.12.0" "$OUT" "/v24.12.0/bin:"
assert_contains ".nvmrc lts/*：stderr 警告並說明" "$ERR" "無法判定要裝哪個 node 版本"

new_repo nvmrc-uninstalled
printf '16\n' > "$TMP/nvmrc-uninstalled/.nvmrc"
run "$FAKE_HOME" "$TMP/nvmrc-uninstalled"
assert_eq ".nvmrc 要求未安裝的 major：exit 1" "1" "$CODE"
assert_eq ".nvmrc 要求未安裝的 major：stdout 不印（不退回其他版本）" "" "$OUT"
assert_contains ".nvmrc 要求未安裝的 major：stderr 指名並提示 nvm install" "$ERR" "要求 node 16，本機未安裝；請先 nvm install 16"

new_repo engines-uninstalled
printf '{"engines":{"node":"^26.0.0"}}\n' > "$TMP/engines-uninstalled/package.json"
run "$FAKE_HOME" "$TMP/engines-uninstalled"
assert_eq "engines.node 要求未安裝的 major：exit 1" "1" "$CODE"
assert_eq "engines.node 要求未安裝的 major：stdout 不印" "" "$OUT"
assert_contains "engines.node 要求未安裝的 major：stderr 指名" "$ERR" "package.json engines.node 要求 node 26，本機未安裝；請先 nvm install 26"

new_repo engines-only
printf '{"name":"x","engines":{"node":">=18.0.0"}}\n' > "$TMP/engines-only/package.json"
run "$FAKE_HOME" "$TMP/engines-only"
assert_contains "engines.node >=18.0.0：已安裝且 major>=18 的最高版" "$OUT" "/v24.12.0/bin:"
assert_eq "只有 engines.node：stderr 無警告" "" "$ERR"

NODE20_24_HOME="$TMP/home-20-24"
for v in v20.1.0 v24.12.0; do mkdir -p "$NODE20_24_HOME/.nvm/versions/node/$v/bin"; done

engines_case() {
  local name="$1" range="$2" home="$3"
  new_repo "$name"
  printf '{"engines":{"node":"%s"}}\n' "$range" > "$TMP/$name/package.json"
  run "$home" "$TMP/$name"
}

engines_case engines-gte22 '>=22' "$NODE20_24_HOME"
assert_eq "engines >=22（只裝 v20、v24）：exit 0" "0" "$CODE"
assert_contains "engines >=22（只裝 v20、v24）：選 v24" "$OUT" "/v24.12.0/bin:"

engines_case engines-gt20 '>20.0.0' "$NODE20_24_HOME"
assert_contains "engines >20.0.0：major>=20 的最高版 v24" "$OUT" "/v24.12.0/bin:"

engines_case engines-gte26 '>=26' "$NODE20_24_HOME"
assert_eq "engines >=26 沒有符合版：exit 1" "1" "$CODE"
assert_eq "engines >=26 沒有符合版：stdout 不印" "" "$OUT"
assert_contains "engines >=26：stderr 指名並提示 nvm install 26" "$ERR" "要求 node >=26，本機未安裝；請先 nvm install 26"

engines_case engines-gt22 '>22' "$FAKE_HOME"
assert_contains "engines >22：major>22，不含 22 本身，選 v24" "$OUT" "/v24.12.0/bin:"

engines_case engines-gt24 '>24' "$FAKE_HOME"
assert_eq "engines >24 沒有符合版：exit 1" "1" "$CODE"
assert_contains "engines >24：提示裝 25（major>24）" "$ERR" "要求 node >24，本機未安裝；請先 nvm install 25"

mkdir -p "$TMP/home-only-20/.nvm/versions/node/v20.1.0/bin"
engines_case engines-gt20-only20 '>20' "$TMP/home-only-20"
assert_eq "engines >20（只裝 v20）：exit 1，不把 v20 當符合" "1" "$CODE"

engines_case engines-lt20 '<20' "$NODE20_24_HOME"
assert_eq "engines <20 沒有符合版：exit 1" "1" "$CODE"
assert_eq "engines <20 沒有符合版：stdout 不印" "" "$OUT"
assert_contains "engines <20：只說本機未安裝符合版本" "$ERR" "要求 node <20，本機未安裝符合版本"
assert_not_contains "engines <20：不叫人裝 20" "$ERR" "nvm install"

engines_case engines-lte18 '<=18' "$NODE20_24_HOME"
assert_contains "engines <=18：只說本機未安裝符合版本" "$ERR" "要求 node <=18，本機未安裝符合版本"
assert_not_contains "engines <=18：不叫人裝 18" "$ERR" "nvm install"

engines_case engines-lt20-or-gte26 '<20 || >=26' "$NODE20_24_HOME"
assert_contains "engines 混合上界與下界皆無符合：提示裝有下界的 26" "$ERR" "nvm install 26"

engines_case engines-caret22 '^22.1.0' "$NODE20_24_HOME"
assert_eq "engines ^22（只裝 v20、v24）：維持同 major，exit 1" "1" "$CODE"
assert_contains "engines ^22：提示 nvm install 22" "$ERR" "要求 node 22，本機未安裝；請先 nvm install 22"

engines_case engines-tilde20 '~20.0.0' "$NODE20_24_HOME"
assert_contains "engines ~20：同 major v20" "$OUT" "/v20.1.0/bin:"

engines_case engines-x '20.x' "$NODE20_24_HOME"
assert_contains "engines 20.x：同 major v20" "$OUT" "/v20.1.0/bin:"

engines_case engines-bounded '>=18 <21' "$FAKE_HOME"
assert_contains "engines >=18 <21：上界生效，選 v20 而非 v24" "$OUT" "/v20.1.0/bin:"

engines_case engines-or '^18 || ^22' "$FAKE_HOME"
assert_contains "engines ^18 || ^22：取各段可滿足者中最高版 v22.20.0" "$OUT" "/v22.20.0/bin:"

engines_case engines-or-partial '^16 || ^20' "$FAKE_HOME"
assert_contains "engines ^16 || ^20：只有一段可滿足，選 v20" "$OUT" "/v20.1.0/bin:"

engines_case engines-or-none '^16 || ^26' "$FAKE_HOME"
assert_eq "engines ^16 || ^26 皆無：exit 1" "1" "$CODE"

engines_case engines-hyphen '18 - 20' "$FAKE_HOME"
assert_eq "engines 寫法判不出：exit 0" "0" "$CODE"
assert_contains "engines 判不出：退回最高版" "$OUT" "/v24.12.0/bin:"
assert_contains "engines 判不出：警告並說明" "$ERR" "無法判定要裝哪個 node 版本"

engines_case engines-star '*' "$FAKE_HOME"
assert_contains "engines *：任何版，取最高" "$OUT" "/v24.12.0/bin:"

engines_case engines-or-unparsable '^20 || lts/*' "$FAKE_HOME"
assert_contains "engines || 其中一段判不出：整體判不出，警告退回最高版" "$ERR" "無法判定要裝哪個 node 版本"

new_repo nvmrc-wins
printf '20\n' > "$TMP/nvmrc-wins/.nvmrc"
printf '{"engines":{"node":"22.x"}}\n' > "$TMP/nvmrc-wins/package.json"
run "$FAKE_HOME" "$TMP/nvmrc-wins"
assert_contains ".nvmrc 優先於 engines.node" "$OUT" "/v20.1.0/bin:"

new_repo neither
run "$FAKE_HOME" "$TMP/neither"
assert_eq "都沒有：exit 0" "0" "$CODE"
assert_contains "都沒有：退回最高版" "$OUT" "/v24.12.0/bin:"
assert_contains "都沒有：stderr 警告" "$ERR" "沒有可解析的 node 版本"

new_repo bad-json
printf '{not json\n' > "$TMP/bad-json/package.json"
run "$FAKE_HOME" "$TMP/bad-json"
assert_eq "package.json 壞掉：視為沒有，exit 0" "0" "$CODE"
assert_contains "package.json 壞掉：退回最高版" "$OUT" "/v24.12.0/bin:"

run "$FAKE_HOME" "$TMP/nvmrc-major" only22tool
assert_eq "tool 在選定版本的 bin：exit 0" "0" "$CODE"
assert_contains "tool 在選定版本的 bin：印 export" "$OUT" "export PATH="

mkdir -p "$TMP/caller-bin"
printf '#!/bin/sh\n' > "$TMP/caller-bin/callerOnlyTool"
chmod +x "$TMP/caller-bin/callerOnlyTool"
OUT="$(PATH="$TMP/caller-bin:$PATH" HOME="$FAKE_HOME" bash "$WORKER_ENV" "$TMP/nvmrc-major" callerOnlyTool 2>"$TMP/stderr")"
CODE=$?
ERR="$(cat "$TMP/stderr")"
assert_eq "tool 只在呼叫端 PATH：exit 1" "1" "$CODE"
assert_eq "tool 只在呼叫端 PATH：stdout 不印" "" "$OUT"
assert_contains "tool 只在呼叫端 PATH：stderr 指名" "$ERR" "callerOnlyTool"

run "$FAKE_HOME" "$TMP/neither" only22tool
assert_eq "無版本要求＋tool 只在 v22.20.0：exit 0" "0" "$CODE"
assert_contains "無版本要求＋tool 只在 v22.20.0：改選 v22.20.0 而非最高 v24" "$OUT" "/v22.20.0/bin:"
assert_contains "無版本要求＋指定 tool：警告說明選用哪版" "$ERR" "選用 v22.20.0"

run "$FAKE_HOME" "$TMP/neither" only22tool sh
assert_contains "無版本要求＋多個 tool 皆備於 v22.20.0（sh 在系統路徑）：選 v22.20.0" "$OUT" "/v22.20.0/bin:"

printf '#!/bin/sh\n' > "$NODE_ROOT/v20.1.0/bin/only20tool"
chmod +x "$NODE_ROOT/v20.1.0/bin/only20tool"
run "$FAKE_HOME" "$TMP/neither" only22tool only20tool
assert_eq "無版本要求＋沒有任何版本備齊所有 tool：exit 1" "1" "$CODE"
assert_eq "無版本要求＋沒有任何版本備齊：stdout 不印" "" "$OUT"
assert_contains "無版本要求＋沒有任何版本備齊：退回最高版 v24.12.0 並指名缺的 tool" "$ERR" "在 v24.12.0 的 PATH 下找不到 only22tool"
assert_contains "無版本要求＋沒有任何版本備齊：兩個 tool 都指名" "$ERR" "找不到 only20tool"

run "$FAKE_HOME" "$TMP/nvmrc-lts" only22tool
assert_contains "lts/* 判不出＋指定 tool：同樣挑備齊 tool 的版本" "$OUT" "/v22.20.0/bin:"

new_repo req24
printf '24\n' > "$TMP/req24/.nvmrc"
run "$FAKE_HOME" "$TMP/req24" only22tool
assert_eq "有版本要求（24）時不為了 tool 換 major：exit 1" "1" "$CODE"
assert_contains "有版本要求時 tool 缺的版本是被要求的 v24.12.0" "$ERR" "在 v24.12.0 的 PATH 下找不到 only22tool"

run "$FAKE_HOME" "$TMP/nvmrc-full" only22tool
assert_eq "tool 只存在於未選定的版本：exit 1" "1" "$CODE"
assert_eq "tool 找不到：stdout 不印 export" "" "$OUT"
assert_contains "tool 找不到：stderr 指名" "$ERR" "only22tool"

run "$FAKE_HOME" "$TMP/nvmrc-major" sh no-such-tool-xyz
assert_eq "多個 tool 其中之一找不到：exit 1" "1" "$CODE"
assert_contains "多個 tool：只指名找不到的" "$ERR" "no-such-tool-xyz"
assert_not_contains "多個 tool：找得到的不報" "$ERR" "找不到 sh"

EMPTY_HOME="$TMP/empty-home"
mkdir -p "$EMPTY_HOME"
run "$EMPTY_HOME" "$TMP/nvmrc-major"
assert_eq "沒有任何已安裝 node：exit 1" "1" "$CODE"
assert_eq "沒有任何已安裝 node：stdout 不印" "" "$OUT"

run "$FAKE_HOME"
assert_eq "缺 repo 參數：exit 2" "2" "$CODE"
run "$FAKE_HOME" "$TMP/does-not-exist"
assert_eq "repo 不存在：exit 2" "2" "$CODE"

echo "worker-env tests: $PASS_COUNT PASS / $FAIL_COUNT FAIL"
[ "$FAIL_COUNT" -eq 0 ]
