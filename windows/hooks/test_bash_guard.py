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
FEAT = make_repo("feat", "https://github.com/kay5124/RushPay.git", "main")
subprocess.run(["git", "-C", FEAT, "checkout", "-q", "-b", "feat"], check=True)
REDIR = make_repo("redir", "https://github.com/kay5124/RushPay.git", "feat")
subprocess.run(["git", "-C", REDIR, "config", "remote.origin.push", "refs/heads/feat:refs/heads/main"], check=True)
subprocess.run(["git", "-C", REDIR, "config", "url.https://github.com/kay5124/.insteadOf", "gh:"], check=True)
NOREPO = os.path.join(FIX, "norepo").replace("\\", "/")
os.makedirs(NOREPO)

CASES = [
    # (command, expected)
    ("rm " + "-rf /tmp/x", "hard"),
    ("git add " + ".", "hard"),
    ("git branch " + "-D wt/foo", "hard"),
    ("git clean " + "-fd", "hard"),
    ("git clean " + "-n", "allow"),
    ("git reset " + "--hard HEAD", "paste"),
    ("rm -r somedir", "paste"),
    ("find . -name '*.tmp' " + "-delete", "paste"),
    ("npm run " + "commit", "ask"),
    ("npm run build", "allow"),
    ("pnpm run " + "deploy", "ask"),
    ("make " + "deploy", "ask"),
    ("git push " + "origin dev", "ask"),
    ("go test ./...", "allow"),
    ("git status", "allow"),
    ("git push " + "--force origin dev", "hard"),
    ("git stash " + "pop", "hard"),
    ("git stash list", "allow"),
    ("npx " + "prettier .", "hard"),
    # PC 版：PowerShell / cmd 刪除
    ("Remove-Item " + r"-Recurse -Force C:\tmp\x", "hard"),
    (r"remove-item C:\tmp\x " + "-force -recurse", "hard"),
    ("rm " + r"-r -fo C:\tmp\x", "hard"),
    ("ri " + r"-Rec -Fo .\build", "hard"),
    ("Get-Item x; Remove-Item " + "-Recurse -Force y", "hard"),
    ("rd " + r"/s /q C:\tmp\x", "hard"),
    ("cmd /c rmdir " + "/s /q build", "hard"),
    ("del " + "/s /q *.log", "hard"),
    ("Remove-Item " + r"-Recurse C:\tmp\x", "paste"),
    ("rd " + "/s build", "paste"),
    (r"Remove-Item C:\tmp\a.txt", "allow"),
    (r"Remove-Item -Force C:\tmp\a.txt", "allow"),
    ("Get-ChildItem -Recurse -Force", "allow"),
    ("Get-ChildItem -Recurse | Remove-Item " + "-Force", "paste"),
    (r"Test-Path C:\tmp\rd", "allow"),
    # review 回歸（2026-10-11）：ask 不得蓋掉後面的 deny；引號包住、/s/q 連寫、ForEach-Object 管線
    ("rm -r build && git stash " + "pop", "hard"),
    ("Remove-Item -Recurse dist; npx " + "prettier .", "hard"),
    ("rm -r x; git clean " + "-fdx", "hard"),
    ('powershell -Command "Remove-Item ' + r'C:\x -Recurse -Force"', "hard"),
    ("pwsh -c 'Remove-Item x " + "-Recurse -Force'", "hard"),
    ('cmd /c "rd ' + r'/s /q C:\x"', "hard"),
    ('cmd.exe /c "rmdir ' + '/s /q build"', "hard"),
    ("rd " + r"/s/q C:\x", "hard"),
    ("rd " + r"/S/Q C:\x", "hard"),
    ("Get-ChildItem -Recurse | ForEach-Object { Remove-Item $_.FullName " + "-Force }", "paste"),
    ("gci -r -Directory | " + "rmdir", "paste"),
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
    ("grep -rl foo . | xargs " + "rm", "paste"),
    ("gci -r | % { ri $_ }", "paste"),
    ("gci -r | " + "rd", "paste"),
    # rm 旗標大小寫／長旗標／縮寫／後置（2026-10-12 ledger 漏擋）
    ("rm " + "-fR x", "hard"),
    ("rm " + "-Rf x", "hard"),
    ("rm " + "-R -f x", "hard"),
    ("rm " + "--recursive --force x", "hard"),
    ("rm " + "--rec --forc x", "hard"),
    ("rm x " + "-rf", "hard"),
    ("cd a && rm " + "-fR b", "hard"),
    ("rm -R x", "paste"),
    ("rm --recursive x", "paste"),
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
    ("rm " + "-rf$x dir", "hard"),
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
    ("rm x \\\n  " + "-rf", "hard"),
    ("rm.exe " + "-rf x", "hard"),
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
    ("npx prisma migrate deploy", "hard"),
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
    ('rm -r /tmp/tmp.AbC123', "paste"),
    ('rm -r /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc', "paste"),
    ('rm -r /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/../../x', "paste"),
    ('rm -r /tmp/*', "paste"),
    ('rm -r "$UNSET_VAR"', "paste"),
    ('rm -r /tmp/x /c/Users/User/repo', "paste"),
    ('rm -rf /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/p', "hard"),
    # PowerShell／cmd 遞迴刪除同樣只放行暫存區
    ('Remove-Item -Recurse C:\\Users\\User\\AppData\\Local\\Temp\\claude\\C--Users-User\\abc\\scratchpad\\probe', "allow"),
    ('Remove-Item -Recurse C:\\Users\\User\\repo\\x', "paste"),
    ('rd /s C:\\Users\\User\\AppData\\Local\\Temp\\claude\\C--Users-User\\abc\\scratchpad\\probe', "allow"),
    ('rd /s C:\\Users\\User\\repo', "paste"),
    # find -delete：起點全在暫存區才放行，其餘同遞迴刪除
    ("find /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/x -name '*.tmp' -delete", "allow"),
    ("find src /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/x -delete", "paste"),
    # 資料（引號內、heredoc 內文、註解）提到 deny 類字樣也擋：fail-closed，commit 訊息改用 -F 檔案、搜尋樣式改寫
    ('git commit -m "fix: rm -r build dir"', "paste"),
    ('git commit -m "chore: Remove-Item -Recurse dist"', "paste"),
    ("cat > notes.md <<'EOF'\nrm -r build\nEOF", "paste"),
    # 硬擋掃原文（不比改版前鬆）：heredoc 內文出現 rm -rf 照樣硬擋
    ("cat > notes.md <<'EOF'\nrm -rf x\nEOF", "hard"),
    ("# rm -r build", "paste"),
    # 但會被執行的照算：shell -c、管線餵 shell、$() 指令替換、heredoc 餵 shell
    ('echo "rm -r build" | bash', "paste"),
    ('git commit -m "$(rm -r build)"', "paste"),
    ("cat <<'EOF' | bash\nrm -r build\nEOF", "paste"),
    ("cat <<EOF\n$(rm -r build)\nEOF", "paste"),
    ('bash -c "rm -r build"', "paste"),
]

