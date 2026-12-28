<#
Deska 打包腳本。在可以連網路的 Windows 電腦上執行，產生可以直接帶走使用的 dist\Deska 資料夾與 zip。

最簡單的用法：在檔案總管對 packaging\build.bat 按兩下（視窗會停在最後，不會自己關掉）。
要帶走的兩個套件已經放在 packages\ 裡（llm-wiki 與 to-markdown），不用另外指定位置。
它們需要的相依套件，腳本會先檢查，缺了才安裝。

也可以自己下指令：
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1

需要先裝好：Python 3.11 以上、Node.js 22.18 以上、git。
#>
param(
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$MinNode = [version]"22.18.0"
$TrustedHosts = @("--trusted-host", "pypi.org", "--trusted-host", "files.pythonhosted.org")

function Step($text) { Write-Host "`n== $text ==" -ForegroundColor Cyan }
function Fail($text) { Write-Host "`n[失敗] $text" -ForegroundColor Red; exit 1 }

# 複製資料夾，略過不需要帶走的東西。robocopy 的結束碼 8 以上才是錯誤。
function Copy-Tree($from, $to, $excludeDirs) {
    if (-not (Test-Path $from -PathType Container)) { Fail "找不到要複製的資料夾：$from" }
    $log = robocopy $from $to /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 /XD $excludeDirs
    if ($LASTEXITCODE -ge 8) {
        $log | Select-Object -Last 15 | ForEach-Object { Write-Host $_ }
        Fail "複製 $from 到 $to 失敗（robocopy 結束碼 $LASTEXITCODE，上面是它的訊息）"
    }
}

# pip 一律信任 pypi.org 與 files.pythonhosted.org（不驗證它們的憑證）：公司網路會替換 HTTPS 憑證，照正常方式一定失敗。
# npm 也一樣，一律加 --strict-ssl=false。
function Pip-Install($py, $pipArgs) {
    & $py -m pip install --disable-pip-version-check @TrustedHosts @pipArgs
    if ($LASTEXITCODE -ne 0) { Fail "安裝 Python 套件失敗，原因在上面 pip 的訊息裡。連線逾時或找不到套件：請確認這台電腦連得到 pypi.org，或公司有沒有內部的套件來源" }
}

# package.json 列的相依套件是不是都裝好了。用 cmd 執行是為了把 npm 的輸出整個丟掉，只看結束碼。
function Npm-Ready($folder) {
    if (-not (Test-Path (Join-Path $folder "node_modules"))) { return $false }
    Push-Location $folder
    cmd /c "npm ls --omit=dev --depth=0 >nul 2>&1"
    $ready = ($LASTEXITCODE -eq 0)
    Pop-Location
    return $ready
}

function Npm-Install($folder) {
    # 一律加 --strict-ssl=false（不驗證 npm 套件來源的憑證）：公司網路會替換 HTTPS 憑證，照正常方式會失敗。
    # 用 cmd 執行 npm：PowerShell 直接呼叫時找到的是 npm.ps1，新版的它會把指令拆錯（出現 Unknown command: "pm"）。
    Push-Location $folder
    cmd /c "npm install --omit=dev --no-audit --no-fund --strict-ssl=false"
    $exit = $LASTEXITCODE
    Pop-Location
    if ($exit -ne 0) { Fail "在 $folder 執行 npm install 失敗。請確認這台電腦連得到 registry.npmjs.org，或公司有沒有內部的套件來源" }
}

# ---- 0. 兩個套件與它們的相依套件 ----
Step "0/5 確認套件與相依套件"
$LlmWikiPath = Join-Path $Root "packages\llm-wiki"
$ToMarkdownPath = Join-Path $Root "packages\to-markdown"
$WikiSkillPath = Join-Path $LlmWikiPath "skills\wiki-maintain"
$Needed = @(
    @((Join-Path $LlmWikiPath "src\mcp\server.js"), "packages\llm-wiki"),
    @((Join-Path $WikiSkillPath "SKILL.md"), "packages\llm-wiki\skills\wiki-maintain"),
    @((Join-Path $ToMarkdownPath "scripts\to_markdown.py"), "packages\to-markdown"),
    @((Join-Path $ToMarkdownPath "requirements-pdf.txt"), "packages\to-markdown")
)
foreach ($Item in $Needed) {
    if (-not (Test-Path $Item[0])) { Fail "$($Item[1]) 不完整，找不到 $($Item[0])。請重新下載整個 Deska 資料夾" }
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Fail "找不到 npm。請先安裝 Node.js $MinNode 以上（npm 會一起裝好）" }
if (Npm-Ready $LlmWikiPath) {
    Write-Host "llm-wiki 的相依套件已經裝好"
} else {
    Write-Host "llm-wiki 的相依套件還沒裝好，執行 npm install ..."
    Npm-Install $LlmWikiPath
    if (-not (Npm-Ready $LlmWikiPath)) { Fail "npm install 結束了，但 llm-wiki 的相依套件還是不完整" }
    Write-Host "llm-wiki 的相依套件安裝完成"
}
Write-Host "to-markdown 的相依套件（PDF 轉檔用）在第 4 步和其他 Python 套件一起檢查與安裝"

# ---- 1. Node.js ----
Step "1/5 準備 Node.js"
$NodeCommand = Get-Command node -ErrorAction SilentlyContinue
if (-not $NodeCommand) { Fail "找不到 node。請先安裝 Node.js $MinNode 以上" }
$NodeVersion = [version]((& node --version).TrimStart("v"))
if ($NodeVersion -lt $MinNode) { Fail "這台電腦的 Node 是 $NodeVersion，需要 $MinNode 以上" }
# 執行時只需要 node.exe 這一個檔案，直接帶走這台電腦上的那一個，不用另外下載。
$NodeDir = Join-Path $Root "runtime\node"
New-Item -ItemType Directory -Force $NodeDir | Out-Null
Copy-Item $NodeCommand.Source (Join-Path $NodeDir "node.exe") -Force
Write-Host "已帶入 node.exe（版本 $NodeVersion）"

# ---- 2. llm-wiki ----
Step "2/5 準備 llm-wiki"
$WikiDir = Join-Path $Root "runtime\llm-wiki"
if (Test-Path $WikiDir) { Remove-Item $WikiDir -Recurse -Force }
New-Item -ItemType Directory -Force $WikiDir | Out-Null
foreach ($Name in @("src", "node_modules")) {
    Copy-Tree (Join-Path $LlmWikiPath $Name) (Join-Path $WikiDir $Name) @(".git")
}
Copy-Tree $WikiSkillPath (Join-Path $WikiDir "skills\wiki-maintain") @(".git")
Copy-Item (Join-Path $LlmWikiPath "package.json") $WikiDir
& (Join-Path $NodeDir "node.exe") (Join-Path $WikiDir "src\cli\kb.js") --help | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "帶入的 llm-wiki 無法執行（kb --help 失敗）" }
Write-Host "llm-wiki 可以執行"

