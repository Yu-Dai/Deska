"""環境檢查（第 0 階段）：確認這台電腦具備 Deska 需要的東西，並把結果寫成報告。

    python -m deska.envcheck        或打包後的  Deska.exe --check

每一項都會寫「通過」或「未通過」，未通過時附上原因與處理方式。
視窗相關的項目（透明視窗、系統匣圖示、熱鍵叫出輸入框）要實際啟動 Deska 用眼睛確認，清單在報告最後。
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from typing import Callable

from . import __version__, converter, kbmanager, paths, secretstore
from .hotkey import HotkeyListener
from .service import AgentService, ServiceError
from .settings import DEFAULT_HOTKEY, Settings, apply_update

MIN_NODE = (22, 18)
COMMAND_TIMEOUT_SECONDS = 30
_WEBVIEW2_CLIENT = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_WEBVIEW2_CLIENT_USER = r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_CREATE_NO_WINDOW = 0x08000000

Check = tuple[str, Callable[[], str]]


class Failed(Exception):
    """檢查沒過。訊息要寫出原因與處理方式。"""


def _run(*command: str) -> str:
    done = subprocess.run(  # noqa: S603 - 固定的檢查指令
        list(command), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=COMMAND_TIMEOUT_SECONDS,
        stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if done.returncode != 0:
        raise Failed(f"指令 {' '.join(command)} 失敗：{(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout.strip()


def check_node() -> str:
    node = paths.node_exe()
    if not node:
        raise Failed("找不到 Node.js。安裝包應該內附 runtime/node；請確認安裝資料夾完整，或另外安裝 Node 22.18 以上")
    version = _run(node, "--version")
    numbers = tuple(int(part) for part in re.findall(r"\d+", version)[:2])
    if numbers < MIN_NODE:
        raise Failed(f"Node 版本是 {version}，需要 {MIN_NODE[0]}.{MIN_NODE[1]} 以上")
    return f"{version}（{node}）"


def check_agent_service() -> str:
    # 用一個不會真的被連線的位址啟動服務，只確認服務本身起得來（Node 能直接執行骨幹、打包的依賴可載入）。
    settings = apply_update(Settings(), {"model": {"base_url": "http://127.0.0.1:9/v1", "model": "envcheck"}})
    service = AgentService()
    try:
        service.start(settings)
        warnings = "；".join(service.warnings)
        return f"已啟動並取得位址 {service.url}" + (f"。注意：{warnings}" if warnings else "")
    except ServiceError as err:
        raise Failed(str(err)) from err
    finally:
        service.stop()


def check_llm_wiki() -> str:
    script = paths.kb_cli_script()
    if not script.exists():
        raise Failed(f"找不到知識庫工具：{script}。安裝包應該內附 runtime/llm-wiki")
    if not (paths.wiki_dir() / "node_modules").exists():
        raise Failed(f"{paths.wiki_dir()} 裡沒有 node_modules。打包時要在可連網的電腦執行 npm ci --omit=dev")
    listed, error = kbmanager.list_knowledge_bases()
    if error:
        raise Failed(f"kb 指令無法執行：{error}")
    if not (paths.wiki_skills_dir() / "wiki-maintain" / "SKILL.md").exists():
        raise Failed(f"kb 指令可用，但找不到 wiki-maintain skill（預期在 {paths.wiki_skills_dir()}）。問答不受影響，但「加入我的知識庫」需要它")
    return f"kb 指令可用，目前掛載設定裡有 {len(listed)} 個知識庫"


def check_converter() -> str:
    available, reason = converter.tomd_available()
    if not available:
        raise Failed(reason + "。沒有它仍可加入文字檔，但 PDF 與 Office 檔無法轉檔")
    # 真的把轉檔腳本載入一次：打包後它用到的模組有沒有一起帶進來，只有實際載入才知道。
    code, output = converter._run_tomd(["--help"], "")  # noqa: SLF001 - 同一個套件內的檢查
    if code != 0 or "to_markdown" not in output:
        raise Failed(f"轉檔腳本無法載入：{output.strip()[-300:]}")
    try:
        import pdfplumber  # noqa: F401
        import pypdfium2  # noqa: F401
    except ImportError as err:
        raise Failed(f"轉檔工具在，但缺少 PDF 套件（{err.name}）。Office 檔可以轉，PDF 不行。請安裝 requirements.txt 裡的套件") from err
    return f"to-markdown 可用（{paths.tomd_dir()}），PDF 套件已安裝"


def check_git() -> str:
    git = shutil.which("git")
    if not git:
        raise Failed("找不到 git。共享知識庫與「加入我的知識庫」需要 git，請先安裝 Git for Windows")
    return _run(git, "--version")


def check_webview2() -> str:
    if sys.platform != "win32":
        raise Failed("不是 Windows，略過（Deska 的視窗需要 Windows 的 WebView2）")
    import winreg

    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, _WEBVIEW2_CLIENT), (winreg.HKEY_CURRENT_USER, _WEBVIEW2_CLIENT_USER)):
        try:
            with winreg.OpenKey(hive, key) as handle:
                version = winreg.QueryValueEx(handle, "pv")[0]
                if version and version != "0.0.0.0":
                    return f"WebView2 Runtime {version}"
        except OSError:
            continue
    raise Failed("沒有偵測到 WebView2 Runtime。Windows 11 內建；Windows 10 請安裝 Microsoft Edge WebView2 Runtime（Evergreen）")


def check_key_storage() -> str:
    sample = "envcheck-金鑰-123"
    if secretstore.unprotect(secretstore.protect(sample)) != sample:
        raise Failed("金鑰加密後無法還原")
    if not secretstore.IS_ENCRYPTED:
        raise Failed("不是 Windows，金鑰不會加密（只供開發測試）")
    return "DPAPI 加密與還原正常"


def check_hotkey() -> str:
    listener = HotkeyListener(lambda: None)
    error = listener.start(DEFAULT_HOTKEY)
    listener.stop()
    if error:
        raise Failed(error)
    return f"預設熱鍵 {DEFAULT_HOTKEY} 可以註冊"


def check_data_dir() -> str:
    probe = paths.data_dir() / "envcheck.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as err:
        raise Failed(f"無法寫入 {paths.data_dir()}：{err}") from err
    return str(paths.data_dir())


CHECKS: list[Check] = [
    ("使用者資料夾可寫入", check_data_dir),
    ("Node.js", check_node),
    ("Agent 服務可啟動", check_agent_service),
    ("知識庫工具（llm-wiki）", check_llm_wiki),
    ("轉檔工具（to-markdown）", check_converter),
    ("git", check_git),
    ("WebView2 Runtime", check_webview2),
    ("金鑰加密", check_key_storage),
    ("全域熱鍵", check_hotkey),
]

MANUAL_ITEMS = [
    "啟動 Deska 後，系統匣（右下角）出現 Deska 圖示，右鍵有「提問、開啟對話、設定、結束」",
    f"按 {DEFAULT_HOTKEY}，螢幕底部出現輸入框；輸入框四周是透明的，沒有白色或黑色方塊",
    "輸入多行文字時，輸入框往上長高，底邊位置不變",
    "送出問題後，右下角出現緩慢起伏的圓形圖示，四周透明",
    "回答完成後圓形圖示停止起伏並顯示未讀數字，點它會開啟聊天面板",
    "圓形圖示與輸入框都不會在工作列多出按鈕",
    "聊天面板與設定頁的文字清晰，沒有因為螢幕縮放（125%、150%）而模糊或位置跑掉",
    "系統匣右鍵選「加入我的知識庫」會開啟視窗；在設定頁打開右鍵選單後，檔案總管對檔案按右鍵（Windows 11 要先點「顯示其他選項」）看得到「加入我的知識庫」",
    "防毒或應用程式管制沒有攔下 Deska.exe 與 runtime\\node\\node.exe",
]


def run_checks() -> tuple[str, bool]:
    lines = [f"Deska 環境檢查  版本 {__version__}", f"系統：{platform.platform()}　Python {platform.python_version()}", ""]
    all_passed = True
    for title, check in CHECKS:
        try:
            lines.append(f"[通過]   {title}：{check()}")
        except Failed as err:
            all_passed = False
            lines.append(f"[未通過] {title}：{err}")
        except Exception as err:  # noqa: BLE001 - 檢查程式自己出錯也要寫進報告，不能讓報告中斷
            all_passed = False
            lines.append(f"[未通過] {title}：檢查時發生未預期的錯誤：{err!r}")
    lines += ["", "結果：" + ("以上項目全部通過。" if all_passed else "有項目未通過，請依各項的說明處理。"), "",
              "以下項目要啟動 Deska 後用眼睛確認：", *[f"  [ ] {item}" for item in MANUAL_ITEMS]]
    return "\n".join(lines) + "\n", all_passed


def main() -> int:
    report, passed = run_checks()
    target = paths.data_dir() / "check-report.txt"
    target.write_text(report, encoding="utf-8")
    try:
        print(report)
        print(f"報告已存到：{target}")
    except (OSError, ValueError, AttributeError):
        pass  # 打包成沒有主控台的程式時沒有地方可以印
    if getattr(sys, "frozen", False) and os.name == "nt":
        os.startfile(target)  # noqa: S606 - 用記事本開啟剛寫好的報告
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