# 守衛 deny 類（正式分支 push、reset --hard、遞迴刪除）：(command, expected, cwd[, prod_targets 路徑])
GIT_CASES = [
    # 正式分支 push：repo 的 remote＋分支命中 prod_targets.json
    ("git push origin main", "paste", PROD),
    ("git push origin feature/x", "ask", PROD),
    ("git push origin HEAD", "paste", PROD),
    ("git push origin @", "paste", PROD),
    ("git push origin dev:main", "paste", PROD),
    ("git push origin main:refs/heads/dev", "ask", PROD),
    ("git push origin refs/heads/main", "paste", PROD),
    ("git push origin HEAD:refs/heads/main", "paste", PROD),
    ("git push", "paste", PROD),
    ("git push origin", "paste", PROD),
    ("git push -u origin main", "paste", PROD),
    ("git push --set-upstream origin main", "paste", PROD),
    ("git push --delete origin main", "paste", PROD),
    ("git push -d origin main", "paste", PROD),
    ("git push origin :main", "paste", PROD),
    ("git push origin dev main", "paste", PROD),
    ("git push origin dev; git push origin main", "paste", PROD),
    ("git push origin dev && git push origin main", "paste", PROD),
    ("git status\ngit push origin main", "paste", PROD),
    ("git push origin main 2>&1 | tail -3", "paste", PROD),
    ("git -C " + PROD + " push origin main", "paste", NONPROD),
    ('git -C "' + PROD + '" push origin main', "paste", NONPROD),
    ("cd " + PROD + " && git push origin main", "paste", NONPROD),
    ("Set-Location " + PROD + "; git push origin main", "paste", NONPROD),
    ("cd $SOMEWHERE && git push origin dev", "paste", NONPROD),
    ("git push https://github.com/kay5124/RushPay main", "paste", NONPROD),
    ("git push https://github.com/KAY5124/rushpay.git main", "paste", NONPROD),
    ("git push git@github.com:kay5124/RushPay.git main", "paste", NONPROD),
    ("git push https://github.com/kay5124/RushPay dev", "ask", NONPROD),
    ("git push origin dev", "paste", WEDDING),
    ("git push origin anything", "paste", WEDDING),
    # 分支樣式：任何 repo
    ("git push origin prod", "paste", NONPROD),
    ("git push origin m5-prod", "paste", NONPROD),
    ("git push origin release-prod", "paste", NONPROD),
    ("git push origin production", "paste", NONPROD),
    ("git push origin x:prod", "paste", NONPROD),
    ("git push origin main", "ask", NONPROD),
    ("git push origin dev", "ask", NONPROD),
    ("git push origin prod-notes", "ask", NONPROD),
    # 判不出 → 視為正式
    ("git push origin dev", "paste", NOREPO),
    ("git push origin main", "paste", NONPROD, os.path.join(FIX, "missing.json")),
    ("git push --all origin", "paste", NONPROD),
    ("git push --mirror origin", "paste", NONPROD),
    ("git push --tags origin", "paste", NONPROD),
    ("git push --prune origin dev", "paste", NONPROD),
    ("git push origin 'refs/heads/*'", "paste", NONPROD),
    ("git push origin HEAD~1", "paste", NONPROD),
    ("git push origin 0123abcd", "paste", NONPROD),
    ("git push --bogus origin dev", "paste", NONPROD),
    ("git -c push.default=matching push", "paste", NONPROD),
    ("git --git-dir=" + PROD + "/.git push origin main", "paste", NONPROD),
    ("GIT_DIR=x git push origin dev", "paste", NONPROD),
    ("env GIT_WORK_TREE=x git push origin dev", "paste", NONPROD),
    ("git pp origin dev", "paste", PROD),
    ("git send-pack origin main", "paste", NONPROD),
    ("git-push origin dev", "paste", NONPROD),
    ("xargs git push origin < refs.txt", "paste", NONPROD),
    ("timeout 30 git push origin dev", "ask", NONPROD),
    ("git submodule foreach 'git push origin dev'", "paste", NONPROD),
    ("git rebase -x 'git push origin dev' main", "paste", NONPROD),
    ("echo don't && git push origin dev", "paste", NONPROD),
    # 包一層：shell -c、PowerShell、cmd、eval
    ("bash -c 'git push origin main'", "paste", PROD),
    ("bash -lc 'cd " + PROD + " && git push origin main'", "paste", NONPROD),
    ('sh -c "git push origin dev"', "ask", NONPROD),
    ('powershell -Command "git push origin main"', "paste", PROD),
    ('pwsh -c "git push origin main"', "paste", PROD),
    ("powershell -EncodedCommand " + base64.b64encode("git push origin main".encode("utf-16-le")).decode(), "paste", PROD),
    ("cmd /c git push origin main", "paste", PROD),
    ("CMD /C git push origin main", "paste", PROD),
    ("eval 'git push origin main'", "paste", PROD),
    ("& git push origin main", "paste", PROD),
    ("& 'C:/Program Files/Git/cmd/git.exe' push origin main", "paste", PROD),
    ("echo $(git push origin main)", "paste", PROD),
    ("git.exe push origin main", "paste", PROD),
    ("GIT_TRACE=1 git push origin dev", "paste", NONPROD),
    # force：任何形式都硬擋
    ("git push origin +main", "hard", NONPROD),
    ("git push origin +dev:dev", "hard", NONPROD),
    ("git push -uf origin dev", "hard", NONPROD),
    ("git push --forc origin dev", "paste", NONPROD),
    ("git push --force-with-lease=dev origin dev", "hard", NONPROD),
    ("git push --force-if-includes origin dev", "hard", NONPROD),
    # 資料提到 git push／reset --hard 也擋（fail-closed）；真的不是 push 的照常放行
    ("git commit -m 'git push later'", "paste", NONPROD),
    ('echo "git push origin main"', "paste", PROD),
    ('grep -rn "git push" .', "paste", PROD),
    ('gh pr create --body "merge then git push origin main"', "paste", PROD),
    ('git commit -m "docs: git reset --hard explained"', "paste", NONPROD),
    ("git commit -F - <<'EOF'\ngit push origin main\ngit reset --hard\nEOF", "paste", PROD),
    ("# git push origin main", "paste", PROD),
    # heredoc 餵 shell、內嵌程式碼照算
    ("bash <<'EOF'\ngit push origin main\nEOF", "paste", PROD),
    ('python -c "import subprocess; subprocess.run([\'git\', \'push\', \'origin\', \'main\'])"', "paste", PROD),
    ('node -e "require(\'child_process\').execSync(\'git reset --hard\')"', "paste", NONPROD),
    # 工作目錄追不到、環境變數改 repo → 判不出
    ("(cd " + PROD + " && git push origin main)", "paste", NONPROD),
    ("pushd " + NONPROD + " && popd && git push origin dev", "paste", PROD),
    ("Push-Location " + PROD + "; git push origin main", "paste", NONPROD),
    ("cd - && git push origin dev", "paste", NONPROD),
    ("export GIT_DIR=" + PROD + "/.git; git push origin dev", "paste", NONPROD),
    ('$env:GIT_DIR="' + PROD + '/.git"; git push origin dev', "paste", NONPROD),
    ("export GIT_DIR=x; bash -c 'git push origin dev'", "paste", NONPROD),
    ("git -c alias.zz=push zz origin dev", "paste", NONPROD),
    ("powershell -ec " + base64.b64encode("git push origin main".encode("utf-16-le")).decode(), "paste", PROD),
    ('powershell -ExecutionPolicy Bypass -Command "git push origin main"', "paste", PROD),
    ('powershell -ex Bypass -c "git push origin main"', "paste", PROD),
    ('Invoke-Expression -Command "git push origin main"', "paste", PROD),
    ('Start-Process git -ArgumentList "push origin dev"', "paste", NONPROD),
    ("nohup git push origin dev", "ask", NONPROD),
    ("find . -name x -exec git push origin dev \\;", "paste", NONPROD),
    ("git log --oneline origin/main..main", "allow", NONPROD),
    ("git fetch origin", "allow", NONPROD),
    # reset --hard：一律 deny
    ("git reset --hard HEAD", "paste", NONPROD),
    ("git reset -q --hard origin/main", "paste", NONPROD),
    ("git -C " + PROD + " reset --hard", "paste", NONPROD),
    ("git reset --har", "paste", NONPROD),
    ("git reset --hard=x", "paste", NONPROD),
    ("bash -c 'git reset --hard'", "paste", NONPROD),
    ('powershell -Command "git reset --hard"', "paste", NONPROD),
    ("git status; git reset --hard", "paste", NONPROD),
    ("git reset --keep origin/main", "allow", NONPROD),
    ("git reset --soft HEAD~1", "allow", NONPROD),
    ("git reset HEAD -- x", "allow", NONPROD),
    # 遞迴刪除：git rm -r 維持 ask（只刪受版控檔，可還原）
    ("git rm -r --cached x", "ask", NONPROD),
    ("git -C " + PROD + " rm -r docs", "ask", NONPROD),
    ("RM -R x", "paste", NONPROD),
]

