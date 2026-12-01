<#
在「可以連外網」的 Windows 電腦上執行，產生可帶進內網的 Deska 資料夾與 zip。

  powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -LlmWikiPath D:\src\my_test -ToMarkdownPath D:\src\MySkill_Repo\to-markdown

步驟：
  1. 下載可攜版 Node.js 到 runtime\node
  2. 把 llm-wiki（kb 指令與 wiki MCP）複製到 runtime\llm-wiki 並安裝它的相依套件，把轉檔腳本複製到 runtime\to-markdown
  3. 建立 Python 虛擬環境、安裝相依套件、用 PyInstaller 打包
  4. 輸出 dist\Deska\ 與 dist\Deska-<版本>.zip

注意：這支腳本尚未在 Windows 上實際執行過，第一次執行時請留意每一步的輸出。
#>
param(
    [Parameter(Mandatory = $true)][string]$LlmWikiPath,
    [Parameter(Mandatory = $true)][string]$ToMarkdownPath,
    [string]$NodeVersion = "22.23.5",
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($text) { Write-Host "`n== $text ==" -ForegroundColor Cyan }

Step "1/4 準備 Node.js $NodeVersion"
$NodeDir = Join-Path $Root "runtime\node"
if (-not (Test-Path (Join-Path $NodeDir "node.exe"))) {
    $Zip = Join-Path $env:TEMP "node-v$NodeVersion-win-x64.zip"
    Invoke-WebRequest "https://nodejs.org/dist/v$NodeVersion/node-v$NodeVersion-win-x64.zip" -OutFile $Zip
    $Unpacked = Join-Path $env:TEMP "node-unpack-$NodeVersion"
    if (Test-Path $Unpacked) { Remove-Item $Unpacked -Recurse -Force }
    Expand-Archive $Zip -DestinationPath $Unpacked
    New-Item -ItemType Directory -Force (Split-Path $NodeDir) | Out-Null
    Move-Item (Join-Path $Unpacked "node-v$NodeVersion-win-x64") $NodeDir
}
$Node = Join-Path $NodeDir "node.exe"
& $Node --version

Step "2/4 準備 llm-wiki"
if (-not (Test-Path (Join-Path $LlmWikiPath "src\mcp\server.js"))) {
    throw "在 $LlmWikiPath 找不到 src\mcp\server.js。-LlmWikiPath 要指到 llm-wiki（my_test）倉庫的資料夾"
}
$WikiDir = Join-Path $Root "runtime\llm-wiki"
if (Test-Path $WikiDir) { Remove-Item $WikiDir -Recurse -Force }
New-Item -ItemType Directory -Force $WikiDir | Out-Null
foreach ($Item in @("src", "skills", "package.json", "package-lock.json", "README.md")) {
    Copy-Item (Join-Path $LlmWikiPath $Item) $WikiDir -Recurse
}
Push-Location $WikiDir
& (Join-Path $NodeDir "npm.cmd") ci --omit=dev --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw "安裝 llm-wiki 的相依套件失敗" }
Pop-Location

if (-not (Test-Path (Join-Path $ToMarkdownPath "scripts\to_markdown.py"))) {
    throw "在 $ToMarkdownPath 找不到 scripts\to_markdown.py。-ToMarkdownPath 要指到 MySkill_Repo 的 to-markdown 資料夾"
}
$TomdDir = Join-Path $Root "runtime\to-markdown"
if (Test-Path $TomdDir) { Remove-Item $TomdDir -Recurse -Force }
New-Item -ItemType Directory -Force $TomdDir | Out-Null
Copy-Item (Join-Path $ToMarkdownPath "scripts") $TomdDir -Recurse

Step "3/4 打包"
$Venv = Join-Path $Root "build\venv"
if (-not (Test-Path $Venv)) { & $Python -m venv $Venv }
$Py = Join-Path $Venv "Scripts\python.exe"
& $Py -m pip install --upgrade pip | Out-Null
& $Py -m pip install -r shell\requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "安裝 Python 相依套件失敗" }
& $Py -m PyInstaller packaging\deska.spec --noconfirm --distpath dist --workpath build\pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失敗" }

Step "4/4 壓縮"
$Version = (& $Py -c "import sys; sys.path.insert(0, 'shell'); import deska; print(deska.__version__)").Trim()
$Out = Join-Path $Root "dist\Deska-$Version.zip"
if (Test-Path $Out) { Remove-Item $Out -Force }
Compress-Archive -Path (Join-Path $Root "dist\Deska") -DestinationPath $Out
Write-Host "`n完成：$Out"
Write-Host "帶進內網解壓後，先執行  Deska.exe --check  確認環境，再執行 Deska.exe。"
