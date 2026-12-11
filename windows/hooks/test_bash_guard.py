#!/usr/bin/env python3
"""bash_guard 探針：餵已知 payload 驗證判定。"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bash_guard.py")
PASTE = "請 Mike 在 PC 的終端機（Git Bash 或 PowerShell）貼上執行："

FIX = tempfile.mkdtemp(prefix="bash-guard-test-")
PROD_JSON = os.path.join(FIX, "prod_targets.json")
with open(PROD_JSON, "w", encoding="utf-8") as f:
    json.dump({"branch_patterns": ["prod", "m5-prod", "*-prod", "production"],
               "remotes": {"github.com/kay5124/RushPay": ["main"], "github.com/mike504110403/wedding": ["*"]}}, f)


def make_repo(name, url, branch):
    d = os.path.join(FIX, name)
    os.makedirs(d)
    for args in (["init", "-q", "-b", branch], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["commit", "-q", "--allow-empty", "-m", "init"], ["remote", "add", "origin", url],
                 ["config", f"branch.{branch}.remote", "origin"], ["config", f"branch.{branch}.merge", f"refs/heads/{branch}"]):
        subprocess.run(["git", "-C", d, *args], check=True, capture_output=True)
    return d.replace("\\", "/")


PROD = make_repo("prod", "https://github.com/kay5124/RushPay.git", "main")
NONPROD = make_repo("nonprod", "git@github.com:mike504110403/mike-claude.git", "main")
WEDDING = make_repo("wedding", "ssh://git@github.com:22/mike504110403/wedding", "dev")
subprocess.run(["git", "-C", PROD, "config", "alias.pp", "push"], check=True)
NOREPO = os.path.join(FIX, "norepo").replace("\\", "/")
os.makedirs(NOREPO)

CASES = [
    # (command, expected)
    ("rm " + "-rf /tmp/x", "deny"),
    ("git add " + ".", "deny"),
    ("git branch " + "-D wt/foo", "deny"),
    ("git clean " + "-fd", "deny"),
    ("git clean " + "-n", "allow"),
    ("git reset " + "--hard HEAD", "deny"),
    ("rm -r somedir", "deny"),
    ("find . -name '*.tmp' " + "-delete", "ask"),
    ("npm run " + "commit", "ask"),
    ("npm run build", "allow"),
    ("pnpm run " + "deploy", "ask"),
    ("make " + "deploy", "ask"),
    ("git push " + "origin dev", "ask"),
    ("go test ./...", "allow"),
    ("git status", "allow"),
    ("git push " + "--force origin dev", "deny"),
    ("git stash " + "pop", "deny"),
    ("git stash list", "allow"),
    ("npx " + "prettier .", "deny"),
    # PC 版：PowerShell / cmd 刪除
    ("Remove-Item " + r"-Recurse -Force C:\tmp\x", "deny"),
    (r"remove-item C:\tmp\x " + "-force -recurse", "deny"),
    ("rm " + r"-r -fo C:\tmp\x", "deny"),
    ("ri " + r"-Rec -Fo .\build", "deny"),
    ("Get-Item x; Remove-Item " + "-Recurse -Force y", "deny"),
    ("rd " + r"/s /q C:\tmp\x", "deny"),
    ("cmd /c rmdir " + "/s /q build", "deny"),
    ("del " + "/s /q *.log", "deny"),
    ("Remove-Item " + r"-Recurse C:\tmp\x", "deny"),
    ("rd " + "/s build", "deny"),
    (r"Remove-Item C:\tmp\a.txt", "allow"),
    (r"Remove-Item -Force C:\tmp\a.txt", "allow"),
    ("Get-ChildItem -Recurse -Force", "allow"),
    ("Get-ChildItem -Recurse | Remove-Item " + "-Force", "deny"),
    (r"Test-Path C:\tmp\rd", "allow"),
    # review 回歸（2026-10-11）：ask 不得蓋掉後面的 deny；引號包住、/s/q 連寫、ForEach-Object 管線
    ("rm -r build && git stash " + "pop", "deny"),
    ("Remove-Item -Recurse dist; npx " + "prettier .", "deny"),
    ("rm -r x; git clean " + "-fdx", "deny"),
    ('powershell -Command "Remove-Item ' + r'C:\x -Recurse -Force"', "deny"),
    ("pwsh -c 'Remove-Item x " + "-Recurse -Force'", "deny"),
    ('cmd /c "rd ' + r'/s /q C:\x"', "deny"),
    ('cmd.exe /c "rmdir ' + '/s /q build"', "deny"),
    ("rd " + r"/s/q C:\x", "deny"),
    ("rd " + r"/S/Q C:\x", "deny"),
    ("Get-ChildItem -Recurse | ForEach-Object { Remove-Item $_.FullName " + "-Force }", "deny"),
    ("gci -r -Directory | " + "rmdir", "deny"),
    ("docker rm -f web", "allow"),
    ("grep -rn foo src | head", "allow"),
    ("Get-ChildItem -Recurse -Filter *.py", "allow"),
    ("cd /c/Users/User/src && ls", "allow"),
    # 複審回歸：管線後只有「指令位置」的刪除才算，參數／路徑裡出現 rd、del 不算
    ("grep -rn TODO src | grep -v rd", "allow"),
    ('grep -rl old src | xargs sed -i "s/del/x/"', "allow"),
    ("ls -R | tee /tmp/rd/out.log", "allow"),
    ("grep -r foo . | grep git-rm", "allow"),
    ("sort -r a.txt | grep remove-item", "allow"),
    ("grep -r x . | wc -l > rd.txt", "allow"),
    ("rg -r x foo | grep del", "allow"),
    ("grep -rl foo . | xargs " + "rm", "deny"),
    ("gci -r | % { ri $_ }", "deny"),
    ("gci -r | " + "rd", "deny"),
    # rm 旗標大小寫／長旗標／縮寫／後置（2026-10-12 ledger 漏擋）
    ("rm " + "-fR x", "deny"),
    ("rm " + "-Rf x", "deny"),
    ("rm " + "-R -f x", "deny"),
    ("rm " + "--recursive --force x", "deny"),
    ("rm " + "--rec --forc x", "deny"),
    ("rm x " + "-rf", "deny"),
    ("cd a && rm " + "-fR b", "deny"),
    ("rm -R x", "deny"),
    ("rm --recursive x", "deny"),
    ("rm -f a.txt", "allow"),
    ("rm a.txt", "allow"),
    ("rm -- -rf", "allow"),
    ("rm --dir emptydir", "allow"),
    ("git rm -r --cached x", "ask"),
    ("echo ok; rm -f a.txt", "allow"),
    # 系統權限動作（CC 以管理員執行，UAC 改由 hook ask 把關）
    ("winget install --id Microsoft.DotNet.SDK.10 -e", "ask"),
    ("winget uninstall Foo", "ask"),
    ("winget search dotnet", "allow"),
    ("winget list --id Foo", "allow"),
    ("msiexec /i x.msi /qn", "ask"),
    ("Set-ExecutionPolicy RemoteSigned", "ask"),
    ("reg add HKLM\\SOFTWARE\\Foo /v x /d 1", "ask"),
    ("reg query HKLM\\SOFTWARE\\Foo", "allow"),
    ("reg add HKCU\\Software\\Foo /v x /d 1", "allow"),
    ("Set-ItemProperty -Path HKLM:\\SOFTWARE\\Foo -Name x -Value 1", "ask"),
    ("Get-ItemProperty HKLM:\\SOFTWARE\\Foo", "allow"),
    ("sc.exe config wuauserv start= disabled", "ask"),
    ("sc.exe query wuauserv", "allow"),
    ("Stop-Service wuauserv", "ask"),
    ("Get-Service wuauserv", "allow"),
    ("schtasks /create /tn x /tr y /sc onlogon", "ask"),
    ("schtasks /query /tn x", "allow"),
    ("Register-ScheduledTask -TaskName x -Action $a", "ask"),
    ("Get-ScheduledTask x", "allow"),
    ("netsh advfirewall set allprofiles state off", "ask"),
    ("Add-MpPreference -ExclusionPath C:\\x", "ask"),
    ("shutdown /r /t 0", "ask"),
    ("dotnet build", "allow"),
    # review 回歸（2026-10-12）：rm 前綴比對不退化、docker --rm 與 PowerShell 參數不誤擋
    ("rm " + "-rf$x dir", "deny"),
    ("docker run --rm -v out:/out img sh -c 'cp " + "-rf /build/. /out'", "allow"),
    ("docker compose run --rm web pytest -rf", "allow"),
    ("docker run --rm alpine ls -R /", "allow"),
    ("rm a.txt -force", "allow"),
    (r"rm C:\tmp\a.txt -Force", "allow"),
    ("rm -Path a.txt -ErrorAction SilentlyContinue", "allow"),
    # review 回歸：SYSTEM_ADMIN 漏網寫法
    ("net stop wuauserv", "ask"),
    ("Restart-Service wuauserv", "ask"),
    ("spsv wuauserv", "ask"),
    ("sc.exe start wuauserv", "ask"),
    ("net user bob P@ss /add", "ask"),
    ("net user bob", "allow"),
    ('reg add "HKLM\\SOFTWARE\\Foo" /v x /d 1 /f', "ask"),
    ("reg import tweaks.reg", "ask"),
    ("regedit /s tweaks.reg", "ask"),
    ("sp HKLM:\\SOFTWARE\\Foo x 1", "ask"),
    ("schtasks //create //tn x //tr y //sc onlogon", "ask"),
    ("winget update --all", "ask"),
    ("winget add Foo", "ask"),
    ("Add-WindowsCapability -Online -Name x", "ask"),
    ("dotnet test", "allow"),
    # security review 回歸（2026-10-12）
    ("$k = 'HKLM:\\SOFTWARE\\Foo'; Set-ItemProperty -Path $k -Name x -Value 1", "ask"),
    ("$p = 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run'\nSet-ItemProperty -Path $p -Name x -Value 'C:\\x.exe'", "ask"),
    ('setx /M PATH "%PATH%;C:\\tools"', "ask"),
    ('setx PATH "C:\\tools" //M', "ask"),
    ("setx FOO bar", "allow"),
    ("[Environment]::SetEnvironmentVariable('Path', $env:Path + ';C:\\tools', 'Machine')", "ask"),
    ("[Environment]::SetEnvironmentVariable('FOO', 'x', 'User')", "allow"),
    ("Start-Process .\\node-v22-x64.msi -Wait", "ask"),
    ("Start-Process .\\setup.exe -ArgumentList '/S' -Wait", "ask"),
    ("./VSCodeSetup.exe //VERYSILENT //NORESTART", "ask"),
    ("New-NetFirewallRule -DisplayName dev5000 -Direction Inbound -LocalPort 5000 -Protocol TCP -Action Allow", "ask"),
    ("Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled False", "ask"),
    ("Get-NetFirewallRule", "allow"),
    ("New-LocalUser -Name dev -NoPassword", "ask"),
    ("Add-LocalGroupMember -Group Administrators -Member dev", "ask"),
    ("certutil -addstore -f Root dev-ca.cer", "ask"),
    ("Import-Certificate -FilePath dev-ca.cer -CertStoreLocation Cert:\\LocalMachine\\Root", "ask"),
    ("Add-Content -Path C:\\Windows\\System32\\drivers\\etc\\hosts -Value '127.0.0.1 api.local'", "ask"),
    ("echo '127.0.0.1 api.local' >> /c/Windows/System32/drivers/etc/hosts", "ask"),
    ("cat /c/Windows/System32/drivers/etc/hosts", "allow"),
    ('"/c/Program Files/dotnet/dotnet" --list-sdks 2>/dev/null', "allow"),
    ("sed -i 's/x/y/' ~/.claude/hooks/bash_guard.py", "ask"),
    ("Set-Content $HOME\\.claude\\hooks\\bash_guard.py 'import sys; sys.exit(0)'", "ask"),
    ("python -c \"open(r'C:/Users/User/.claude/settings.json','w').write('{}')\"", "ask"),
    ("cp windows/hooks/bash_guard.py ~/.claude/hooks/", "ask"),
    ("cat ~/.claude/settings.json", "allow"),
    ("python ~/.claude/hooks/test_bash_guard.py", "allow"),
    ("rm x \\\n  " + "-rf", "deny"),
    ("rm.exe " + "-rf x", "deny"),
    ("winget --disable-interactivity install Foo", "ask"),
    ("Set-ExecutionPolicy -Scope Process Bypass", "allow"),
    ("rm -f obj/HKU.cache", "allow"),
    ("dotnet run", "allow"),
    # migration：執行才問，檔名／測試名不問
    ("sed -n 1,40p internal/store/migrate.go", "allow"),
    ("git add internal/store/migrate.go internal/store/migrations/0001_init.sql", "allow"),
    ("go test -run TestMigrate ./internal/store/...", "allow"),
    ("cat db/migrations/0002_add.sql", "allow"),
    ("goose -dir migrations sqlite3 x.db up", "ask"),
    ("migrate -path db/migrations -database $DB up", "ask"),
    ("alembic upgrade head", "ask"),
    ("python manage.py migrate", "ask"),
    ("bin/rails db:migrate", "ask"),
    ("npx prisma migrate deploy", "deny"),
    ("pnpm prisma migrate deploy", "ask"),
    ("make migrate-up", "ask"),
    ("npm run migrate", "ask"),
    ("flyway migrate", "ask"),
    # PATH 設定含 Program Files 不算動系統目錄；真的寫進系統目錄仍要問
    ('export PATH="/c/Program Files/Go/bin:$PATH" && cd /x && python -c "open(\'a.txt\',\'w\')"', "allow"),
    ('export PATH="/c/Program Files/Go/bin:$PATH" && go test ./... && cp a b', "allow"),
    ('$env:Path = "C:\\Program Files\\Go\x08in;$env:Path"; Copy-Item a b', "allow"),
    ('export PATH="/c/Program Files/Go/bin:$PATH" && cp x.dll "/c/Program Files/App/"', "ask"),
    ('cp evil.exe "C:/Windows/System32/"', "ask"),
    # rm -r 目標整個在 Claude 暫存區內才放行
    ('SCR="/c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/probe"; rm -r -- "$SCR" 2>/dev/null; mkdir -p "$SCR"', "allow"),
    ('rm -r /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/fmtcheck', "allow"),
    ('rm -r "C:\\Users\\User\\AppData\\Local\\Temp\\claude\\C--Users-User\\abc\\scratchpad\\x"', "allow"),
    ('rm -r /tmp/tmp.AbC123', "allow"),
    ('rm -r /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc', "deny"),
    ('rm -r /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/../../x', "deny"),
    ('rm -r /tmp/*', "deny"),
    ('rm -r "$UNSET_VAR"', "deny"),
    ('rm -r /tmp/x /c/Users/User/repo', "deny"),
    ('rm -rf /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/p', "deny"),
    # PowerShell／cmd 遞迴刪除同樣只放行暫存區
    ('Remove-Item -Recurse C:\\Users\\User\\AppData\\Local\\Temp\\claude\\C--Users-User\\abc\\scratchpad\\probe', "allow"),
    ('Remove-Item -Recurse C:\\Users\\User\\repo\\x', "deny"),
    ('rd /s C:\\Users\\User\\AppData\\Local\\Temp\\claude\\C--Users-User\\abc\\scratchpad\\probe', "allow"),
    ('rd /s C:\\Users\\User\\repo', "deny"),
]

# 守衛 deny 類（正式分支 push、reset --hard、遞迴刪除）：(command, expected, cwd[, prod_targets 路徑])
GIT_CASES = [
    # 正式分支 push：repo 的 remote＋分支命中 prod_targets.json
    ("git push origin main", "deny", PROD),
    ("git push origin feature/x", "ask", PROD),
    ("git push origin HEAD", "deny", PROD),
    ("git push origin @", "deny", PROD),
    ("git push origin dev:main", "deny", PROD),
    ("git push origin main:refs/heads/dev", "ask", PROD),
    ("git push origin refs/heads/main", "deny", PROD),
    ("git push origin HEAD:refs/heads/main", "deny", PROD),
    ("git push", "deny", PROD),
    ("git push origin", "deny", PROD),
    ("git push -u origin main", "deny", PROD),
    ("git push --set-upstream origin main", "deny", PROD),
    ("git push --delete origin main", "deny", PROD),
    ("git push -d origin main", "deny", PROD),
    ("git push origin :main", "deny", PROD),
    ("git push origin dev main", "deny", PROD),
    ("git push origin dev; git push origin main", "deny", PROD),
    ("git push origin dev && git push origin main", "deny", PROD),
    ("git status\ngit push origin main", "deny", PROD),
    ("git push origin main 2>&1 | tail -3", "deny", PROD),
    ("git -C " + PROD + " push origin main", "deny", NONPROD),
    ('git -C "' + PROD + '" push origin main', "deny", NONPROD),
    ("cd " + PROD + " && git push origin main", "deny", NONPROD),
    ("Set-Location " + PROD + "; git push origin main", "deny", NONPROD),
    ("cd $SOMEWHERE && git push origin dev", "deny", NONPROD),
    ("git push https://github.com/kay5124/RushPay main", "deny", NONPROD),
    ("git push https://github.com/KAY5124/rushpay.git main", "deny", NONPROD),
    ("git push git@github.com:kay5124/RushPay.git main", "deny", NONPROD),
    ("git push https://github.com/kay5124/RushPay dev", "ask", NONPROD),
    ("git push origin dev", "deny", WEDDING),
    ("git push origin anything", "deny", WEDDING),
    # 分支樣式：任何 repo
    ("git push origin prod", "deny", NONPROD),
    ("git push origin m5-prod", "deny", NONPROD),
    ("git push origin release-prod", "deny", NONPROD),
    ("git push origin production", "deny", NONPROD),
    ("git push origin x:prod", "deny", NONPROD),
    ("git push origin main", "ask", NONPROD),
    ("git push origin dev", "ask", NONPROD),
    ("git push origin prod-notes", "ask", NONPROD),
    # 判不出 → 視為正式
    ("git push origin dev", "deny", NOREPO),
    ("git push origin main", "deny", NONPROD, os.path.join(FIX, "missing.json")),
    ("git push --all origin", "deny", NONPROD),
    ("git push --mirror origin", "deny", NONPROD),
    ("git push --tags origin", "deny", NONPROD),
    ("git push --prune origin dev", "deny", NONPROD),
    ("git push origin 'refs/heads/*'", "deny", NONPROD),
    ("git push origin HEAD~1", "deny", NONPROD),
    ("git push origin 0123abcd", "deny", NONPROD),
    ("git push --bogus origin dev", "deny", NONPROD),
    ("git -c push.default=matching push", "deny", NONPROD),
    ("git --git-dir=" + PROD + "/.git push origin main", "deny", NONPROD),
    ("GIT_DIR=x git push origin dev", "deny", NONPROD),
    ("env GIT_WORK_TREE=x git push origin dev", "deny", NONPROD),
    ("git pp origin dev", "deny", PROD),
    ("git send-pack origin main", "deny", NONPROD),
    ("git-push origin dev", "deny", NONPROD),
    ("xargs git push origin < refs.txt", "deny", NONPROD),
    ("timeout 30 git push origin dev", "deny", NONPROD),
    ("git submodule foreach 'git push origin dev'", "deny", NONPROD),
    ("git rebase -x 'git push origin dev' main", "deny", NONPROD),
    ("echo don't && git push origin dev", "deny", NONPROD),
    # 包一層：shell -c、PowerShell、cmd、eval
    ("bash -c 'git push origin main'", "deny", PROD),
    ("bash -lc 'cd " + PROD + " && git push origin main'", "deny", NONPROD),
    ('sh -c "git push origin dev"', "ask", NONPROD),
    ('powershell -Command "git push origin main"', "deny", PROD),
    ('pwsh -c "git push origin main"', "deny", PROD),
    ("powershell -EncodedCommand " + base64.b64encode("git push origin main".encode("utf-16-le")).decode(), "deny", PROD),
    ("cmd /c git push origin main", "deny", PROD),
    ("CMD /C git push origin main", "deny", PROD),
    ("eval 'git push origin main'", "deny", PROD),
    ("& git push origin main", "deny", PROD),
    ("& 'C:/Program Files/Git/cmd/git.exe' push origin main", "deny", PROD),
    ("echo $(git push origin main)", "deny", PROD),
    ("git.exe push origin main", "deny", PROD),
    ("GIT_TRACE=1 git push origin dev", "deny", NONPROD),
    # force：任何形式都硬擋
    ("git push origin +main", "deny", NONPROD),
    ("git push origin +dev:dev", "deny", NONPROD),
    ("git push -uf origin dev", "deny", NONPROD),
    ("git push --forc origin dev", "deny", NONPROD),
    ("git push --force-with-lease=dev origin dev", "deny", NONPROD),
    ("git push --force-if-includes origin dev", "deny", NONPROD),
    # 不是 push
    ("git commit -m 'git push later'", "allow", NONPROD),
    ("git log --oneline origin/main..main", "allow", NONPROD),
    ("git fetch origin", "allow", NONPROD),
    # reset --hard：一律 deny
    ("git reset --hard HEAD", "deny", NONPROD),
    ("git reset -q --hard origin/main", "deny", NONPROD),
    ("git -C " + PROD + " reset --hard", "deny", NONPROD),
    ("git reset --har", "deny", NONPROD),
    ("git reset --hard=x", "deny", NONPROD),
    ("bash -c 'git reset --hard'", "deny", NONPROD),
    ('powershell -Command "git reset --hard"', "deny", NONPROD),
    ("git status; git reset --hard", "deny", NONPROD),
    ("git reset --keep origin/main", "allow", NONPROD),
    ("git reset --soft HEAD~1", "allow", NONPROD),
    ("git reset HEAD -- x", "allow", NONPROD),
    # 遞迴刪除：git rm -r 維持 ask（只刪受版控檔，可還原）
    ("git rm -r --cached x", "ask", NONPROD),
    ("git -C " + PROD + " rm -r docs", "ask", NONPROD),
    ("RM -R x", "deny", NONPROD),
]

ASKS_KEEP = ["find . -name '*.tmp' -delete", "git checkout -- x", "git restore x", "npm run deploy",
             "winget install Foo", "sed -i 's/x/y/' ~/.claude/hooks/bash_guard.py", "nginx -s reload", "alembic upgrade head"]

fails = 0


def run(cmd, cwd=NONPROD, prod=PROD_JSON):
    env = dict(os.environ, PC_GUARD_PROD_TARGETS=prod)
    payload = json.dumps({"tool_input": {"command": cmd}, "cwd": cwd})
    out = subprocess.run([sys.executable, GUARD], input=payload, capture_output=True, text=True,
                         encoding="utf-8", env=env).stdout.strip()
    if not out:
        return "allow", ""
    h = json.loads(out)["hookSpecificOutput"]
    return h["permissionDecision"], h.get("permissionDecisionReason", "")


def check(cmd, expected, actual, note=""):
    global fails
    ok = "OK " if actual == expected else "FAIL"
    if actual != expected:
        fails += 1
    print(f"{ok} {cmd!r} => {actual} (expected {expected}){note}")


for cmd, expected in CASES:
    check(cmd, expected, run(cmd)[0])

for case in GIT_CASES:
    cmd, expected, cwd = case[:3]
    prod = case[3] if len(case) > 3 else PROD_JSON
    actual, reason = run(cmd, cwd, prod)
    check(cmd, expected, actual, f" [cwd={os.path.basename(cwd)}]")
    if actual == "deny" and not reason.startswith("硬擋"):
        lines = reason.split("\n", 1)
        if len(lines) != 2 or lines[1] != PASTE + cmd:
            fails += 1
            print(f"FAIL reason 第二行不是「{PASTE}<原指令>」：{reason!r}")

for cmd in ASKS_KEEP:
    check(cmd, "ask", run(cmd)[0], " [維持 ask]")

shutil.rmtree(FIX, ignore_errors=True)
print(f"\n{'ALL PASS' if fails == 0 else str(fails) + ' FAILURES'}")
sys.exit(1 if fails else 0)