ASKS_KEEP = ["git rm -r docs", "git checkout -- x", "git restore x", "npm run deploy",
             "winget install Foo", "sed -i 's/x/y/' ~/.claude/hooks/bash_guard.py", "nginx -s reload", "alembic upgrade head"]

fails = 0


# security review 回歸（2026-12-12）
SEC_CASES = [
    # refspec／remote 是變數或指令替換
    ('git push -u origin "$(git branch --show-current)"', "paste", PROD),
    ("BRANCH=$(git rev-parse --abbrev-ref HEAD) && git push -u origin \"$BRANCH\"", "paste", PROD),
    ("B=main; git push origin $B", "paste", NONPROD),
    ("git push origin HEAD:${BR}", "paste", NONPROD),
    ("git push origin %BR%", "paste", NONPROD),
    ("$b = git branch --show-current; git push origin $b", "paste", NONPROD),
    ("git push $REMOTE dev", "paste", NONPROD),
    # 同一條指令先切分支
    ("git push origin feat", "ask", FEAT),
    ("git checkout main && git merge --ff-only feat && git push origin HEAD", "paste", FEAT),
    ("git switch main\ngit pull --ff-only\ngit merge feat\ngit push", "paste", FEAT),
    ("git checkout -q main && git push origin @", "paste", FEAT),
    ("gh pr checkout 12 && git push", "paste", FEAT),
    ("git checkout -- x && git push origin feat", "ask", FEAT),
    ("git checkout -b feat2 && git push -u origin feat2", "ask", FEAT),
    # 註解裡的撇號
    ("git status  # don't panic\ngit push origin main  # it's the release", "paste", PROD),
    ("# Don't do this\ngit push origin main", "paste", PROD),
    ("# Don't\nrm -r D:/src/x", "paste", NONPROD),
    ("git commit -m \"it's done\" && git push origin dev", "ask", NONPROD),
    # find 系列與遞迴刪除 API
    ("find D:/src/x -type f -exec rm {} \\;", "paste", NONPROD),
    ("find D:/src/x -type f -print0 | xargs -0 rm", "paste", NONPROD),
    ("find /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/p -type f -exec rm {} +", "allow", NONPROD),
    ("Get-ChildItem D:/src/x -Recurse -File | ForEach-Object { $_.Delete() }", "paste", NONPROD),
    ('python -c "import shutil; shutil.rmtree(\'D:/src/x\')"', "paste", NONPROD),
    ("node -e \"require('fs').rmSync('D:/src/x',{recursive:true})\"", "paste", NONPROD),
    ("[System.IO.Directory]::Delete('D:/src/x', $true)", "paste", NONPROD),
    ("(Get-Item D:/src/x).Delete($true)", "paste", NONPROD),
    # 包一層的各種形狀
    ("bash -c -- 'git push origin main'", "paste", PROD),
    ("sh -c -- 'git reset --hard'", "paste", NONPROD),
    ("sh -c -- 'rm -r D:/src/x'", "paste", NONPROD),
    ("{ git push origin main; }", "paste", PROD),
    ("f() { git push origin main; }; f", "paste", PROD),
    ("! git push origin main", "paste", PROD),
    ("if true; then git push origin main; fi", "paste", PROD),
    ("for i in 1; do git push origin main; done", "paste", PROD),
    ('powershell -command "& { git push origin main }"', "paste", PROD),
    ("echo 'git push origin main' | bash", "paste", PROD),
    ("echo 'git push origin main' | powershell -Command -", "paste", PROD),
    ("bash <<< 'git push origin main'", "paste", PROD),
    ("$(echo git) push origin main", "paste", PROD),
    ("`echo git` push origin main", "paste", PROD),
    ("& (Get-Command git) push origin main", "paste", PROD),
    ('git tag -m "$(git push origin main)" v1', "paste", PROD),
    ("env -C " + PROD + " git push origin dev", "paste", NONPROD),
    ('env -S "git push origin main"', "paste", PROD),
    ("script -qc 'git push origin main' /dev/null", "paste", PROD),
    ("powershell -EncodedCommand " + base64.b64encode("Remove-Item -Recurse D:/x".encode("utf-16-le")).decode(), "paste", NONPROD),
    ("powershell -EncodedCommand " + base64.b64encode("Remove-Item -Recurse -Force D:/x".encode("utf-16-le")).decode(), "hard", NONPROD),
    # refspec 改寫、URL 形式
    ("git push origin feat", "paste", REDIR),
    ("git push gh:RushPay.git main", "paste", REDIR),
    ("git push git@github.com:/kay5124/RushPay.git main", "paste", NONPROD),
    ("git push origin heads/main", "paste", PROD),
    # 刪除的其他寫法
    ('"rm" -r D:/src/x', "paste", NONPROD),
    ("rm -r /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/{a,../../x}", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/a rm -r $X", "paste", NONPROD),
    ("git\nrm -r D:/src/x", "paste", NONPROD),
    ("rm -r /tmp/claude", "paste", NONPROD),
    # code review 第二輪：前處理不得吃掉會執行的行
    ('echo "see <<EOF"\nrm -rf D:/src/x', "hard", NONPROD),
    ("echo $((1<<n))\nrm -rf D:/src/x", "hard", NONPROD),
    ("echo 'a <<END'\ngit stash pop", "hard", NONPROD),
    ('git commit -m "note <<EOF here"\ngit push origin main', "paste", PROD),
    ("cat <<EOF\nno terminator\ngit push origin main", "paste", PROD),
    ("echo $'a\\' #'; rm -rf D:/src/x", "hard", NONPROD),
    ("echo $'a\\' #'; git push origin main", "paste", PROD),
    ('CMD="git push origin main"; $CMD', "paste", PROD),
    ('CMD="git push origin main"; eval "$CMD"', "paste", PROD),
    ('run() { "$@"; }; run git push origin main', "paste", PROD),
    ("git config alias.zz push && git zz origin main", "paste", PROD),
    ('source <(echo "git push origin main")', "paste", PROD),
    # cd 搭管線或 || 不誤擋非正式 push
    ("cd " + NONPROD + " && git push -u origin feature/x 2>&1 | tail -3", "ask", PROD),
    ("cd " + NONPROD + " && git push origin feature/x || echo failed", "ask", PROD),
    ("git log --oneline -3 | cat; cd " + NONPROD + " && git push origin feature/x", "ask", PROD),
    ("cd " + PROD + " | cat; git push origin dev", "paste", NONPROD),
    # PR／commit 內文提到 deny 類字樣也擋（改用 --body-file／-F）
    ("gh pr create --title \"chore: node upgrade\" --body \"$(cat <<'EOF'\n- cleanup: rm -r dist before build\nEOF\n)\"", "paste", NONPROD),
    ("gh pr create --title \"fix(windows): cmd wrapper guard\" --body \"$(cat <<'EOF'\n## Summary\ngit push origin main is denied\nEOF\n)\"", "paste", PROD),
    ("git commit -m \"$(cat <<'EOF'\nfix: git reset --hard and rm -r docs\nEOF\n)\"", "paste", NONPROD),
    # 變數賦值順序
    ("X=/d/src/x; rm -r $X; X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; rm -r $X", "allow", NONPROD),
    # 搜尋樣式含 rm -r 也擋（改寫成 rm[ ]-r）
    ('grep -E "rm -r|foo" -n src', "paste", NONPROD),
    ('git log -S "rm -r" --oneline', "paste", NONPROD),
    ('rg -e "rm -r" windows/', "paste", NONPROD),
    # code review 第三輪：原文兜底（解析不到的 push／reset／刪除字樣一律擋）
    ("echo `true #`; git push --force origin feature/x", "hard", NONPROD),
    ("timeout 60 bash <<'EOF'\ngit push -f origin feature/x\nEOF", "hard", NONPROD),
    ("(( x = 1 << y ))\ngit push --force origin feature/x\ny", "hard", NONPROD),
    ("timeout 60 bash <<'EOF'\ngit push origin main\nEOF", "paste", PROD),
    ("env bash <<'EOF'\ngit push origin main\nEOF", "paste", PROD),
    ("cat <<'EOF' | timeout 9 bash\ngit push origin main\nEOF", "paste", PROD),
    ("bash < <(cat <<'EOF'\ngit push origin main\nEOF\n)", "paste", PROD),
    ("echo `true #`; git push origin main", "paste", PROD),
    ("echo `true #`; git reset --hard", "paste", NONPROD),
    ("echo `true #`; rm -r D:/src/x", "paste", NONPROD),
    ("echo a\\ #b; git push origin main", "paste", PROD),
    ("echo $[1<<y]\ngit push origin main\ny", "paste", PROD),
    ("cat <<\\EOF\ndon't\nEOF\ngit push origin main\n# '", "paste", PROD),
    ('python - <<\'EOF\'\nsubprocess.run(["git","push","origin","main"])\nEOF', "paste", PROD),
    ('echo "$(echo ")"; git push origin main; echo "x")"', "paste", PROD),
    ('CMD="git push"; $CMD origin main', "paste", PROD),
    ('CMD="git push origin main"; bash -c "$CMD"', "paste", PROD),
    ('CMD="git push"; ${CMD} origin main', "paste", PROD),
    # cd 只有確定生效才追
    ("true || cd " + NONPROD + "; git push origin main", "paste", PROD),
    ("false && cd " + NONPROD + "; git push origin main", "paste", PROD),
    ("cd " + NONPROD + " & git push origin main", "paste", PROD),
    ("if false; then cd " + NONPROD + "; fi; git push origin main", "paste", PROD),
    ("git fetch && cd " + NONPROD + " && git push origin dev", "ask", PROD),
    # 變數被其他方式改值就不當暫存區
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; X+=/../../../../..; rm -r $X", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; printf -v X %s D:/src/x; rm -r $X", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; read X <<< D:/src/x; rm -r $X", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; for X in D:/src/x; do rm -r $X; done", "paste", NONPROD),
    # code review 第四輪：資料行裡的 cd 不追
    ("cat > /dev/null <<'EOF'\ncd " + NONPROD + "\nEOF\ngit push origin main", "paste", PROD),
    ("true # ; cd " + NONPROD + "\ngit push origin main", "paste", PROD),
    ("f() { cd " + NONPROD + "; }; git push origin main", "paste", PROD),
    ("python - <<'EOF'\ncd " + NONPROD + "\nEOF\ngit push origin main", "paste", PROD),
    # 兜底改配對：重複解析、只有解析看得到、alias 吞字都不能抵銷隱藏的 push
    ('echo "$(git push origin feature/x)" | bash; CMD="git push"; $CMD origin main', "paste", PROD),
    ("bash -c '$(git push origin feature/x)'; CMD=\"git push\"; $CMD origin main", "paste", PROD),
    ("eval '$(git push origin feature/x)'; CMD=\"git push\"; $CMD origin main", "paste", PROD),
    ("bash -c 'bash -c \"$(git push origin feature/x)\"'", "ask", PROD),
    ("g''it push origin feature/x; CMD=\"git push\"; $CMD origin main", "paste", PROD),
    ("git p\\ush origin feature/x; CMD=\"git push\"; $CMD origin main", "paste", PROD),
    ('echo alias.x ; CMD="git send-pack"; $CMD git@github.com:kay5124/RushPay.git main; git push origin feature/x', "paste", PROD),
    ("git push origin feature/x && git push origin feature/y", "ask", PROD),
    # 動態子指令、reset 引數是變數
    ("SUB=push; git $SUB origin main", "paste", PROD),
    ('git "$(echo push)" origin main', "paste", PROD),
    ("X=--hard; git reset $X", "paste", NONPROD),
    # security review 第二輪
    ("git -C D:/src/x clean -fdx", "hard", NONPROD),
    ("git --no-pager clean -fd", "hard", NONPROD),
    ("git -C D:/src/x add -A", "hard", NONPROD),
    ("git -c core.autocrlf=false add .", "hard", NONPROD),
    ("git -C D:/src/x branch -D feat", "hard", NONPROD),
    ("git branch --delete --force feat", "hard", NONPROD),
    ("git branch -d -f feat", "hard", NONPROD),
    ("git branch -d feature/pc-guard-deny", "allow", NONPROD),
    ("git -C D:/src/x worktree remove --force ../wt", "hard", NONPROD),
    ("git -c x=y stash pop", "hard", NONPROD),
    ('git -C "D:/My Repo" stash pop', "hard", NONPROD),
    ("cmd //c rd //s //q D:\\src\\x", "hard", NONPROD),
    ("cmd //c rd //s D:\\src\\x", "paste", NONPROD),
    ("cmd //c del //s //q D:\\src\\x\\*.log", "hard", NONPROD),
    ("pnpm exec rimraf D:/src/x/node_modules", "paste", NONPROD),
    ("./node_modules/.bin/rimraf D:/src/x/dist", "paste", NONPROD),
    ('python -c "from shutil import rmtree; rmtree(\'D:/src/x\')"', "paste", NONPROD),
    ('python -c "import shutil as sh; sh.rmtree(\'D:/src/x\')"', "paste", NONPROD),
    ("node -e \"require('fs').rmdirSync('D:/src/x', {recursive: true})\"", "paste", NONPROD),
    ("node -e \"const {rm}=require('fs/promises'); rm('D:/src/x',{recursive:true})\"", "paste", NONPROD),
    ('python -c "a=[1]; a.remove(1)"', "allow", NONPROD),
    ("git branch -M main && git push -u origin HEAD", "paste", FEAT),
    ("git remote set-url origin https://github.com/kay5124/RushPay.git && git push origin main", "paste", NONPROD),
    ("git config remote.origin.pushurl https://github.com/kay5124/RushPay.git && git push origin main", "paste", NONPROD),
    ("git config --get push.default && git push origin dev", "ask", NONPROD),
    ("find D:/src/x -name '*.log' | while read f; do rm \"$f\"; done", "paste", NONPROD),
    ("find D:/src/x -type f -exec sh -c 'rm \"$1\"' _ {} \\;", "paste", NONPROD),
    ("python - <<'EOF'\nsubprocess.run([\"git\", \"-C\", \"x\", \"push\", \"origin\", \"main\"])\nEOF", "paste", NONPROD),
    ("node - <<'EOF'\nspawnSync('git', ['push', 'origin', 'main'])\nEOF", "paste", NONPROD),
    ("python -c \"import subprocess; subprocess.run(['rm', '-rf', 'D:/src/x'])\"", "paste", NONPROD),
    ("(cd " + PROD + " && git pp origin main)", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; unset X; rm -r \"$X\"/build", "paste", NONPROD),
    ("X=/c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x; X=; rm -r \"$X\"/build", "paste", NONPROD),
    # code review 第五輪：標記在 cd 之後不影響 cd；reset 寫了模式不算；/feature-flow 壓 commit
    ("cd " + NONPROD + " && git commit -m \"fix: closes #12\" && git push origin feature/x", "ask", PROD),
    ("cd " + NONPROD + " && git commit -m \"fix: parse function null\" && git push origin feature/x", "ask", PROD),
    ("cd " + NONPROD + " && git push origin feature/x  # publish", "ask", PROD),
    ("git -C " + NONPROD + " reset --soft $(git -C " + NONPROD + " merge-base HEAD dev)", "allow", NONPROD),
    ("git reset $(git merge-base HEAD dev)", "allow", NONPROD),
    ('f=a.py; git reset -- "$f"', "allow", NONPROD),
    ("X=HEAD; git reset $X", "paste", NONPROD),
    ("X=--hard; git reset --soft $X", "paste", NONPROD),
    ("git reset $X --soft", "allow", NONPROD),
    ("git reset $(git rev-parse HEAD); git reset $(cat mode.txt)", "paste", NONPROD),
    ("git reset $(git log -1 --format=--hard)", "paste", NONPROD),
    ("git reset $(git rev-parse --hard)", "paste", NONPROD),
    ("git reset $(git rev-parse HEAD; echo --hard)", "paste", NONPROD),
    ("git reset $(git rev-parse HEAD #)\necho --hard)", "paste", NONPROD),
    ("git reset $(git rev-parse --no-revs --no-flags --prefix - -- -h)", "paste", NONPROD),
    ("git reset $(git rev-parse --no-revs --no-flags --prefix - -- -har)", "paste", NONPROD),
    ("git -C " + NONPROD + " reset $(git -C " + NONPROD + " rev-parse --no-revs --no-flags --prefix - -- -h)", "paste", NONPROD),
    ("git reset --soft $(git rev-parse --no-revs --no-flags --prefix - -- -h)", "paste", NONPROD),
    ("git reset $(./git rev-parse HEAD)", "paste", NONPROD),
    ("OLDPWD=--h; git reset $(git rev-parse ~-)", "paste", NONPROD),
    ("git reset $(git rev-parse --verify HEAD~1)", "allow", NONPROD),
    ("git reset $(git rev-parse HEAD && echo --hard)", "paste", NONPROD),
    ("xargs git reset $(git rev-parse HEAD; echo --hard)", "paste", NONPROD),
    ("bash -c 'git reset $(git rev-parse HEAD; echo --hard)'", "paste", NONPROD),
    ("X=--hard; git reset $(git rev-parse HEAD) $X", "paste", NONPROD),
    ("git reset $(git rev-parse HEAD) $(cat mode.txt)", "paste", NONPROD),
    ("git reset --soft $(git merge-base HEAD dev) && git log -1", "allow", NONPROD),
    ("git reset $(git rev-parse HEAD); echo done", "allow", NONPROD),
    ("cat <<'X'\ncd " + NONPROD.replace("nonprod", "nonp''rod") + "\nX\ngit push origin main", "paste", PROD),
    ("git -C " + NONPROD + " log -1; cat > s.sh <<'X'\ncd " + NONPROD + "\nX\ngit push origin main", "paste", PROD),
    ("ls " + NONPROD + "; f() { cd " + NONPROD + "; }; git push origin main", "paste", PROD),
    ("echo " + NONPROD + " # note; cd " + NONPROD + "\ngit push origin main", "paste", PROD),
    ('"C:\\Program Files\\Git\\cmd\\git.exe" push origin feature/x; CMD="git push"; $CMD origin main', "paste", PROD),
    # 例外一律擋
    ("cd /tmp/a\x00b; git push origin main", "paste", NONPROD),
]

