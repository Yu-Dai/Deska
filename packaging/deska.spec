# PyInstaller 設定：產生 dist/Deska/ 資料夾（不是單一 exe，啟動較快，也較不會被防毒攔）。
# 由 packaging/build.ps1 呼叫；執行前 runtime/ 要先準備好（Node 與 llm-wiki）。
# 注意：這份設定尚未在 Windows 上實際執行過。
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))


def tree(relative, skip=()):
    """把一個資料夾整個收進安裝包，保留相對路徑。skip 是要略過的資料夾名稱。"""
    collected = []
    base = os.path.join(ROOT, relative)
    for folder, folders, files in os.walk(base):
        folders[:] = [name for name in folders if name not in skip]
        for name in files:
            source = os.path.join(folder, name)
            collected.append((source, os.path.relpath(folder, ROOT)))
    return collected


datas = (
    tree("ui")
    + tree("agent", skip=("sessions", "test", "node_modules"))
    + tree("runtime", skip=("test", "examples", ".git"))
)

analysis = Analysis(
    [os.path.join(ROOT, "shell", "run_deska.py")],
    pathex=[os.path.join(ROOT, "shell")],
    datas=datas,
    # 轉檔腳本（runtime/to-markdown）是執行時才從磁碟載入的，PyInstaller 看不到它用了哪些模組，所以在這裡列出。
    hiddenimports=["pystray._win32", "webview.platforms.winforms", "webview.platforms.edgechromium",
                   "pdfplumber", "pypdfium2", "PIL", "csv", "zipfile", "xml.etree.ElementTree", "collections", "argparse",
                   "urllib.request", "base64", "decimal", "fractions", "datetime", "html", "posixpath", "tempfile"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [],
    exclude_binaries=True, name="Deska",
    console=False,  # 常駐系統匣的程式不需要主控台視窗
)
COLLECT(exe, analysis.binaries, analysis.datas, name="Deska")
