# PyInstaller 設定：產生 dist/Deska/ 資料夾（不是單一 exe，啟動較快，也較不會被防毒攔）。
# 由 packaging/build.ps1 呼叫；執行前 runtime/ 要先準備好（Node 與 llm-wiki）。
# 注意：這份設定在 Linux 上試打包過（可啟動、--check 可執行），尚未在 Windows 上實際執行過。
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
    # runtime/ 由 build.ps1 準備，裡面已經只有要帶走的東西。這裡不能再依名稱略過資料夾：
    # llm-wiki 的 node_modules 裡可能有剛好叫 test 的資料夾，略過會讓套件壞掉。
    + tree("runtime", skip=(".git", "__pycache__"))
)

def exe_icon():
    """Deska.exe 的圖示（檔案總管與工作列看到的）：從 ui/assets/logo.png 轉成 .ico。轉不了就用預設圖示。"""
    try:
        from PIL import Image

        target = os.path.join(ROOT, "build", "deska.ico")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)]
        Image.open(os.path.join(ROOT, "ui", "assets", "logo.png")).convert("RGBA").save(target, format="ICO", sizes=sizes)
        return target
    except Exception as err:
        print("無法產生 exe 圖示，使用預設圖示：", err)
        return None


def exe_version():
    """Deska.exe 的版本資訊（檔案內容 > 詳細資料看到的產品名稱、版本、說明）。

    沒有任何版本資訊、也沒有簽章的 exe，防毒比較容易當成來路不明的程式。版本號取自 shell/deska/__init__.py。
    只有 Windows 的 exe 有這種資源，其他系統不需要。
    """
    if os.name != "nt":
        return None
    import re

    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                     VarFileInfo, VarStruct, VSVersionInfo)

    with open(os.path.join(ROOT, "shell", "deska", "__init__.py"), encoding="utf-8") as source:
        text = re.search(r'__version__\s*=\s*"([^"]+)"', source.read()).group(1)
    numbers = tuple(([int(part) for part in re.findall(r"\d+", text)] + [0, 0, 0, 0])[:4])
    strings = [
        StringStruct("CompanyName", "Deska"),
        StringStruct("FileDescription", "Deska 知識庫助理"),
        StringStruct("FileVersion", text),
        StringStruct("InternalName", "Deska"),
        StringStruct("OriginalFilename", "Deska.exe"),
        StringStruct("ProductName", "Deska"),
        StringStruct("ProductVersion", text),
    ]
    # 0404 = 繁體中文（台灣），04B0 = Unicode。
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[StringFileInfo([StringTable("040404B0", strings)]), VarFileInfo([VarStruct("Translation", [0x0404, 0x04B0])])],
    )


analysis = Analysis(
    [os.path.join(ROOT, "shell", "run_deska.py")],
    pathex=[os.path.join(ROOT, "shell")],
    datas=datas,
    # 轉檔腳本（runtime/to-markdown）是執行時才從磁碟載入的，PyInstaller 看不到它用了哪些模組，所以在這裡列出。
    hiddenimports=["pystray._win32", "webview.platforms.winforms", "webview.platforms.edgechromium",
                   "pdfplumber", "pypdfium2", "PIL", "csv", "zipfile", "xml.etree.ElementTree", "collections", "argparse",
                   "urllib.request", "base64", "decimal", "fractions", "datetime", "html", "posixpath", "tempfile",
                   "concurrent.futures", "threading", "hashlib", "struct", "json", "statistics", "subprocess", "shutil",
                   # 信件（.msg、.eml）轉檔用到的
                   "email", "email.policy", "email.parser", "email.utils", "email.message", "email.contentmanager",
                   "email.headerregistry", "html.parser", "urllib.parse", "zlib"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [],
    exclude_binaries=True, name="Deska",
    console=False,  # 常駐系統匣的程式不需要主控台視窗
    icon=exe_icon(),
    version=exe_version(),
)
COLLECT(exe, analysis.binaries, analysis.datas, name="Deska")
