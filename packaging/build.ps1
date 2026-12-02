<#
Deska 打包腳本。在可以連網路的 Windows 電腦上執行，產生可以直接帶走使用的 dist\Deska 資料夾與 zip。

最簡單的用法：在檔案總管對 packaging\build.bat 按兩下（視窗會停在最後，不會自己關掉）。
第一次會問兩個資料夾的位置（llm-wiki 與 to-markdown），之後會記住。

也可以自己下指令：
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -LlmWikiPath D:\src\my_test -ToMarkdownPath D:\src\MySkill_Repo\to-markdown
  （wiki-maintain skill 不在 llm-wiki 的 skills 資料夾裡時，再加 -WikiSkillPath 指到它）

需要先裝好：Python 3.11 以上、Node.js 22.18 以上、git。
這支腳本尚未在 Windows 上實際執行過，第一次執行時請留意每一步的輸出，出錯時把訊息原文回報。
#>
param(
    [string]$LlmWikiPath = "",
    [string]$ToMarkdownPath = "",
    [string]$WikiSkillPath = "",
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$MinNode = [version]"22.18.0"
$RememberFile = Join-Path $PSScriptRoot "build.local.json"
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

# 公司網路會替換 HTTPS 憑證時 pip 會失敗。先照正常方式裝；失敗才改成不驗證 pypi 的憑證，並明白說出來。
function Pip-Install($py, $pipArgs) {
    & $py -m pip install --disable-pip-version-check @pipArgs
    if ($LASTEXITCODE -eq 0) { return }
    Write-Host "pip 安裝失敗，可能是公司網路替換了 HTTPS 憑證。改用 --trusted-host 再試一次（不驗證 pypi.org 的憑證）。" -ForegroundColor Yellow
    & $py -m pip install --disable-pip-version-check @TrustedHosts @pipArgs
    if ($LASTEXITCODE -ne 0) { Fail "安裝 Python 套件失敗。請確認這台電腦連得到 pypi.org，或公司有沒有內部的套件來源" }
}

# ---- 0. 找到兩個來源資料夾 ----
Step "0/5 確認來源資料夾"
$Remembered = @{}
if (Test-Path $RememberFile) {
    try { (Get-Content $RememberFile -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $Remembered[$_.Name] = $_.Value } } catch { }
}

function Resolve-Source($given, $key, $label, $marker, $guesses) {
    $candidates = @($given, $Remembered[$key]) + $guesses
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path (Join-Path $candidate $marker))) { return (Resolve-Path $candidate).Path }
    }
    while ($true) {
        $answer = (Read-Host "請輸入 $label 的資料夾路徑（裡面要有 $marker）").Trim('"', ' ')
        if ($answer -and (Test-Path (Join-Path $answer $marker))) { return (Resolve-Path $answer).Path }
        Write-Host "在那個資料夾找不到 $marker，請再確認一次。" -ForegroundColor Yellow
    }
}

$Parent = Split-Path -Parent $Root
$LlmWikiPath = Resolve-Source $LlmWikiPath "LlmWikiPath" "llm-wiki（my_test 倉庫）" "src\mcp\server.js" @(
    (Join-Path $Parent "my_test"), (Join-Path $Parent "my_test-main"), $env:DESKA_LLM_WIKI)
$ToMarkdownPath = Resolve-Source $ToMarkdownPath "ToMarkdownPath" "to-markdown（MySkill_Repo 裡的 to-markdown 資料夾）" "scripts\to_markdown.py" @(
    (Join-Path $Parent "MySkill_Repo\to-markdown"), (Join-Path $Parent "MySkill_Repo-main\to-markdown"), $env:DESKA_TOMD)
# 入庫時模型要照 wiki-maintain 這個 skill 的規則做。它通常在 llm-wiki 的 skills 資料夾裡；不在的話另外問。
$WikiSkillPath = Resolve-Source $WikiSkillPath "WikiSkillPath" "wiki-maintain skill（裡面有 SKILL.md 的那個資料夾）" "SKILL.md" @(
    (Join-Path $LlmWikiPath "skills\wiki-maintain"))
@{ LlmWikiPath = $LlmWikiPath; ToMarkdownPath = $ToMarkdownPath; WikiSkillPath = $WikiSkillPath } | ConvertTo-Json | Set-Content $RememberFile -Encoding UTF8
Write-Host "llm-wiki     ：$LlmWikiPath"
Write-Host "to-markdown  ：$ToMarkdownPath"
Write-Host "wiki-maintain：$WikiSkillPath"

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
if (-not (Test-Path (Join-Path $LlmWikiPath "node_modules"))) {
    Write-Host "llm-wiki 還沒安裝相依套件，執行 npm install ..."
    Push-Location $LlmWikiPath
    & npm install --omit=dev --no-audit --no-fund
    $NpmExit = $LASTEXITCODE
    Pop-Location
    if ($NpmExit -ne 0) { Fail "在 $LlmWikiPath 執行 npm install 失敗" }
}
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
Pip-Install $Py @("-r", "shell\requirements-dev.txt")
& $Py -m PyInstaller packaging\deska.spec --noconfirm --distpath dist --workpath build\pyinstaller
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller 打包失敗，請把上面的錯誤訊息回報" }
if (-not (Test-Path (Join-Path $Root "dist\Deska\Deska.exe"))) { Fail "打包結束了，但找不到 dist\Deska\Deska.exe" }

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