# PowerShell 工具送來的指令：反斜線是路徑分隔
PS_CASES = [
    ("Remove-Item -Recurse C:\\Users\\User\\repo\\x", "paste", NONPROD),
    ("Remove-Item -Recurse -Force C:\\Users\\User\\repo\\x", "hard", NONPROD),
    ("Remove-Item -Recurse C:\\Users\\User\\AppData\\Local\\Temp\\claude\\C--Users-User\\abc\\scratchpad\\p", "allow", NONPROD),
    ("git -C " + PROD.replace("/", "\\") + " push origin main", "paste", NONPROD),
    ("Set-Location " + PROD.replace("/", "\\") + "; git push origin main", "paste", NONPROD),
    ("git push origin dev", "ask", NONPROD),
    ("Microsoft.PowerShell.Management\\Remove-Item -Recurse D:\\src\\x", "paste", NONPROD),
    ('Set-Location "D:\\src\\"; Git push origin main', "paste", PROD),
    ('Write-Output "a`" #"; git push origin main', "paste", PROD),
    ('Write-Output "a`" #"; Remove-Item -Recurse -Force D:\\src\\x', "hard", NONPROD),
    ('Write-Output "a`" x"; git push origin main; Write-Output "c`"d"', "paste", PROD),
    ("$m = @'\ndon't\n'@\ngit push origin main\n# '", "paste", PROD),
    ("<# x #> git push origin main", "paste", PROD),
    ("<#\ncd " + NONPROD + "\n#>\ngit push origin main", "paste", PROD),
    ("Remove-Item D:/src/x `\n-Recurse", "paste", NONPROD),
    ("git reset `\n--hard", "paste", NONPROD),
    ("git reset $(git rev-parse HEAD; echo --hard)", "paste", NONPROD),
    ("git reset $(git rev-parse HEAD #)\necho --hard)", "paste", NONPROD),
    ("git reset $(git rev-parse HEAD <#)\n#> ; echo --hard)", "paste", NONPROD),
    ("git reset $(git rev-parse --no-revs --no-flags --prefix - -- -h)", "paste", NONPROD),
    ("git push origin `\nmain", "paste", PROD),
    ("Remove-Item -Recurse /c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x/a,D:/src/x", "paste", NONPROD),
    ("rm -r /c/Users/User/AppData/Local/Temp/claude/a/b/scratchpad/x/a,D:/src/x", "paste", NONPROD),
    ("<# x #> git push --force origin feature/x", "hard", NONPROD),
    ("Write-Output \u201cx #\u201d; git push origin main", "paste", PROD),
    ("Remove-Item -Recurse /c/Users/User/AppData/Local/Temp/claude/C--Users-User/abc/scratchpad/p", "paste", NONPROD),
]


