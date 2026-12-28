"""關於與支援：這台電腦的狀態，以及給同事或 IT 幫忙看問題用的診斷資料。

診斷資料是一個 zip，原則是「看得出哪裡壞了，但看不到使用者做了什麼」：
會放：版本與狀態表、設定（金鑰欄位整個拿掉）、最近 7 天的紀錄檔、知識庫的名稱與位置。
不放：金鑰、問過的問題與回答、知識庫的內容、筆記與隨手記。
紀錄檔本來就不記問題與回答的文字（只記時間、字數、錯誤訊息），這裡另外把看起來像金鑰或通行碼的字串遮掉。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import sys
import zipfile
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import __version__, buildinfo, converter, gitsetup, kbmanager, paths
from .modeltest import test_model
from .settings import Settings

log = logging.getLogger("deska")

LOG_KEEP_DAYS = 7
REDACTED = "（已移除）"
_LOG_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_LOG_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
# 看起來像通行碼的片段：網址上的 token、Authorization 的值、常見的金鑰開頭。
_SECRETS = (
    re.compile(r"(?i)(token=)[^\s&\"']+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)((?:api[-_]?key|authorization|x-api-key)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]{6,}"),
    re.compile(r"()\bsk-[A-Za-z0-9_-]{8,}"),
)
_SETTING_SECRETS = ("api_key", "api_key_protected")
# 設定裡是使用者自己寫的文字，可能提到工作內容，診斷用不到。
_SETTING_PRIVATE = ("custom_prompt",)

OK, BAD, OFF = "ok", "bad", "off"


def row(key: str, title: str, state: str, detail: str, fix: str = "") -> dict[str, str]:
    """狀態表的一列。state：ok 正常、bad 要處理、off 沒有用到（不算問題）。fix 是要處理時該怎麼做。"""
    return {"key": key, "title": title, "state": state, "detail": detail, "fix": fix}


def _model_row(settings: Settings) -> dict[str, str]:
    model = settings.model
    if not model.is_configured:
        return row("model", "模型連線", BAD, "還沒填模型的 URL 與名稱", "到「模型」分頁填好後按「測試連線」")
    ok, message = test_model(model)
    return row("model", "模型連線", OK if ok else BAD, f"{model.model}：{message}", "" if ok else "到「模型」分頁確認 URL、名稱與金鑰")


def _service_row(service_error: str | None, running: bool, configured: bool) -> dict[str, str]:
    if service_error:
        return row("service", "問答服務", BAD, service_error, "重新啟動 Deska；還是不行就匯出診斷資料")
    if not configured:
        return row("service", "問答服務", OFF, "模型設定好之後才會啟動")
    return row("service", "問答服務", OK, "執行中" if running else "待命中，第一次提問時啟動")


def _kb_row() -> dict[str, str]:
    found, error = kbmanager.list_knowledge_bases()
    if error:
        return row("kb", "知識庫", BAD, error, "確認安裝資料夾完整")
    broken = [kb for kb in found if kb.problem]
    outdated = [kb for kb in broken if kb.needs_update]
    using = [kb for kb in found if kb.enabled and not kb.problem]
    if outdated:
        return row("kb", "知識庫", BAD, f"{len(using)} 個使用中；{len(outdated)} 個是比較新的 Deska 建立的，這一版讀不了", "更新 Deska")
    if broken:
        return row("kb", "知識庫", BAD, f"{len(using)} 個使用中；{len(broken)} 個有問題", "到「知識庫」分頁看原因")
    return row("kb", "知識庫", OK if found else OFF, f"{len(using)} 個使用中" if found else "還沒有加入任何知識庫")


def _team_row(team_state: dict[str, Any]) -> dict[str, str]:
    roots = team_state.get("roots") or []
    if not roots:
        return row("team", "團隊共享位置", OFF, "還沒有設定")
    problems = team_state.get("problems") or []
    count = len([entry for entry in team_state.get("entries") or [] if entry.get("ok")])
    if problems:
        return row("team", "團隊共享位置", BAD, "；".join(str(item) for item in problems), "確認網路磁碟連得上、路徑沒有改")
    return row("team", "團隊共享位置", OK, f"{len(roots)} 個位置，找到 {count} 個知識庫")


def _converter_row() -> dict[str, str]:
    available, reason = converter.tomd_available()
    if not available:
        return row("converter", "轉檔需要的套件", BAD, reason, "沒有它仍可加入文字檔，但 PDF 與 Office 檔無法轉檔")
    return row("converter", "轉檔需要的套件", OK, "可以轉 PDF 與 Office 檔")


def _notes_row(notes: Any) -> dict[str, str]:
    try:
        store = notes.store
        root = Path(store.root)
        organized = len(store.list_notes())
        waiting = len([page for page in store.list_pages() if str(page.get("md") or "").strip()])
        reminders = len([item for item in store.list_reminders() if not item.get("done")])
        probe = root / ".deska-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as err:
        return row("notes", "筆記本", BAD, f"筆記存放的位置無法寫入：{err}", "到「筆記」分頁換一個存放位置")
    return row("notes", "筆記本", OK, f"{organized} 頁筆記、{waiting} 頁隨手記待整理、{reminders} 筆提醒；存放在 {root}")


def _git_row() -> dict[str, str]:
    git = gitsetup.find_git()
    if not git:
        return row("git", "git", BAD, "找不到 git", "共享知識庫與「加入我的知識庫」需要它。安裝方式見：設定 → 關於與支援 → 重新開始導覽")
    return row("git", "git", OK, git)


def status_rows(core: Any) -> list[dict[str, str]]:
    """這台電腦的狀態表。會實際連一次模型，所以要在背景執行緒呼叫。每一項各自失敗，不會讓整張表出不來。"""
    settings: Settings = core.settings
    checks: list[tuple[str, str, Callable[[], dict[str, str]]]] = [
        ("model", "模型連線", lambda: _model_row(settings)),
        ("service", "問答服務", lambda: _service_row(core._service_error, core.service.running, settings.model.is_configured)),  # noqa: SLF001
        ("kb", "知識庫", _kb_row),
        ("team", "團隊共享位置", lambda: _team_row(core.team_state())),
        ("converter", "轉檔需要的套件", _converter_row),
        ("notes", "筆記本", lambda: _notes_row(core.notes)),
        ("git", "git", _git_row),
    ]
    rows = []
    for key, title, check in checks:
        try:
            rows.append(check())
        except Exception as err:  # noqa: BLE001 - 一項檢查出錯不能讓其他項看不到
            log.exception("狀態檢查失敗：%s", key)
            rows.append(row(key, title, BAD, f"檢查時發生錯誤：{err}", "匯出診斷資料給協助的人"))
    return rows


def about(core: Any) -> dict[str, Any]:
    return {
        "version": buildinfo.label(),
        "kbFormat": kbmanager.supported_format(),
        "installDir": str(paths.install_dir()),
        "built": buildinfo.built(),
        "dataDir": str(paths.data_dir()),
        "system": platform.platform(),
    }


def version_text(info: dict[str, Any]) -> str:
    """「複製版本資訊」貼出去的文字。"""
    return "\n".join([
        f"Deska {info['version']}",
        f"知識庫格式：第 {info['kbFormat']} 版",
        f"系統：{info['system']}",
        f"安裝位置：{info['installDir']}",
    ])


# ---- 診斷資料 ----

def redact(text: str, secrets: list[str]) -> str:
    """把金鑰與看起來像通行碼的字串遮掉。secrets 是設定裡實際的金鑰，一字不差的也遮。"""
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, REDACTED)
    for pattern in _SECRETS:
        text = pattern.sub(lambda found: found.group(1) + REDACTED, text)
    return text


def recent_log(text: str, now: datetime, days: int = LOG_KEEP_DAYS) -> str:
    """只留最近幾天的紀錄。沒有時間開頭的行（錯誤的堆疊）跟著它上面那一行走。"""
    cutoff = now - timedelta(days=days)
    kept, keeping = [], False
    for line in text.splitlines():
        stamp = _LOG_TIME.match(line)
        if stamp:
            try:
                keeping = datetime.strptime(stamp.group(1), _LOG_TIME_FORMAT) >= cutoff
            except ValueError:
                keeping = False
        if keeping:
            kept.append(line)
    return "\n".join(kept) + ("\n" if kept else "")


def safe_settings(settings: Settings) -> dict[str, Any]:
    """設定檔的內容，拿掉金鑰與使用者自己寫的提示詞。"""
    data = asdict(settings)
    for section in data.values():
        if isinstance(section, dict):
            for name in (*_SETTING_SECRETS, *_SETTING_PRIVATE):
                if name in section:
                    section[name] = REDACTED if section[name] else ""
    return data


def _log_files() -> list[Path]:
    main = paths.log_file()
    # RotatingFileHandler 的舊檔：deska.log.1、deska.log.2（數字越大越舊）
    return [path for path in (main.with_name(main.name + ".2"), main.with_name(main.name + ".1"), main) if path.is_file()]


def default_folder() -> Path:
    """診斷資料預設存到桌面；沒有桌面資料夾就放使用者的家目錄。"""
    desktop = Path.home() / "Desktop"
    return desktop if desktop.is_dir() else Path.home()


def export(core: Any, folder: Path | None = None, now: datetime | None = None) -> Path:
    """把診斷資料存成 zip，回傳檔案路徑。寫不進去時丟出 OSError。"""
    now = now or datetime.now()
    settings: Settings = core.settings
    secrets = [settings.model.api_key, settings.organize.api_key]
    info = about(core)
    rows = status_rows(core)
    found, error = kbmanager.list_knowledge_bases()
    knowledge = {
        "error": error,
        "knowledgeBases": [{"name": kb.name, "title": kb.title, "kind": kb.kind, "target": kb.target, "enabled": kb.enabled,
                            "problem": kb.problem} for kb in found],
        "teamRoots": list(settings.team_roots),
    }
    state_names = {OK: "正常", BAD: "要處理", OFF: "沒有用到"}
    summary = [version_text(info), f"資料位置：{info['dataDir']}", f"匯出時間：{now.strftime('%Y-%m-%d %H:%M')}", "", "這台電腦的狀態："]
    summary += [f"- {item['title']}：{state_names[item['state']]}　{item['detail']}" + (f"　→ {item['fix']}" if item["fix"] else "") for item in rows]
    summary += ["", "這個壓縮檔裡沒有：金鑰、問過的問題與回答、知識庫的內容、筆記與隨手記。"]
    logs = "".join(recent_log(path.read_text(encoding="utf-8", errors="replace"), now) for path in _log_files())

    target = (folder or default_folder()) / f"Deska-診斷-{now.strftime('%Y%m%d-%H%M')}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("狀態.txt", redact("\n".join(summary) + "\n", secrets))
        archive.writestr("設定.json", redact(json.dumps(safe_settings(settings), ensure_ascii=False, indent=2), secrets))
        archive.writestr("知識庫.json", redact(json.dumps(knowledge, ensure_ascii=False, indent=2), secrets))
        archive.writestr("紀錄檔.log", redact(logs, secrets))
    return target


def reveal(path: Path) -> None:
    """在檔案總管選取這個檔案。"""
    if os.name == "nt":
        import subprocess

        subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603, S607 - 固定的系統程式，路徑是剛寫出的檔案