# ---- 3. to-markdown ----
Step "3/5 準備轉檔工具"
$TomdDir = Join-Path $Root "runtime\to-markdown"
if (Test-Path $TomdDir) { Remove-Item $TomdDir -Recurse -Force }
New-Item -ItemType Directory -Force $TomdDir | Out-Null
Copy-Tree (Join-Path $ToMarkdownPath "scripts") (Join-Path $TomdDir "scripts") @("__pycache__")
Write-Host "已帶入轉檔腳本"

# ---- 4. 打包 ----
Step "4/5 安裝 Python 套件並打包（需要幾分鐘）"
$Venv = Join-Path $Root "build\venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    & $Python -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "建立 Python 虛擬環境失敗。請確認已安裝 Python 3.11 以上，而且 python 指令可以用" }
}
$Py = Join-Path $Venv "Scripts\python.exe"
# pip 會自己比對：已經裝好而且版本符合的套件不會重裝。
Pip-Install $Py @("-r", "shell\requirements-dev.txt", "-r", "packages\to-markdown\requirements-pdf.txt")
& $Py -m PyInstaller packaging\deska.spec --noconfirm --distpath dist --workpath build\pyinstaller
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller 打包失敗，請把上面的錯誤訊息回報" }
if (-not (Test-Path (Join-Path $Root "dist\Deska\Deska.exe"))) { Fail "打包結束了，但找不到 dist\Deska\Deska.exe" }

# 打包時間：版本號相同的兩份打包靠它分辨新舊，會顯示在導覽與設定頁的版本旁邊。
# 這兩個檔案放在 dist\Deska\_internal（程式的資源資料夾），Deska.exe 旁邊保持乾淨。
$Internal = Join-Path $Root "dist\Deska\_internal"
if (-not (Test-Path $Internal -PathType Container)) { Fail "找不到 dist\Deska\_internal，打包出來的資料夾結構和預期的不同" }
$Built = Get-Date -Format "yyyy-MM-dd HH:mm"
[System.IO.File]::WriteAllText((Join-Path $Internal "build-info.json"), "{`"built`": `"$Built`"}", (New-Object System.Text.UTF8Encoding $false))
Write-Host "已記下打包時間：$Built"

# 團隊預設設定：有 packaging\team-defaults.json 就放進 dist\Deska\_internal，同事第一次啟動時會自動帶入
# 模型位址、模型名稱、團隊共享位置與 Git 安裝程式的位置（金鑰不放在這裡，每個人自己填）。格式見 team-defaults.example.json。
$TeamDefaults = Join-Path $PSScriptRoot "team-defaults.json"
if (Test-Path $TeamDefaults) {
    & $Py -c "import json, sys; json.load(open(sys.argv[1], encoding='utf-8-sig'))" $TeamDefaults
    if ($LASTEXITCODE -ne 0) { Fail "packaging\team-defaults.json 不是正確的 JSON，請對照 team-defaults.example.json 修正" }
    Copy-Item $TeamDefaults (Join-Path $Internal "team-defaults.json") -Force
    Write-Host "已附上團隊預設設定 team-defaults.json"
} else {
    Write-Host "沒有 packaging\team-defaults.json，這次不附團隊預設設定（同事要自己填模型位址）"
}

# ---- 5. 壓縮 ----
Step "5/5 壓縮"
$Version = (& $Py -c "import sys; sys.path.insert(0, 'shell'); import deska; print(deska.__version__)").Trim()
$Zip = Join-Path $Root "dist\Deska-$Version.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path (Join-Path $Root "dist\Deska") -DestinationPath $Zip

Write-Host "`n打包完成" -ForegroundColor Green
Write-Host "  資料夾：$(Join-Path $Root 'dist\Deska')"
Write-Host "  壓縮檔：$Zip"
Write-Host "`n使用方式：把 Deska 資料夾（或 zip 解壓後）放到任何位置，執行裡面的 Deska.exe。"
Write-Host "第一次建議先執行  Deska.exe --check  看環境檢查報告。目標電腦需要自行安裝 git。"