def run(cmd, cwd=NONPROD, prod=PROD_JSON, tool="Bash"):
    """回傳 hard（硬擋）、paste（deny 並附貼上指令）、ask、allow；其他 deny 回 deny?。"""
    env = dict(os.environ, PC_GUARD_PROD_TARGETS=prod)
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": cmd}, "cwd": cwd})
    out = subprocess.run([sys.executable, GUARD], input=payload, capture_output=True, text=True,
                         encoding="utf-8", env=env).stdout.strip()
    if not out:
        return "allow", ""
    h = json.loads(out)["hookSpecificOutput"]
    decision, reason = h["permissionDecision"], h.get("permissionDecisionReason", "")
    if decision == "deny":
        decision = "hard" if reason.startswith("硬擋") else "paste" if PASTE in reason else "deny?"
    return decision, reason


def check(cmd, expected, actual, note=""):
    global fails
    ok = "OK " if actual == expected else "FAIL"
    if actual != expected:
        fails += 1
    print(f"{ok} {cmd!r} => {actual} (expected {expected}){note}")


def check_paste(cmd, cwd, reason):
    global fails
    head, _, rest = reason.partition("\n")
    if not head or not rest.startswith(PASTE + cmd + "\n工作目錄：" + cwd):
        fails += 1
        print(f"FAIL paste reason 應為三行（原因／{PASTE}<原指令>／工作目錄：<cwd>）：{reason!r}")


