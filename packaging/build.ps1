<#
Deska 打包腳本。在可以連網路的 Windows 電腦上執行，產生可以直接帶走使用的 dist\Deska 資料夾與 zip。
不產生自己的 exe：帶走這台電腦上官方的 Python（有數位簽章），由它執行 Deska 的程式。

最簡單的用法：在檔案總管對 packaging\build.bat 按兩下（視窗會停在最後，不會自己關掉）。
要帶走的兩個套件已經放在 packages\ 裡（llm-wiki 與 to-markdown），不用另外指定位置。
它們需要的相依套件，腳本會先檢查，缺了才安裝。

也可以自己下指令：
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1

需要先裝好：python.org 安裝版的 Python 3.11 以上（不能是 Microsoft Store 版或 conda）、Node.js 22.18 以上、git。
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

# ---- 4. 組合 ----
# 不產生自己的執行檔：帶走這台電腦上官方的 Python（有 Python Software Foundation 的數位簽章），由它執行 Deska 的程式。
# 自己打包出來、沒有簽章的 exe 容易被防毒當成來路不明的程式刪掉。
Step "4/5 帶入 Python 並組合（需要幾分鐘）"
$PyHome = (& $Python -c "import sys; print(sys.base_prefix)").Trim()
if ($LASTEXITCODE -ne 0 -or -not $PyHome) { Fail "無法執行 $Python。請確認已安裝 Python 3.11 以上，而且 python 指令可以用" }
& $Python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) { Fail "這台電腦的 Python 太舊，需要 3.11 以上" }
if ($PyHome -like "*WindowsApps*") { Fail "這台電腦的 Python 是從 Microsoft Store 安裝的，不能帶走。請到 python.org 下載安裝版，安裝後再執行一次" }
foreach ($Name in @("python.exe", "pythonw.exe")) {
    $Exe = Join-Path $PyHome $Name
    if (-not (Test-Path $Exe)) { Fail "在 $PyHome 找不到 $Name。請用 python.org 的安裝版 Python（不要用 conda 或虛擬環境裡的 python 來執行打包）" }
    $Signature = Get-AuthenticodeSignature $Exe
    if ($Signature.Status -ne "Valid") { Fail "$Exe 沒有有效的數位簽章（狀態：$($Signature.Status)）。請改用 python.org 的官方安裝版，帶沒有簽章的 Python 出去一樣會被防毒攔" }
    Write-Host "$Name 的簽章有效：$($Signature.SignerCertificate.Subject)"
}
if (-not (Test-Path (Join-Path $PyHome "Lib\os.py"))) { Fail "在 $PyHome 找不到 Lib\os.py，這份 Python 不完整" }

$Out = Join-Path $Root "dist\Deska"
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force $Out | Out-Null

# Python 本體：執行檔、DLL、標準函式庫。這台電腦另外裝的套件（site-packages）、測試、tkinter 不帶。
$PyOut = Join-Path $Out "python"
New-Item -ItemType Directory -Force $PyOut | Out-Null
Get-ChildItem $PyHome -File | Where-Object { $_.Extension -in @(".exe", ".dll") -or $_.Name -eq "LICENSE.txt" } | Copy-Item -Destination $PyOut
Copy-Tree (Join-Path $PyHome "DLLs") (Join-Path $PyOut "DLLs") @("__pycache__")
Copy-Tree (Join-Path $PyHome "Lib") (Join-Path $PyOut "Lib") @("site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv")
$BundledPy = Join-Path $PyOut "python.exe"

# Deska 用到的 Python 套件，直接裝進帶走的這一份 Python 裡。
$SitePackages = Join-Path $PyOut "Lib\site-packages"
New-Item -ItemType Directory -Force $SitePackages | Out-Null
Pip-Install $Python @("--target", $SitePackages, "--no-compile", "-r", "shell\requirements.txt", "-r", "packages\to-markdown\requirements-pdf.txt")

# Deska 的程式與資源，和開發時相同的資料夾結構。
Copy-Tree (Join-Path $Root "shell\deska") (Join-Path $Out "shell\deska") @("__pycache__")
Copy-Item (Join-Path $Root "shell\run_deska.py") (Join-Path $Out "shell\run_deska.py")
Copy-Tree (Join-Path $Root "ui") (Join-Path $Out "ui") @(".git")
Copy-Tree (Join-Path $Root "agent") (Join-Path $Out "agent") @("sessions", "test", "node_modules", ".git")
Copy-Tree (Join-Path $Root "runtime") (Join-Path $Out "runtime") @(".git", "__pycache__")
Copy-Item (Join-Path $PSScriptRoot "launch\Deska.bat") $Out
Copy-Item (Join-Path $PSScriptRoot "launch\Deska-check.bat") $Out

# 用帶走的這一份 Python 實際載入一次，確認套件齊全（-I：不看這台電腦的環境變數與使用者自己裝的套件，和同事電腦上的情況一樣）。
& $BundledPy -I (Join-Path $Out "shell\run_deska.py") --version
if ($LASTEXITCODE -ne 0) { Fail "組合好的 Deska 無法啟動（run_deska.py --version 失敗），原因在上面的訊息裡" }
& $BundledPy -I -c "import webview, pystray, PIL, pdfplumber, pypdfium2; import webview.platforms.winforms"
if ($LASTEXITCODE -ne 0) { Fail "組合好的 Deska 少了套件（上面的訊息有寫是哪一個）" }
Write-Host "組合好的 Deska 可以載入"
$Py = $BundledPy

# 團隊預設設定：有 packaging\team-defaults.json 就放到 Deska.bat 旁邊，同事第一次啟動時會自動帶入
# 模型位址、模型名稱與團隊共享位置（金鑰不放在這裡，每個人自己填）。格式見 team-defaults.example.json。
$TeamDefaults = Join-Path $PSScriptRoot "team-defaults.json"
if (Test-Path $TeamDefaults) {
    & $Py -c "import json, sys; json.load(open(sys.argv[1], encoding='utf-8-sig'))" $TeamDefaults
    if ($LASTEXITCODE -ne 0) { Fail "packaging\team-defaults.json 不是正確的 JSON，請對照 team-defaults.example.json 修正" }
    Copy-Item $TeamDefaults (Join-Path $Root "dist\Deska\team-defaults.json") -Force
    Write-Host "已附上團隊預設設定 team-defaults.json"
} else {
    Write-Host "沒有 packaging\team-defaults.json，這次不附團隊預設設定（同事要自己填模型位址）"
}

# ---- 5. 壓縮 ----
Step "5/5 壓縮"
$Version = (& $Py -I (Join-Path $Out "shell\run_deska.py") --version).Trim()
$Zip = Join-Path $Root "dist\Deska-$Version.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path (Join-Path $Root "dist\Deska") -DestinationPath $Zip

Write-Host "`n打包完成" -ForegroundColor Green
Write-Host "  資料夾：$(Join-Path $Root 'dist\Deska')"
Write-Host "  壓縮檔：$Zip"
Write-Host "`n使用方式：把 Deska 資料夾（或 zip 解壓後）放到任何位置，對裡面的 Deska.bat 按兩下。"
Write-Host "第一次建議先對 Deska-check.bat 按兩下，看環境檢查報告。目標電腦需要自行安裝 git。"