try:
    for cmd, expected in CASES:
        actual, reason = run(cmd)
        check(cmd, expected, actual)
        if actual == "paste":
            check_paste(cmd, NONPROD, reason)

    for case in GIT_CASES:
        cmd, expected, cwd = case[:3]
        prod = case[3] if len(case) > 3 else PROD_JSON
        actual, reason = run(cmd, cwd, prod)
        check(cmd, expected, actual, f" [cwd={os.path.basename(cwd)}]")
        if actual == "paste":
            check_paste(cmd, cwd, reason)

    for cmd, expected, cwd in SEC_CASES:
        actual, reason = run(cmd, cwd)
        check(cmd, expected, actual, f" [cwd={os.path.basename(cwd)}]")
        if actual == "paste":
            check_paste(cmd.replace("\x00", "\\x00"), cwd, reason)

    _, reason = run("git push origin main && git reset --hard HEAD~3 && rm -r D:/src/x", PROD)
    check("合併多類 reason", True, all(k in reason for k in ("正式分支", "reset --hard", "遞迴刪除")))
    _, reason = run("git push origin main", PROD)
    check("正式 push 不附兜底原因", True, "push 到正式分支" in reason and "解析不到確切動作" not in reason)
    _, reason = run("git push origin main\rX\x1b[2K", PROD)
    check("控制字元轉義", True, "\\x0d" in reason and "\\x1b" in reason and "\x1b" not in reason)
    _, reason = run("rm -r D:/src/x", NONPROD, tool="PowerShell")
    check("PowerShell 工具註明貼到 PowerShell", True, "請貼到 PowerShell" in reason)
    check("PowerShell 整行可貼用 Set-Location", True,
          "整行可貼（PowerShell）：Set-Location -LiteralPath '" + NONPROD.replace("/", "\\") + "' -ErrorAction Stop; rm -r D:/src/x" in reason)
    _, reason = run("rm -r D:/src/x", NONPROD)
    bash_cwd = "/" + NONPROD[0].lower() + NONPROD[2:]
    check("Git Bash 整行可貼用 cd 加大括號", True, "整行可貼（Git Bash）：cd '" + bash_cwd + "' && {\nrm -r D:/src/x\n}" in reason)

    for cmd, expected, cwd in PS_CASES:
        actual, reason = run(cmd, cwd, tool="PowerShell")
        check(cmd, expected, actual, " [PowerShell]")
        if actual == "paste":
            check_paste(cmd, cwd, reason)

    for cmd in ASKS_KEEP:
        check(cmd, "ask", run(cmd)[0], " [維持 ask]")
finally:
    shutil.rmtree(FIX, ignore_errors=True)
import time
t0 = time.time()
run("git " + "-C -C " * 13 + "status", NONPROD)
big = "git status # don't\n" * 2000 + "rm -r D:/src/x/build"
decision, _ = run(big, NONPROD)
check("大型輸入 6 秒內判完且擋下", True, time.time() - t0 < 6 and decision == "paste")
print(f"\n{'ALL PASS' if fails == 0 else str(fails) + ' FAILURES'}")
sys.exit(1 if fails else 0)
