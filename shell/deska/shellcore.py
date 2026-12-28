"""殼層的行為：什麼時候顯示哪個視窗、通知怎麼出現、設定與知識庫變更後要做什麼。

這裡不直接碰 pywebview 或 Win32。視窗操作透過 Ui 介面完成，所以整個流程可以在任何平台上測試。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Protocol

from . import __version__, artifacts, autostart, buildinfo, gitsetup, catalog, citations, contextmenu, converter, exttools, ingest, kbmanager, links, nothink, packmap, paths, removal, scope as scope_module, skills as skills_module, sourcelist, support, teamdir, versions
from . import settings as settings_module
from .client import ApiError
from .modeltest import test_model
from .notes.modelclient import ModelError
from .notes import osutil as noteos
from .notes.core import WINDOWS as NOTE_WINDOWS, NotesCore
from .service import AgentService, ServiceError
from .settings import AFTER_SEND_ORB, AFTER_SEND_STAY, Settings
from .outbox import Outbox
from .tasks import STATUS_FAILED, STATUS_RUNNING, Coordinator, Task

log = logging.getLogger("deska")

# 右鍵多選時，最後一個檔案到了之後等這麼久沒有新的，才當成整批到齊、可以送出。
RECEIVE_SETTLE_SECONDS = 5.0
REMOTE_CHECK_SECONDS = 60.0  # 同一個知識庫多久才再連一次共享位置看有沒有更新
WINDOW_INPUT = "input"
WINDOW_ORB = "orb"
WINDOW_VIEWER = "viewer"
MAX_PAGE_IMAGES = 200
MAX_LINK_CHECKS = 40  # 一則回答最多確認幾個看起來像出處的文字
WINDOW_CHAT = "chat"
WINDOW_SETTINGS = "settings"
WINDOW_ADD = "addkb"
WINDOW_TOUR = "tour"
# 每隔多久檢查一次知識庫的目錄有沒有在 Deska 以外被更新。只看檔案的修改時間，成本很低。
CATALOG_CHECK_SECONDS = 60
DUPLICATE_CHECK_MAX_FILES = 50  # 加入檔案時最多比對幾份（每一份都要先很快地轉成文字）


class Ui(Protocol):
    def show(self, name: str, focus: bool = True) -> None: ...
    def hide(self, name: str) -> None: ...
    def emit(self, name: str, event: str, payload: Any) -> None: ...
    def set_input_height(self, height: int) -> None: ...
    def pick_folder(self) -> str | None: ...
    def set_hotkey(self, hotkey: str) -> str | None: ...
    def set_note_hotkey(self, hotkey: str) -> str | None: ...
    def is_visible(self, name: str) -> bool: ...
    def resize_sticky(self, width: int, height: int) -> None: ...
    def set_tray_state(self, running: int, unread: int) -> None: ...
    def pick_files(self) -> list[str]: ...
    def pick_save_path(self, filename: str) -> str | None: ...
    def move_orb(self, dx: int, dy: int) -> tuple[int, int] | None: ...
    def reset_positions(self) -> None: ...


_SUBAGENT_KEPT = ("turn.started", "assistant.message", "tool.result", "error")


def _subagent_progress(event: dict[str, Any]) -> dict[str, Any] | None:
    """把分頭查詢轉發上來的事件縮成畫面要的樣子；不需要顯示的回傳 None。"""
    inner = event.get("event")
    if not isinstance(inner, dict) or inner.get("type") not in _SUBAGENT_KEPT:
        return None
    kind = inner["type"]
    slim: dict[str, Any] = {"type": kind}
    if kind == "assistant.message":
        slim["toolCalls"] = [{"name": call.get("name"), "input": call.get("input")} for call in inner.get("toolCalls") or [] if isinstance(call, dict)]
    elif kind == "error":
        slim["message"] = str(inner.get("message", ""))[:200]
    return {"type": "subagent.event", "subagentId": event.get("subagentId"), "event": slim}


class _NotesKb:
    """筆記本「加入知識庫」用到的功能（notes.core.KbHost）。"""

    def __init__(self, core: "ShellCore") -> None:
        self._core = core

    def targets(self) -> list[dict[str, Any]]:
        try:
            return ingest.targets()
        except ingest.IngestError as err:
            raise ValueError(str(err)) from err

    def submit(self, folder: Path, target: str) -> str:
        # 筆記是純文字，不用轉檔；一次只帶這幾份，所以知識庫裡其他的筆記不算「不見了」。
        try:
            return self._core.ingest.submit([str(folder)], target, converter.MODE_FAST, partial=True).id
        except ingest.IngestError as err:
            raise ValueError(str(err)) from err

    def job_state(self, job_id: str) -> str | None:
        return self._core.ingest.job_state(job_id)

    def open_progress(self) -> None:
        self._core.open_add([])

    def ask(self) -> None:
        self._core.show_input()

    def open_chat(self) -> None:
        self._core.open_chat(None)

    def export_dir(self) -> Path:
        return paths.ingest_dir() / "notes-export"


class ShellCore:
    def __init__(self, ui: Ui) -> None:
        self.ui = ui
        self.outbox = Outbox(ui.emit)
        self.settings: Settings = settings_module.load(paths.settings_file())
        self.service = AgentService(on_log=lambda line: log.info("agent: %s", line))
        self.coordinator = Coordinator(self.service, lambda: self.settings)
        self.coordinator.on_event = self._on_session_event
        self.coordinator.on_activity = lambda running: self._publish_activity()
        self.coordinator.on_finished = self._on_finished
        self._chat_session: str | None = None
        self._chat_visible = False
        self._view: dict[str, Any] | None = None
        self._unread: set[str] = set()
        self._last_failed = False
        self._service_error: str | None = None
        self._hotkey_error: str | None = None
        self._initial_tab: str | None = None
        self._restart_lock = threading.Lock()
        self.ingest = ingest.IngestManager(lambda: self.settings, self._on_ingest_change)
        # 團隊知識庫目錄（共享位置上有哪些知識庫）與加入檔案時的查重。
        self.team = teamdir.Directory()
        self.team.on_change = lambda: self.ui.emit(WINDOW_SETTINGS, "team", self.team_state())
        self._dup_lock = threading.Lock()
        self._dup_key: tuple = ()
        self._dup_result: dict[str, Any] | None = None
        self._dup_running: tuple | None = None
        self._dup_texts: dict[tuple, dict[str, Any]] = {}
        self._add_paths: list[str] = []
        # 右鍵多選時，檔案總管一個檔案啟動一次，路徑是陸續進來的：記下最後一個什麼時候到、這一批到了幾個。
        self._add_arrived_at = 0.0
        self._add_arrived = 0
        self._ingest_states: dict[str, str] = {}
        # 連到共享位置查到的最新狀態（知識庫資料夾 → 狀態）與上次查的時間。查詢在背景做，設定頁不用等。
        self._remote_seen: dict[str, dict[str, Any]] = {}
        self._remote_checked: dict[str, float] = {}
        self._remote_lock = threading.Lock()
        self._ingest_step: tuple[str, str] = ("", "")
        self._stop = threading.Event()
        self.notes = NotesCore(ui, lambda: self.settings, lambda: settings_module.save(paths.settings_file(), self.settings),
                               lambda tab: self.open_settings(tab), kb=_NotesKb(self), open_image=self._open_note_image,
                               post=lambda window, event, payload: self.outbox.post(window, event, payload))
        self.catalog_check_seconds = CATALOG_CHECK_SECONDS

    # ---- 啟動與結束 ----

    def start(self) -> None:
        kbmanager.ensure_config()
        contextmenu.refresh()
        self._hotkey_error = self.ui.set_hotkey(self.settings.window.hotkey)
        self.notes.start()
        if self.settings.team_roots:
            self.team.refresh(self.settings.team_roots)
        if self.settings.window.auto_launch:
            autostart.apply(True)  # 資料夾搬過位置的話，把登錄檔裡的路徑更新成現在的
        if self.settings.model.is_configured:
            # 先把服務開起來，第一次提問就不用等。失敗不擋啟動，問題會顯示在設定頁。
            threading.Thread(target=self._start_service_quietly, name="deska-service-start", daemon=True).start()
        elif self.settings.window.tour_seen:
            self.open_settings("model")
        if not self.settings.window.tour_seen:
            # 第一次啟動：帶著走一遍（連上模型、團隊共享位置、挑知識庫、認識筆記）。看過或略過之後不再自動出現。
            # 模型已經設定好（例如團隊預設值帶進來的）也一樣要出現：否則第一次開只會縮到系統匣，看起來像閃退。
            self.open_tour()
        threading.Thread(target=self._watch_catalog, name="deska-catalog-watch", daemon=True).start()

    def _watch_catalog(self) -> None:
        """知識庫在 Deska 以外被更新時（例如用 Kilo Code 入庫、共享知識庫同步到新版），
        重啟問答服務讓系統提示裡的目錄跟上。有回答正在進行時先不動，等空閒再更新。"""
        while not self._stop.wait(self.catalog_check_seconds):
            try:
                if self.service.running and catalog.is_stale() and self.coordinator.running_count() == 0:
                    log.info("知識庫目錄有更新，重新載入")
                    self._restart_service()
            except Exception:  # noqa: BLE001 - 背景檢查出錯不能影響主要功能，下一輪再試
                log.exception("檢查知識庫目錄時發生錯誤")

    def _start_service_quietly(self) -> None:
        try:
            self.coordinator.client()
            self._service_error = None
        except ServiceError as err:
            self._service_error = str(err)
            log.warning("服務啟動失敗：%s", err)
        self._publish_state()

    def shutdown(self) -> None:
        self._stop.set()
        self.notes.stop()
        self.outbox.stop()
        self.ingest.stop_all()
        self.coordinator.stop()

    # ---- 視窗 ----

    def show_input(self) -> None:
        self.ui.show(WINDOW_INPUT)
        self.ui.emit(WINDOW_INPUT, "shown", {})

    def hide_window(self, name: str) -> None:
        if name not in (WINDOW_INPUT, WINDOW_ORB, WINDOW_VIEWER, WINDOW_CHAT, WINDOW_SETTINGS, WINDOW_ADD, WINDOW_TOUR, *NOTE_WINDOWS):
            return
        self.ui.hide(name)
        if name == WINDOW_CHAT:
            self._chat_visible = False
            self._refresh_orb()

    def open_chat(self, session_id: str | None) -> None:
        target = session_id or self.coordinator.latest_session_id()
        self._chat_session = target
        if target:
            self._mark_read(target)
        self._chat_visible = True
        self.ui.show(WINDOW_CHAT)
        self.ui.emit(WINDOW_CHAT, "open-session", {"sessionId": target})
        self.ui.hide(WINDOW_INPUT)
        self._refresh_orb()

    def open_viewer(self, payload: dict[str, Any]) -> None:
        """把一張圖（流程圖的 SVG 或圖片網址）放到可以縮放的大視窗。"""
        self._view = payload
        self._view_file = None   # 檢視的是知識庫裡的本機檔案時，open_link 會接著填上
        self._view_artifact = None   # 檢視的是對話裡的成品時，open_artifact 會接著填上
        self.ui.show(WINDOW_VIEWER)
        self.ui.emit(WINDOW_VIEWER, "view", payload)

    def _open_note_image(self, content: str, title: str, file: Path | None) -> None:
        """筆記裡的圖片：和對話裡的圖片一樣放到檢視視窗。"""
        self.open_viewer({"kind": "image", "title": title, "content": content, "canReveal": file is not None})
        self._view_file = file

    def open_link(self, request: dict[str, Any]) -> dict[str, Any]:
        """開啟回答或頁面裡的連結。網址交給系統的瀏覽器；知識庫裡的檔案由這裡找出來：
        文字檔在檢視視窗排版顯示，圖片在檢視視窗放大，其他檔案用系統預設的程式開。"""
        href = str(request.get("href") or "")
        if links.is_external(href):
            import webbrowser

            return {"ok": bool(webbrowser.open(href)), "message": ""}
        source = request.get("from") if isinstance(request.get("from"), dict) else {}
        base = "/".join(str(source.get("path") or "").split("/")[:-1])
        matches, tried, error = links.resolve(href, str(request.get("kb") or source.get("kb") or ""), base)
        if error:
            return {"ok": False, "message": error}
        if not matches and source:
            # 頁面裡的連結先在同一個知識庫找；找不到再找其他知識庫。
            matches, tried, _ = links.resolve(href, str(request.get("kb") or ""), base)
        if not matches:
            return {"ok": False, "message": "知識庫裡找不到這個檔案。找過的位置：" + "、".join(tried[:6])}
        if len(matches) > 1:
            return {"ok": False, "choices": [match.as_dict() for match in matches],
                    "message": "有好幾個知識庫都有這個檔案，請選一個："}
        match = matches[0]
        title = f"{match.title}／{match.path}"
        suffix = os.path.splitext(match.path)[1].lower()
        local = links.local_file(match)
        if suffix in links.IMAGE_SUFFIXES and local is not None:
            self.open_viewer({"kind": "image", "title": title, "content": local.as_uri(), "canReveal": True})
            self._view_file = local
            return {"ok": True, "message": ""}
        if suffix in links.TEXT_SUFFIXES or local is None:
            text = links.read_text(match)
            if text is None:
                return {"ok": False, "message": f"讀不到這個檔案，或檔案太大：{match.path}"}
            # 共享知識庫的檔案是直接從共享位置讀的，本機沒有這個檔案，所以不能在檔案總管裡顯示。
            self.open_viewer({"kind": "page", "title": title, "content": text, "kb": match.kb, "path": match.path, "canReveal": local is not None})
            self._view_file = local
            return {"ok": True, "message": ""}
        if not hasattr(os, "startfile"):
            return {"ok": False, "message": f"這個檔案要用其他程式開啟：{local}"}
        os.startfile(str(local))  # noqa: S606 - 路徑是在使用者自己掛載的知識庫底下找到的檔案
        return {"ok": True, "message": ""}

    def page_images(self, request: dict[str, Any]) -> dict[str, str]:
        """檢視視窗裡一頁引用的圖片各在哪裡。知識庫裡的圖片路徑是從知識庫根目錄寫起的（assets/…），
        畫面自己找不到，由這裡對到實際的檔案。先在這一頁所在的知識庫找，路徑相對於這一頁或從根目錄寫起都認。找不到的不回傳。"""
        kb_name = str(request.get("kb") or "")
        base = "/".join(str(request.get("path") or "").split("/")[:-1])
        found: dict[str, str] = {}
        for src in list(dict.fromkeys(str(item) for item in request.get("srcs") or []))[:MAX_PAGE_IMAGES]:
            if links.is_external(src) or src.startswith("data:"):
                continue
            matches, _, error = links.resolve(src, kb_name, base)
            if error:
                break
            url = links.image_url(matches[0]) if matches else None
            if url:
                found[src] = url
        return found

    def known_links(self, hrefs: list[str]) -> list[str]:
        """這些文字裡，哪些真的是已掛載知識庫裡的檔案。回答裡模型常把出處寫成一般文字而不是連結，畫面用這個決定哪些可以點。"""
        found = []
        for href in list(dict.fromkeys(str(item) for item in hrefs))[:MAX_LINK_CHECKS]:
            if links.is_external(href):
                continue
            matches, _, error = links.resolve(href)
            if error:
                break
            if matches:
                found.append(href)
        return found

    def page_facts(self, reads: list[dict[str, Any]]) -> dict[str, Any]:
        """這一輪回答讀過的頁面各是什麼時候入庫的，畫面列在回答下面。"""
        return citations.facts(reads)

    def report_error(self, payload: dict[str, Any]) -> dict[str, Any]:
        """使用者說回答根據的頁面有錯。可以寫的知識庫：把更正存成一份小來源走入庫流程（整理模型改頁面，一樣由使用者確認合併），
        這樣更正本身有紀錄可查。唯讀的知識庫改不了：告訴使用者擁有者是誰，請他直接找對方。"""
        name = str(payload.get("kb") or "")
        note = str(payload.get("note") or "").strip()
        pages = [str(page) for page in payload.get("pages") or [] if str(page).strip()][:citations.MAX_PAGES]
        if not note:
            return {"ok": False, "message": "請寫下哪裡有錯、正確的是什麼"}
        try:
            choice = next((item for item in ingest.targets() if item["name"] == name), None)
        except ingest.IngestError as err:
            return {"ok": False, "message": str(err)}
        if choice is None:
            return {"ok": False, "message": "找不到這個知識庫，可能已經被移除"}
        if not choice["writable"]:
            owner = citations.owner_of(name)
            who = f"擁有者是 {owner}，請直接找他更正" if owner else "請直接找維護這個知識庫的人更正"
            return {"ok": False, "readonly": True, "message": f"「{choice['title']}」在這台電腦上是唯讀的，不能直接修改。{who}。"}
        folder = paths.data_dir() / "corrections"
        folder.mkdir(parents=True, exist_ok=True)
        source = folder / f"內容更正-{time.strftime('%Y%m%d-%H%M%S')}.md"
        source.write_text(citations.correction_text(note, pages, str(payload.get("question") or ""), kbmanager.git_identity()["name"]), encoding="utf-8")
        try:
            self.ingest.submit([str(source)], choice["target"], converter.MODE_FAST)
        except ingest.IngestError as err:
            source.unlink(missing_ok=True)
            return {"ok": False, "message": str(err)}
        return {"ok": True, "message": f"已送去更正「{choice['title']}」。整理完成後到「整理進度」看改了什麼，確認才會合併。"}

    def reveal_view(self) -> dict[str, Any]:
        """在檔案總管中顯示檢視視窗目前開著的檔案。路徑是開啟時記下來的，不收畫面送來的路徑。"""
        target = getattr(self, "_view_file", None)
        if target is None or not target.exists():
            return {"ok": False, "message": "這個檔案不在這台電腦上，或已經被搬走了。"}
        if not noteos.IS_WINDOWS:
            return {"ok": False, "message": f"檔案在：{target}"}
        noteos.reveal_file(target)
        return {"ok": True, "message": ""}

    def current_view(self) -> dict[str, Any] | None:
        return self._view

    # ---- 成品（對話裡模型寫出來的 HTML 頁面）----

    def open_artifact(self, request: dict[str, Any]) -> dict[str, Any]:
        """在檢視視窗打開一場對話裡的成品。頁面已經併成單一檔案並禁止連網，檢視視窗會放進隔離的框架。"""
        try:
            content, page = artifacts.bundle(str(request.get("sessionId") or ""), str(request.get("path") or ""))
        except artifacts.ArtifactError as err:
            return {"ok": False, "message": str(err)}
        self.open_viewer({"kind": "html", "title": artifacts.title_of(page), "content": content, "canReveal": True, "canSave": True})
        self._view_file = page
        self._view_artifact = (content, page.name)
        return {"ok": True, "message": ""}

    def save_artifact(self) -> dict[str, Any]:
        """把檢視視窗開著的成品另存成單一個 HTML 檔。內容是開啟時記下來的，不收畫面送來的內容或路徑。"""
        opened = getattr(self, "_view_artifact", None)
        if opened is None:
            return {"ok": False, "message": "目前沒有開著的成品"}
        content, name = opened
        target = self.ui.pick_save_path(name)
        if not target:
            return {"ok": False, "message": ""}
        path = Path(target)
        if path.suffix.lower() not in artifacts.SUFFIXES:
            path = path.with_name(path.name + ".html")
        try:
            path.write_text(content, encoding="utf-8")
        except OSError as err:
            return {"ok": False, "message": f"存不進去：{err}"}
        return {"ok": True, "message": f"已存到 {path}"}

    # ---- Skill ----

    def skill_list(self) -> dict[str, Any]:
        return {"ok": True, "skills": [skill.public() for skill in skills_module.load()], "folder": str(skills_module.user_dir())}

    def skill_toggle(self, name: str, enabled: bool) -> dict[str, Any]:
        if not any(skill.name == name for skill in skills_module.load()):
            return {"ok": False, "message": "找不到這個 skill，可能已經被移除"}
        skills_module.set_enabled(str(name), bool(enabled))
        self._skills_changed()
        return self.skill_list()

    def skill_refresh(self) -> dict[str, Any]:
        """使用者在資料夾裡放了新的 skill 之後按「重新整理」：重啟問答服務讓它生效。"""
        self._skills_changed()
        return self.skill_list()

    def skill_open_folder(self) -> dict[str, Any]:
        folder = skills_module.user_dir()
        if not hasattr(os, "startfile"):
            return {"ok": False, "message": f"請自行打開這個資料夾：{folder}"}
        os.startfile(str(folder))  # noqa: S606 - 開的是 Deska 自己的資料夾
        return {"ok": True, "message": ""}

    def _skills_changed(self) -> None:
        # 和 MCP 一樣：要重啟問答服務才會生效，放到背景做。
        threading.Thread(target=self._restart_service, name="deska-service-restart", daemon=True).start()

    def open_settings(self, tab: str | None = None) -> None:
        self._initial_tab = tab
        self.ui.show(WINDOW_SETTINGS)
        if tab:
            self.ui.emit(WINDOW_SETTINGS, "select-tab", {"tab": tab})

    # ---- 提問 ----

    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = str(payload.get("text") or "")
        session_id = payload.get("sessionId") or None
        from_chat = session_id is not None or payload.get("fromChat") is True
        # scope：這場對話只查哪幾個知識庫。畫面沒帶（None）就不改；新對話沒帶等於查全部。
        chosen = scope_module.clean(payload.get("scope")) if "scope" in payload else None
        if chosen and scope_module.nothing_left(chosen, {tool.id for tool in exttools.load() if tool.enabled}):
            return {"ok": False, "error": "這場對話把知識庫和 MCP 都關掉了，沒有地方可以查。請在提問範圍裡至少打開一個"}
        try:
            new_id = self.coordinator.submit(text, payload.get("images") or [], payload.get("files") or [], session_id, chosen)
        except ServiceError as err:
            self._service_error = str(err)
            self._publish_state()
            return {"ok": False, "error": str(err)}
        except ApiError as err:
            return {"ok": False, "error": f"送出失敗：{err}"}
        except OSError as err:
            return {"ok": False, "error": f"連不上背景服務：{err}。請稍後再試，或到設定頁確認"}
        self._service_error = None
        self._unread.discard(new_id)
        if chosen:
            scope_module.remember(chosen)
        mode = self.settings.window.after_send
        if from_chat:
            # 在對話視窗裡追問：人就是要看這段對話，視窗留著。只有從熱鍵的輸入框送出才照設定收起。
            self._chat_session = new_id
        else:
            self.ui.hide(WINDOW_INPUT)
            if mode == AFTER_SEND_STAY:
                # 不收起：輸入框換成聊天面板，直接在面板上看回答。
                self.open_chat(new_id)
        self._refresh_orb()
        return {"ok": True, "sessionId": new_id}

    def load_session(self, session_id: str) -> dict[str, Any]:
        try:
            snapshot = self.coordinator.snapshot(session_id)
        except (ServiceError, ApiError, OSError) as err:
            return {"ok": False, "error": f"讀取這段對話失敗：{err}"}
        self._chat_session = session_id
        self._mark_read(session_id)
        return {"ok": True, **snapshot, "scope": scope_module.of_session(session_id)}

    def scope_choices(self) -> dict[str, Any]:
        """提問時可以選的知識庫（設定頁開著、沒有問題的那些），以及上次用過的範圍。"""
        found, error = kbmanager.list_knowledge_bases()
        if error:
            return {"ok": False, "error": error, "choices": [], "last": []}
        choices = [{"name": kb.name, "title": kb.title or kb.name, "kind": kb.kind}
                   for kb in found if kb.enabled and not kb.problem and kb.name]
        names = {choice["name"] for choice in choices}
        # MCP：設定頁開著的那些。這場對話可以個別關掉，或關掉知識庫只用它們。
        tools = [{"id": tool.id, "title": tool.title, "purpose": tool.purpose} for tool in exttools.load() if tool.enabled]
        return {"ok": True, "choices": choices, "tools": tools,
                "last": scope_module.keep_known(scope_module.last(), names, {tool["id"] for tool in tools})}

    def list_sessions(self) -> dict[str, Any]:
        try:
            sessions = self.coordinator.sessions()
        except (ServiceError, ApiError, OSError) as err:
            return {"ok": False, "error": f"讀取對話紀錄失敗：{err}"}
        for item in sessions:
            item["unread"] = item["id"] in self._unread
        return {"ok": True, "sessions": sessions}

    def delete_session(self, session_id: str) -> dict[str, Any]:
        ok, message = self.coordinator.delete_session(str(session_id))
        if ok:
            self._unread.discard(session_id)
            if self._chat_session == session_id:
                self._chat_session = None
            self._publish_activity()
        return {"ok": ok, "message": message}

    def session_state(self, session_id: str) -> dict[str, Any]:
        """對話視窗自己來問「這段對話現在怎樣」：畫面沒收到更新時，靠這個分辨是模型沒有輸出，還是畫面漏接了。
        不經過推送更新的那條路（outbox），所以那條路卡住時這裡照樣答得出來。"""
        task = self.coordinator.task(session_id)
        return {
            "running": bool(task and task.status == STATUS_RUNNING),
            "lastSeq": task.last_seq if task else 0,
            "draftChars": len(task.draft) if task else 0,
            "pushStuckSeconds": round(self.outbox.stuck_seconds()),
        }

    def interrupt(self, session_id: str) -> dict[str, Any]:
        """停止回答。回傳 {"stopped", "forced", "message"}；停不下來時會強制重新啟動問答服務（見 Coordinator.stop_answer）。"""
        try:
            return self.coordinator.stop_answer(session_id)
        except (ServiceError, ApiError, OSError) as err:
            log.exception("停止回答失敗")
            return {"stopped": False, "forced": True, "message": f"停止沒有成功：{err}"}

    def _on_session_event(self, session_id: str, event: dict[str, Any]) -> None:
        if event.get("type") == "subagent.event":
            # 分頭查詢的過程：畫面只需要知道它「現在在做什麼」。逐字輸出不送，其餘只留動作，一次查詢只有十幾筆。
            event = _subagent_progress(event)
            if event is None:
                return
        if session_id == self._chat_session:
            # 這裡是讀取模型輸出的執行緒：只排進佇列，不等畫面。
            self.outbox.post(WINDOW_CHAT, "session-event", {"sessionId": session_id, "event": event})

    def _on_finished(self, task: Task, message: str) -> None:
        # 使用者正看著這段對話時不算未讀。
        watching = self._chat_visible and task.session_id == self._chat_session
        if watching:
            self.coordinator.mark_read(task.session_id)
        else:
            self._last_failed = task.status == STATUS_FAILED
            self._unread.add(task.session_id)
        self._publish_activity()

    def activity(self) -> dict[str, Any]:
        """呼吸圖示與系統匣顯示的狀態。入庫中算「工作中」，等待確認合併的入庫算「未讀」。"""
        return {
            "running": self.coordinator.running_count() + self.ingest.active_count(),
            "unread": len(self._unread) + self.ingest.attention_count(),
            "failed": self._last_failed,
        }

    def _publish_activity(self) -> None:
        state = self.activity()
        self.ui.emit(WINDOW_ORB, "activity", state)
        self.ui.set_tray_state(state["running"], state["unread"])
        self._refresh_orb()

    def _refresh_orb(self) -> None:
        """呼吸圖示只在「設定為呼吸圖示」、聊天面板沒開著、而且有事可看（工作中或有未讀）時出現。"""
        state = self.activity()
        chat_work = self.coordinator.running_count() > 0 or len(self._unread) > 0
        ingest_work = self.ingest.active_count() > 0 or self.ingest.attention_count() > 0
        wanted = self.settings.window.after_send == AFTER_SEND_ORB and ((chat_work and not self._chat_visible) or ingest_work)
        if wanted:
            self.ui.show(WINDOW_ORB)
        else:
            self.ui.hide(WINDOW_ORB)

    def _mark_read(self, session_id: str) -> None:
        self._unread.discard(session_id)
        self.coordinator.mark_read(session_id)
        if not self._unread:
            self._last_failed = False
        state = self.activity()
        self.ui.emit(WINDOW_ORB, "activity", state)
        self.ui.set_tray_state(state["running"], state["unread"])

    def orb_drag(self, dx: int, dy: int, done: bool) -> None:
        """使用者拖曳呼吸圖示。done 為 True 時（放開滑鼠）把位置記下來，下次啟動還在同一個地方。"""
        position = self.ui.move_orb(int(dx), int(dy))
        if done and position is not None:
            self.settings.window.orb_x, self.settings.window.orb_y = position
            settings_module.save(paths.settings_file(), self.settings)

    def remember_input_position(self, x: int, bottom: int) -> None:
        """輸入框被拖到新位置（由視窗層在收起時回報）。記下來，下次在同一個地方出現。"""
        if (self.settings.window.input_x, self.settings.window.input_bottom) != (x, bottom):
            self.settings.window.input_x, self.settings.window.input_bottom = x, bottom
            settings_module.save(paths.settings_file(), self.settings)

    def reset_positions(self) -> dict[str, Any]:
        """把輸入框與呼吸圖示放回預設位置。"""
        window = self.settings.window
        window.orb_x = window.orb_y = window.input_x = window.input_bottom = None
        settings_module.save(paths.settings_file(), self.settings)
        self.ui.reset_positions()
        return {"ok": True}

    def orb_click(self) -> None:
        # 有入庫在等確認、又沒有未讀的回答時，點圖示是去看入庫結果。
        if self.ingest.attention_count() > 0 and not self._unread:
            self.open_add([])
        else:
            self.open_chat(None)

    # ---- 加入我的知識庫 ----

    def open_add(self, new_paths: list[str]) -> None:
        """開啟「加入我的知識庫」視窗。一次選很多檔案按右鍵時會被呼叫很多次，路徑累加在同一個清單。"""
        # 已經在排隊或進行中的工作裡的檔案不再加進清單：多選時晚到的、或同一批又按了一次右鍵的，否則會再送一次。
        busy = {str(Path(path)) for job in self.ingest.jobs() if job["state"] in ingest.ACTIVE_STATES for path in job["inputs"]}
        skipped = [path for path in new_paths if path and str(Path(path)) in busy]
        now = time.time()
        if new_paths:
            if now - self._add_arrived_at > RECEIVE_SETTLE_SECONDS:
                self._add_arrived = 0
            self._add_arrived_at = now
        for path in new_paths:
            if path and path not in self._add_paths and path not in skipped:
                self._add_paths.append(path)
                self._add_arrived += 1  # 只算真的加進清單的：重複送來的、已經在處理的不算
        self.ui.show(WINDOW_ADD)
        state = self.add_state()
        if skipped:
            names = "、".join(Path(path).name for path in skipped[:3]) + (f" 等 {len(skipped)} 個" if len(skipped) > 3 else "")
            state["notice"] = f"{names} 已經在處理中，沒有再加進清單。"
        self.ui.emit(WINDOW_ADD, "add-state", state)

    def _receiving(self) -> dict[str, Any]:
        """右鍵帶進來的檔案是不是還在陸續到：最後一個到了之後等 5 秒，沒有新的才算到齊。"""
        left = RECEIVE_SETTLE_SECONDS - (time.time() - self._add_arrived_at)
        return {"waitMs": max(0, int(left * 1000)), "count": self._add_arrived if left > 0 else 0}

    def add_state(self) -> dict[str, Any]:
        items = converter.scan(self._add_paths)
        try:
            targets, targets_error = ingest.targets(), ""
        except ingest.IngestError as err:
            targets, targets_error = [], str(err)
        precise, precise_reason = converter.precise_ready(self.settings.organize_model())
        tomd, tomd_reason = converter.tomd_available()
        return {
            "paths": list(self._add_paths),
            "items": [{"name": item.source.name, "path": str(item.source), "rel": item.rel, "kind": item.kind, "reason": item.reason} for item in items],
            "truncated": len(items) >= converter.MAX_FILES,
            "targets": targets, "targetsError": targets_error,
            "needsConversion": any(item.kind == "convert" for item in items),
            "bundle": self._bundle_hint(items),
            "converter": {"available": tomd, "reason": tomd_reason},
            "precise": {"available": precise, "reason": precise_reason,
                        "parallel": converter.clamp_parallel(self.settings.model.vision_parallel), "parallelMax": converter.VISION_PARALLEL_MAX},
            "jobs": self.ingest.jobs(),
            "receiving": self._receiving(),
        }

    def _bundle_hint(self, items: list[converter.Item]) -> dict[str, Any]:
        """要不要預先選「整包一起看」。只有一份文件時沒有這個選項。"""
        names = [item.rel or item.source.name for item in items if item.kind in ("text", "convert")]
        suggested, reason = packmap.suggest_bundle(names)
        return {"available": len(names) >= 2, "suggested": suggested, "reason": reason}

    def add_pick(self, folder: bool) -> dict[str, Any]:
        picked = [self.ui.pick_folder()] if folder else self.ui.pick_files()
        for path in picked:
            if path and path not in self._add_paths:
                self._add_paths.append(path)
        return self.add_state()

    def add_remove_path(self, path: str) -> dict[str, Any]:
        """從清單拿掉一個項目。path 可以是使用者選的檔案或資料夾，也可以是資料夾展開後的某個檔案所屬的那一筆。"""
        self._add_paths = [item for item in self._add_paths if item != path]
        return self.add_state()

    def add_clear(self) -> dict[str, Any]:
        self._add_paths = []
        return self.add_state()

    def add_versions(self, target: str) -> dict[str, Any]:
        """清單裡哪些檔案看起來是這個知識庫現有來源的新版：檔名拿掉版本與日期後一樣，或查重發現內容大部分相同但檔名不同。
        讀不到來源紀錄就當作沒有。"""
        described = sourcelist.of_target(str(target)) if target else {"ok": False}
        if not described.get("ok"):
            return {"ok": True, "versions": []}
        known = [source["path"] for source in described["sources"]]
        items = converter.scan(self._add_paths)
        found = versions.newer_versions(items, known)
        # 查重（見 add_duplicates）已經有結果時，內容對得上、檔名不同的也算：只配還沒被配走的舊來源，一份舊來源只配一個新檔。
        taken = {item["old"] for item in found}
        listed = {item["path"] for item in found}
        incoming = {versions.raw_name(item) for item in items}
        with self._dup_lock:
            duplicates = list((self._dup_result or {}).get("items", [])) if self._dup_key == self._dup_signature(items) else []
        for entry in duplicates:
            best = next((match for match in entry["matches"] if match["level"] != teamdir.LEVEL_NAME and teamdir.same_place(match.get("target", ""), str(target))), None)
            if not best or entry["path"] in listed or best["source"] in taken or best["source"] in incoming or best["source"] not in known:
                continue
            taken.add(best["source"])
            found.append({"path": entry["path"], "name": entry["name"], "old": best["source"], "ratio": best["ratio"]})
        return {"ok": True, "versions": found}

    # ---- 查重：這些檔案是不是已經在某個知識庫裡 ----

    @staticmethod
    def _dup_signature(items: list[converter.Item]) -> tuple:
        found = []
        for item in items:
            if item.kind not in ("text", "convert"):
                continue
            try:
                stat = item.source.stat()
            except OSError:
                continue
            found.append((str(item.source), stat.st_size, int(stat.st_mtime)))
        return tuple(found)

    def add_duplicates(self) -> dict[str, Any]:
        """清單裡的檔案有沒有已經在知識庫裡的（自己掛載的，加上團隊共享位置上還沒掛載的）。
        要先把檔案很快地轉成文字再比，放在背景做：還沒好時回傳 checking，好了會通知加入視窗。"""
        items = converter.scan(self._add_paths)
        key = self._dup_signature(items)
        with self._dup_lock:
            if self._dup_key == key and self._dup_result is not None:
                return {"ok": True, "checking": False, **self._dup_result}
            if not key:
                self._dup_key, self._dup_result = key, {"items": [], "note": ""}
                return {"ok": True, "checking": False, **self._dup_result}
            if self._dup_running != key:
                self._dup_running = key
                threading.Thread(target=self._find_duplicates, args=(key, items), name="deska-duplicates", daemon=True).start()
        return {"ok": True, "checking": True, "items": [], "note": ""}

    def _known_repos(self) -> list[dict[str, Any]]:
        """查重要比的知識庫：團隊共享位置上的，加上自己掛載的。每一筆的 target 是它在這台電腦掛載的位置（沒掛載是空字串）。"""
        if self.settings.team_roots and not self.team.state()["scannedAt"]:
            self.team.refresh(self.settings.team_roots, wait=True)
        entries = [dict(entry) for entry in self.team.entries()]
        mounted, _ = kbmanager.list_knowledge_bases()
        extra: dict[str, str] = {}
        for kb in mounted:
            if kb.problem:
                continue
            origin = ((kbmanager.link_state(kb.target) or {}).get("origin", "") if kb.kind == "local" else kb.target)
            entry = next((item for item in entries if teamdir.same_place(item["path"], origin)), None)
            if entry is not None and kb.kind == "shared":
                entry["target"] = kb.target
            else:
                # 本機的複本可能有還沒推送的來源，所以連著共享位置的也讀本機這一份；共享位置那一份就不重複比。
                if entry is not None:
                    entries.remove(entry)
                extra[str(Path(kb.target) / ".git") if kb.kind == "local" else kb.target] = kb.target
        for entry in self.team.read_extra(list(extra)):
            entries.append({**entry, "target": extra[entry["path"]]})
        return entries

    def _find_duplicates(self, key: tuple, items: list[converter.Item]) -> None:
        note = ""
        try:
            wanted = [item for item in items if item.kind in ("text", "convert")]
            if len(wanted) > DUPLICATE_CHECK_MAX_FILES:
                note = f"檔案很多，只比對了前 {DUPLICATE_CHECK_MAX_FILES} 份。"
                wanted = wanted[:DUPLICATE_CHECK_MAX_FILES]
            work = paths.data_dir() / "duplicate-check"
            candidates = []
            for index, item in enumerate(wanted):
                try:
                    stat = item.source.stat()
                    text_key = (str(item.source), stat.st_size, int(stat.st_mtime))
                    if text_key not in self._dup_texts:
                        text = converter.quick_text(item, work / str(index))
                        self._dup_texts[text_key] = {"origin": teamdir.fingerprint(item.source), "units": teamdir.units(text)}
                except OSError:
                    continue
                candidates.append({"path": str(item.source), "name": versions.raw_name(item), **self._dup_texts[text_key]})
            repos = self._known_repos()
            found = teamdir.compare(candidates, repos, self.team.sketch)
            targets = {repo["path"]: repo.get("target", "") for repo in repos}
            for entry in found:
                for match in entry["matches"]:
                    match["target"] = targets.get(match["repo"], "")
                    match["sameName"] = match["source"] == entry["name"]
            result = {"items": found, "note": note}
        except Exception:  # noqa: BLE001 - 背景工作：照實告訴畫面沒比成，不能讓它一直顯示「比對中」
            log.exception("比對知識庫裡有沒有相同的文件時發生錯誤")
            result = {"items": [], "note": "沒辦法比對知識庫裡有沒有相同的文件，詳細內容在記錄檔。"}
        with self._dup_lock:
            self._dup_key, self._dup_result = key, result
            if self._dup_running == key:
                self._dup_running = None
        self.ui.emit(WINDOW_ADD, "add-duplicates", {"ok": True, "checking": False, **result})

    def add_submit(self, target: str, mode: str, bundle: bool = False, redo: bool = False, parallel: int | None = None,
                   replaces: dict[str, str] | None = None) -> dict[str, Any]:
        if not self._add_paths:
            return {"ok": False, "error": "還沒有選擇要加入的檔案或資料夾"}
        if mode not in (converter.MODE_FAST, converter.MODE_PRECISE):
            return {"ok": False, "error": "請選擇轉檔方式：快速或精準"}
        if self._receiving()["waitMs"] > 0:
            return {"ok": False, "error": "檔案還在陸續進來，請等清單不再增加後再按一次。"}
        try:
            if mode == converter.MODE_PRECISE and parallel is not None:
                # 同時看幾張圖：記住這次選的，下次預設就是它。
                wanted = converter.clamp_parallel(parallel)
                if wanted != self.settings.model.vision_parallel:
                    self.settings.model.vision_parallel = wanted
                    settings_module.save(paths.settings_file(), self.settings)
            # replaces：使用者同意取代舊版的檔案（完整路徑 → 舊來源的名稱）。只收這次偵測得到的，免得畫面送來別的東西。
            offered = {item["path"]: item["old"] for item in self.add_versions(target)["versions"]}  # 內容相同、檔名不同的也在裡面
            chosen = {path: old for path, old in (replaces or {}).items() if offered.get(path) == old}
            self.ingest.submit(self._add_paths, str(target), mode, bundle, redo, replaces=chosen)
        except ingest.IngestError as err:
            return {"ok": False, "error": str(err)}
        self._add_paths = []
        return {"ok": True, "state": self.add_state()}

    def preview_job_page(self, job_id: str, page: str) -> dict[str, Any]:
        """入庫結果裡的頁面：在檢視視窗打開整理好的內容，使用者看過再決定要不要合併。"""
        found = self.ingest.page_preview(job_id, page)
        if found is None:
            return {"ok": False, "message": f"現在看不到「{page}」：這一頁還沒整理好，或這筆工作已經放棄。"}
        file: Path = found["file"]
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            return {"ok": False, "message": f"讀不到這一頁：{err}"}
        title = f"{found['title']}／{page}" + ("" if found["merged"] else "（還沒合併）")
        self.open_viewer({"kind": "page", "title": title, "content": text, "kb": found["kb"], "path": f"wiki/{page}.md", "canReveal": True})
        self._view_file = file
        return {"ok": True, "message": ""}

    def ingest_action(self, action: str, job_id: str, name: str = "") -> dict[str, Any]:
        if action == "retry_source":
            ok, message = self.ingest.retry_source(job_id, name)
        elif action in ("rescue_start", "rescue_open"):
            ok, message = self.ingest.rescue_start(job_id, name) if action == "rescue_start" else (True, "")
            folder = next((job["rescue"].get("folder", "") for job in self.ingest.jobs() if job["id"] == job_id), "")
            if ok and folder and os.path.isdir(folder):
                if hasattr(os, "startfile"):
                    os.startfile(folder)  # noqa: S606 - 這筆入庫工作自己的工作區
                else:
                    message = (message + "\n" if message else "") + f"這台電腦沒辦法直接開啟資料夾，請自己開啟：{folder}"
        elif action == "rescue_commit":
            ok, message = self.ingest.rescue_commit(job_id)
        elif action == "rescue_cancel":
            ok, message = self.ingest.rescue_cancel(job_id)
        elif action == "stop":
            ok, message = self.ingest.stop(job_id)
        elif action in ("resume", "retry"):
            ok, message = self.ingest.resume(job_id)
        elif action == "merge":
            root = next((job["kb_root"] for job in self.ingest.jobs() if job["id"] == job_id), "")
            ok, message = self.ingest.merge(job_id)
            pending = kbmanager.unpushed(root) if ok and root else None
            if pending:
                message += f"\n這個知識庫有 {pending['count']} 筆變更尚未推送到共享位置。要讓其他人看到，請到設定頁的「知識庫」按「推送變更」。"
        elif action == "discard":
            ok, message = self.ingest.discard(job_id)
        else:
            self.ingest.dismiss(job_id)
            ok, message = True, ""
        self._publish_activity()
        if action == "merge" and ok:
            # 知識庫多了頁面：重啟問答服務，讓系統提示裡的目錄跟著更新。進行中的回答會接續。
            threading.Thread(target=self._restart_service, name="deska-service-restart", daemon=True).start()
        self.ui.emit(WINDOW_SETTINGS, "ingest-summary", self.ingest_summary())
        return {"ok": ok, "message": message, "state": self.add_state()}

    def _on_ingest_change(self, job: ingest.Job) -> None:
        previous = self._ingest_states.get(job.id)
        self._ingest_states[job.id] = job.state
        if job.state == previous:
            # 進行中的進度更新，一份文件會來幾百次：只送工作清單。完整的畫面狀態要重新掃描檔案、
            # 執行 kb 與 git 檢查每個知識庫，一次要好幾秒，只有狀態真的變了才需要。
            # 只送有變動的那一筆，而且不等畫面：來不及送的會被較新的取代。
            self.outbox.post(WINDOW_ADD, "add-job", job.as_dict(), replace=job.id)
            step = (job.id, job.step)
            if step != self._ingest_step:
                self._ingest_step = step
                self.ui.emit(WINDOW_SETTINGS, "ingest-summary", self.ingest_summary())
            return
        self.ui.emit(WINDOW_ADD, "add-state", self.add_state())
        self.ui.emit(WINDOW_SETTINGS, "ingest-summary", self.ingest_summary())
        self._publish_activity()
        if job.state in ingest.FINAL_STATES:
            self.notes.kb_job_changed()  # 從筆記本加入的：筆記上的狀態跟著更新
        # 入庫完成或失敗時把視窗叫出來：完成要問使用者要不要合併，失敗要讓使用者知道原因。
        # 這是程式自己跳出來的，不是使用者叫出來的，所以不取得鍵盤焦點：使用者可能正在別的視窗打字。
        if job.state == ingest.STATE_READY and job.auto_merge and previous is not None:
            threading.Thread(target=self._auto_merge, args=(job.id,), name="deska-auto-merge", daemon=True).start()
        elif job.state != previous and job.state in (ingest.STATE_READY, ingest.STATE_FAILED) and previous is not None:
            self.ui.show(WINDOW_ADD, focus=False)

    def ingest_summary(self) -> dict[str, Any]:
        """設定頁顯示的入庫概況：有幾個在整理、幾個等確認、幾個沒完成，以及目前在做什麼。"""
        jobs = self.ingest.jobs()
        working = [job for job in jobs if job["state"] in (ingest.STATE_CONVERTING, ingest.STATE_WORKING)]
        return {
            "working": len(working),
            "ready": sum(1 for job in jobs if job["state"] == ingest.STATE_READY),
            "failed": sum(1 for job in jobs if job["state"] == ingest.STATE_FAILED),
            "queued": sum(1 for job in jobs if job["state"] == ingest.STATE_QUEUED),
            "stopped": sum(1 for job in jobs if job["state"] == ingest.STATE_STOPPED),
            "step": f"「{working[0]['kb_title']}」：{working[0]['step']}" if working else "",
        }

    def context_menu(self, enable: bool | None = None) -> dict[str, Any]:
        """查詢或切換檔案總管的右鍵選單。"""
        problem = ""
        if enable is True:
            problem = contextmenu.install()
        elif enable is False:
            problem = contextmenu.uninstall()
        return {"supported": contextmenu.is_supported(), "installed": contextmenu.is_installed(), "error": problem}

    # ---- 設定 ----

    def state(self) -> dict[str, Any]:
        tab, self._initial_tab = self._initial_tab, None
        return {
            "version": buildinfo.label(), "settings": self.settings.public_dict(), "initialTab": tab,
            "defaultHotkey": settings_module.DEFAULT_HOTKEY, "defaultNoteHotkey": settings_module.DEFAULT_NOTE_HOTKEY,
            "serviceError": self._service_error, "warnings": list(self.service.warnings), "hotkeyError": self._hotkey_error,
            "noteHotkeyError": self.notes.hotkey_error,
        }

    def _publish_state(self) -> None:
        self.ui.emit(WINDOW_SETTINGS, "state", {
            "serviceError": self._service_error, "warnings": list(self.service.warnings), "hotkeyError": self._hotkey_error,
            "noteHotkeyError": self.notes.hotkey_error,
        })

    def save_settings(self, update: dict[str, Any]) -> dict[str, Any]:
        merged = settings_module.apply_update(self.settings, update if isinstance(update, dict) else {})
        problems = settings_module.validate(merged)
        if problems:
            return {"ok": False, "problems": problems}
        if merged.notes.notes_path() != self.settings.notes.notes_path():
            try:
                merged.notes.notes_path().mkdir(parents=True, exist_ok=True)
            except OSError as err:
                return {"ok": False, "problems": [f"筆記資料夾無法使用：{err}。請換一個位置"]}
        before = self.settings
        model_changed = merged.model != before.model
        hotkey_changed = merged.window.hotkey != before.window.hotkey
        self.settings = merged
        settings_module.save(paths.settings_file(), merged)
        if hotkey_changed:
            self._hotkey_error = self.ui.set_hotkey(merged.window.hotkey)
        self.notes.settings_changed(before.notes)
        warning = autostart.apply(merged.window.auto_launch) if merged.window.auto_launch != before.window.auto_launch else None
        if model_changed:
            self._restart_service()
            self.notes.model_changed()
        self._refresh_orb()
        return {"ok": True, "state": self.state(), "warning": warning or ""}

    def test_model(self, update: dict[str, Any]) -> dict[str, Any]:
        candidate = settings_module.apply_update(self.settings, update if isinstance(update, dict) else {})
        # which 是 "organize" 時測整理用的模型（設定頁打開「整理用另一個模型」時那一份）。
        organize = isinstance(update, dict) and update.get("which") == "organize"
        target = candidate.organize_model() if organize else candidate.model
        ok, message = test_model(target)
        if ok and target == candidate.organize_model():
            # 順便試出這個端點怎麼關掉思考（精準轉檔看圖時用），之後轉檔就不用再試。
            try:
                message += nothink.describe(nothink.detect(target))
            except ModelError as err:
                message += f"（還沒辦法確認怎麼關掉模型的思考：{err}）"
        return {"ok": ok, "message": message}

    # ---- 使用者加入的 MCP 伺服器----

    def ext_list(self) -> dict[str, Any]:
        return {"ok": True, "tools": [tool.public() for tool in exttools.load()]}

    def ext_parse(self, text: str) -> dict[str, Any]:
        """把貼上的設定認出來，轉成可以帶進表格的草稿。不儲存。"""
        try:
            return {"ok": True, "drafts": exttools.parse_pasted(str(text or ""))}
        except exttools.ExternalToolError as err:
            return {"ok": False, "message": str(err)}

    def _ext_changed(self, tools: list[exttools.ExternalTool]) -> None:
        exttools.save(tools)
        # 要重啟問答服務才會掛上。放到背景做，設定頁不用等；進行中的回答會接續。
        threading.Thread(target=self._restart_service, name="deska-service-restart", daemon=True).start()

    def ext_save(self, entry: dict[str, Any]) -> dict[str, Any]:
        try:
            tools, saved = exttools.apply(exttools.load(), entry if isinstance(entry, dict) else {})
        except exttools.ExternalToolError as err:
            return {"ok": False, "message": str(err)}
        self._ext_changed(tools)
        return {"ok": True, "tool": saved.public(), "tools": [tool.public() for tool in tools]}

    def ext_test(self, entry: dict[str, Any]) -> dict[str, Any]:
        """實際連一次，列出這個伺服器提供的工具。用表格目前填的值測，不儲存；金鑰留空就用已經存的那一把。"""
        try:
            _, candidate = exttools.apply(exttools.load(), entry if isinstance(entry, dict) else {})
        except exttools.ExternalToolError as err:
            return {"ok": False, "message": str(err), "tools": []}
        return exttools.probe(candidate)

    def ext_toggle(self, tool_id: str, enabled: bool) -> dict[str, Any]:
        tools = exttools.load()
        target = next((tool for tool in tools if tool.id == tool_id), None)
        if target is None:
            return {"ok": False, "message": "找不到這個 MCP，可能已經被移除"}
        target.enabled = bool(enabled)
        self._ext_changed(tools)
        return {"ok": True, "tools": [tool.public() for tool in tools]}

    def ext_remove(self, tool_id: str) -> dict[str, Any]:
        tools = exttools.load()
        kept = [tool for tool in tools if tool.id != tool_id]
        if len(kept) == len(tools):
            return {"ok": False, "message": "找不到這個 MCP，可能已經被移除"}
        self._ext_changed(kept)
        return {"ok": True, "tools": [tool.public() for tool in kept]}

    def _restart_service(self) -> None:
        """模型設定或知識庫掛載變了就重啟服務。沒設定好模型時只停掉，等使用者補齊。"""
        with self._restart_lock:
            if not self.settings.model.is_configured:
                self.service.stop()
                return
            try:
                self.coordinator.restart_service()
                self._service_error = None
            except ServiceError as err:
                self._service_error = str(err)
        self._publish_state()

    # ---- 知識庫 ----

    def kb_list(self) -> dict[str, Any]:
        found, error = kbmanager.list_knowledge_bases()
        if error:
            return {"ok": False, "error": error}
        listed = []
        for kb in found:
            item = kb.as_dict()
            # 本機知識庫若連著共享位置：有幾筆還沒推送、共享位置有沒有新變更、維護金鑰解鎖了沒。
            item["link"] = self._link(kb.target) if kb.kind == "local" and not kb.problem else None
            # 共享知識庫有沒有設維護金鑰（有的話要輸入金鑰才能取回可編輯的複本）。
            item["keyed"] = kb.kind == "shared" and not kb.problem and (Path(kb.target) / "kb-maintain.json").exists()
            item["cloneFolder"] = kbmanager.default_folder(kb.name) if kb.kind == "shared" else ""
            item["sources"] = None if kb.problem else sourcelist.summary(kb)
            # 用比較新的 Deska 建立的知識庫：這一版讀不了，不會出現在回答裡，其他知識庫不受影響。
            item["needsUpdate"] = kb.needs_update
            listed.append(item)
        return {"ok": True, "knowledgeBases": listed, "version": __version__, "kbFormat": kbmanager.supported_format()}

    def kb_sources(self, target: str) -> dict[str, Any]:
        """這個知識庫裡入庫過哪些來源（已經合併的）。removable 表示可以從這裡移除來源（自己能寫入的本機知識庫）。"""
        info = sourcelist.of_target(str(target))
        if info.get("ok"):
            choice = next((item for item in ingest.targets() if item["target"] == str(target)), None)
            info["removable"] = bool(choice and choice["writable"])
            info["removing"] = [job["remove"] for job in self.ingest.jobs()
                                if job["remove"] and job["kb_root"] == str(target) and job["state"] not in ingest.FINAL_STATES]
        return info

    def source_remove_info(self, target: str, name: str) -> dict[str, Any]:
        """移除一份來源之前給使用者看的影響範圍：會刪除哪些頁面、會修改哪些頁面。confirm 是要使用者輸入的確認文字。"""
        target, name = str(target), str(name).replace("\\", "/").strip()
        choice = next((item for item in ingest.targets() if item["target"] == target), None)
        if choice is None:
            return {"ok": False, "message": "找不到這個知識庫"}
        if not choice["writable"]:
            return {"ok": False, "message": f"不能修改「{choice['title']}」：{choice['reason']}"}
        if not removal.known(target, f"raw/{name}"):
            return {"ok": False, "message": f"知識庫裡沒有這份來源：{name}"}
        sole, shared = removal.citing(target, f"raw/{name}")
        return {"ok": True, "name": name, "confirm": name.rsplit("/", 1)[-1], "title": choice["title"], "sole": sole, "shared": shared}

    def source_remove(self, target: str, name: str, typed: str) -> dict[str, Any]:
        info = self.source_remove_info(target, name)
        if not info.get("ok"):
            return info
        if str(typed).strip() != info["confirm"]:
            return {"ok": False, "message": f"輸入的檔名不對。要移除請輸入：{info['confirm']}"}
        try:
            self.ingest.submit_removal(str(target), info["name"])
        except ingest.IngestError as err:
            return {"ok": False, "message": str(err)}
        self.ui.show(WINDOW_ADD)
        self.ui.emit(WINDOW_ADD, "add-state", self.add_state())
        return {"ok": True, "message": "已開始移除，進度在「整理進度」視窗。"}

    def _auto_merge(self, job_id: str) -> None:
        """移除只動到程式能確定的部分時，完成後直接合併。合併不了就留著等使用者處理，並把原因講出來。"""
        result = self.ingest_action("merge", job_id)
        if not result["ok"]:
            state = self.add_state()
            state["notice"] = result["message"]
            self.ui.emit(WINDOW_ADD, "add-state", state)
            self.ui.show(WINDOW_ADD, focus=False)

    def tray_labels(self) -> dict[str, str]:
        """系統匣選單上會變的文字：熱鍵、整理進度、待整理的隨手記、今天的提醒。"""
        summary = self.ingest_summary()
        if summary["working"] or summary["queued"]:
            progress = f"整理進度（整理中 {summary['working'] + summary['queued']}）"
        elif summary["ready"]:
            progress = f"整理進度（{summary['ready']} 個等你確認）"
        elif summary["failed"] or summary["stopped"]:
            progress = f"整理進度（{summary['failed'] + summary['stopped']} 個沒完成）"
        else:
            progress = "整理進度"
        store = self.notes.store
        waiting = len([page for page in store.list_pages() if str(page.get("md") or "").strip()])
        today = time.strftime("%Y-%m-%d")
        due = len([item for item in store.list_reminders() if not item.get("done") and str(item.get("due", "")).startswith(today)])
        hotkey, note_hotkey = self.settings.window.hotkey, self.settings.notes.hotkey
        return {
            "ask": f"提問　{hotkey}" if hotkey and not self._hotkey_error else "提問",
            "progress": progress,
            "note": f"隨手記　{note_hotkey}" if note_hotkey and not self.notes.hotkey_error else "隨手記",
            "notebook": f"筆記本（{waiting} 頁待整理）" if waiting else "筆記本",
            "reminders": f"提醒（今天 {due} 筆）" if due else "提醒",
        }

    # ---- 關於與支援 ----

    def support_about(self) -> dict[str, Any]:
        info = support.about(self)
        return {"ok": True, **info, "versionText": support.version_text(info)}

    def support_status(self) -> dict[str, Any]:
        """這台電腦的狀態表。會實際連一次模型，要幾秒；畫面在等的時候顯示「檢查中」。"""
        return {"ok": True, "rows": support.status_rows(self)}

    def support_export(self) -> dict[str, Any]:
        try:
            target = support.export(self)
        except OSError as err:
            return {"ok": False, "message": f"診斷資料存不進去：{err}"}
        support.reveal(target)
        return {"ok": True, "path": str(target), "message": f"已存到 {target}"}

    # ---- 初次導覽 ----

    def open_tour(self) -> None:
        self.ui.show(WINDOW_TOUR)
        self.ui.emit(WINDOW_TOUR, "restart", {})

    def tour_state(self) -> dict[str, Any]:
        model = self.settings.model
        return {
            "ok": True, "version": buildinfo.label(), "seen": self.settings.window.tour_seen,
            "model": {"baseUrl": model.base_url, "model": model.model, "hasKey": bool(model.api_key), "apiFormat": model.api_format,
                      "apiKeyHeader": model.api_key_header},
            "hotkey": self.settings.window.hotkey, "noteHotkey": self.settings.notes.hotkey,
            "defaultHotkey": settings_module.DEFAULT_HOTKEY, "defaultNoteHotkey": settings_module.DEFAULT_NOTE_HOTKEY,
        }

    def git_state(self) -> dict[str, Any]:
        """導覽第一步之前的檢查：git 裝了沒、名字與 Email 設了沒。"""
        return gitsetup.state()

    def git_set_identity(self, name: str, email: str) -> dict[str, Any]:
        return gitsetup.set_identity(name, email)

    def git_open_installer(self) -> dict[str, Any]:
        return gitsetup.open_installer_dir()

    def tour_finish(self, action: str = "") -> dict[str, Any]:
        """導覽結束（走完或略過）：記下看過了，之後不再自動出現。action 是結束後要順便開的東西。"""
        first_time = not self.settings.window.tour_seen
        if first_time:
            self.settings = settings_module.apply_update(self.settings, {"window": {"tour_seen": True}})
            settings_module.save(paths.settings_file(), self.settings)
        self.ui.hide(WINDOW_TOUR)
        if first_time and not action:
            # 第一次的導覽結束（走完或略過）時沒有選接下來要做什麼：留在設定頁，不要所有視窗都消失只剩系統匣。
            action = "settings"
        if action == "ask":
            self.show_input()
        elif action == "note":
            self.notes.show_sticky()
        elif action == "notebook":
            self.notes.open_notebook()
        elif action == "add":
            self.open_add([])
        elif action == "settings":
            self.open_settings(None)
        elif action == "support":
            self.open_settings("about")
        return {"ok": True}

    def tour_try_note(self) -> dict[str, Any]:
        """導覽第 4 步的「現在試寫一則隨手記」：叫出隨手記，導覽視窗留著。"""
        self.notes.show_sticky()
        return {"ok": True}

    # ---- 團隊知識庫目錄 ----

    def team_state(self) -> dict[str, Any]:
        """共享位置上有哪些知識庫。mounted 是這台電腦已經加入的（直接掛載，或取回了可編輯的複本）。"""
        state = self.team.state()
        state["roots"] = list(self.settings.team_roots)
        mounted, _ = kbmanager.list_knowledge_bases()
        places = []
        for kb in mounted:
            places.append(kb.target)
            if kb.kind == "local" and not kb.problem:
                places.append((kbmanager.link_state(kb.target) or {}).get("origin", ""))
        for entry in state["entries"]:
            entry["mounted"] = any(teamdir.same_place(entry["path"], place) for place in places)
            # 檔名交給畫面，搜尋「哪個知識庫收過某份文件」時不用再回來問。
            entry["files"] = [source["path"] for source in entry.pop("sources", [])]
            entry["count"] = len(entry["files"])
            topics = entry.pop("topics", [])
            covers: dict[str, int] = {}
            for topic in topics:
                covers[topic["id"].split("/")[0]] = covers.get(topic["id"].split("/")[0], 0) + 1
            entry["covers"] = sorted(covers.items(), key=lambda item: -item[1])
            entry["topics"] = [{"id": topic["id"], "title": topic["title"], "words": topic["words"]} for topic in topics]
        return state

    def team_set_roots(self, roots: list[str]) -> dict[str, Any]:
        """改共享位置的清單並重新掃描。和知識庫的其他變更一樣立即生效，不用按儲存。"""
        self.settings = settings_module.apply_update(self.settings, {"team_roots": roots if isinstance(roots, list) else []})
        settings_module.save(paths.settings_file(), self.settings)
        self.team.refresh(self.settings.team_roots)
        self._forget_duplicates()
        return self.team_state()

    def team_refresh(self) -> dict[str, Any]:
        self.team.refresh(self.settings.team_roots)
        self._forget_duplicates()
        return self.team_state()

    def team_trust(self, root: str) -> dict[str, Any]:
        """git 以無法確認擁有者為由拒絕讀取（常見於網路磁碟機）時，把這個位置加進信任清單再掃一次。"""
        result = kbmanager.trust(str(root))
        if result.ok:
            self.team.refresh(self.settings.team_roots)
        return {"ok": result.ok, "message": result.message, "state": self.team_state()}

    def team_sources(self, path: str) -> dict[str, Any]:
        """目錄裡某個知識庫入庫過哪些來源。不用掛載。"""
        entry = next((item for item in self.team.entries() if item["path"] == str(path)), None)
        if entry is None:
            return {"ok": False, "error": "目錄裡沒有這個知識庫，請重新整理"}
        kb = kbmanager.KnowledgeBase(name=entry["name"], kind="shared", target=entry["path"], title=entry["title"],
                                     confidentiality=entry["confidentiality"], enabled=False, problem="", note="")
        return sourcelist.describe(kb)

    def kb_similar(self, form: dict[str, Any]) -> dict[str, Any]:
        """要建立的知識庫和團隊目錄裡哪些看起來是同一類。只比字，立刻回來。"""
        text = lambda key: str((form or {}).get(key) or "")  # noqa: E731
        found = teamdir.similar(self.team.entries(), text("name"), text("title"), text("description"))
        return {"ok": True, "similar": [{**{key: item["entry"][key] for key in ("path", "name", "title", "description", "owner", "category")},
                                         "pages": item["pages"], "files": item["files"]} for item in found]}

    def team_hints(self, question: str) -> dict[str, Any]:
        """這個問題的答案可能在哪些「還沒加入」的團隊知識庫裡。只比字，立刻回來；沒有設定共享位置就沒有結果。"""
        mounted = {entry["path"] for entry in self.team_state()["entries"] if entry.get("mounted")}
        entries = [entry for entry in self.team.entries() if entry.get("ok") and entry["path"] not in mounted]
        hints = teamdir.suggest(entries, str(question or ""))
        return {"ok": True, "hints": [{"path": hint["entry"]["path"], "name": hint["entry"]["name"], "title": hint["entry"]["title"],
                                       "owner": hint["entry"]["owner"], "pages": hint["pages"], "files": hint["files"]} for hint in hints]}

    def _forget_duplicates(self) -> None:
        with self._dup_lock:
            self._dup_key, self._dup_result = (), None

    def kb_create_defaults(self) -> dict[str, Any]:
        import getpass

        try:
            owner = getpass.getuser()
        except (OSError, KeyError):
            owner = ""
        return {"home": kbmanager.default_folder(""), "owner": owner, "identity": kbmanager.git_identity(),
                "levels": list(kbmanager.CONFIDENTIALITY_LEVELS)}

    def kb_create(self, form: dict[str, Any]) -> dict[str, Any]:
        text = lambda key: str(form.get(key) or "")  # noqa: E731
        if text("gitName") or text("gitEmail"):
            problem = kbmanager.set_git_identity(text("gitName"), text("gitEmail"))
            if problem:
                return {"ok": False, "message": problem}
        result = kbmanager.create(text("folder"), text("name"), text("title"), text("description"), text("owner"),
                                  text("category"), text("confidentiality"))
        outcome = self._kb_change(result)
        if result.ok:
            outcome["path"] = result.message
            outcome["message"] = f"已建立知識庫：{result.message}"
        return outcome

    # ---- 共享：分享、更新、推送、維護金鑰 ----

    def _link(self, root: str) -> dict[str, Any] | None:
        """本機知識庫和共享位置的關係。先給本機已知的狀態，同時在背景連共享位置查最新的，查到再通知設定頁。"""
        state = kbmanager.link_state(root)
        if state is None:
            return None
        with self._remote_lock:
            seen = self._remote_seen.get(root)
            stale = time.time() - self._remote_checked.get(root, 0.0) > REMOTE_CHECK_SECONDS
            if stale:
                self._remote_checked[root] = time.time()
        if seen and seen["origin"] == state["origin"]:
            state["reachable"], state["error"] = seen["reachable"], seen["error"]
        if stale:
            threading.Thread(target=self._check_remote, args=(root,), name="deska-remote-check", daemon=True).start()
        state["busy"] = self._kb_busy(root)
        return state

    def _check_remote(self, root: str) -> None:
        seen = kbmanager.check_remote(root)
        with self._remote_lock:
            before = self._remote_seen.get(root)
            if seen is None:
                self._remote_seen.pop(root, None)
            else:
                self._remote_seen[root] = seen
        if seen != before:
            self.ui.emit(WINDOW_SETTINGS, "kb-changed", {})

    def _forget_remote(self, root: str) -> None:
        with self._remote_lock:
            self._remote_checked.pop(root, None)

    def _kb_busy(self, root: str) -> str:
        """有整理中或等確認的工作時，先不讓更新：那些工作是從目前的版本開始做的，更新後就合併不進去。"""
        busy = any(job["kb_root"] == root and job["state"] not in ingest.FINAL_STATES for job in self.ingest.jobs())
        return "這個知識庫有整理中或等待確認的工作。請先到「查看整理進度」完成合併或放棄，再回來更新" if busy else ""

    def kb_share(self, target: str, folder: str, trust: bool) -> dict[str, Any]:
        result, key = kbmanager.share(str(target), str(folder or ""), bool(trust))
        self._forget_remote(str(target))
        if not result.ok:
            return {"ok": False, "message": result.message}
        return {"ok": True, "message": f"已分享到：{result.message}", "path": result.message, "key": key}

    def kb_push(self, target: str) -> dict[str, Any]:
        result = kbmanager.push(str(target))
        self._forget_remote(str(target))
        return {"ok": result.ok, "message": result.message}

    def kb_pull(self, target: str) -> dict[str, Any]:
        blocked = self._kb_busy(str(target))
        if blocked:
            return {"ok": False, "message": blocked}
        seen = kbmanager.check_remote(str(target))
        if seen and seen["reachable"] and seen["ahead"] > 0 and seen["behind"] > 0:
            # 兩邊各自有新的變更：不能只用取得的方式接上，開一筆合併的工作，在整理進度裡進行，完成後等使用者確認。
            try:
                self.ingest.submit_merge(str(target))
            except ingest.IngestError as err:
                return {"ok": False, "message": str(err)}
            self.ui.show(WINDOW_ADD)
            self.ui.emit(WINDOW_ADD, "add-state", self.add_state())
            return {"ok": True, "merging": True,
                    "message": f"本機與共享位置各自有新的變更（本機 {seen['ahead']} 筆、共享位置 {seen['behind']} 筆），已開始合併。進度在「整理進度」視窗，完成後等你確認。"}
        result = kbmanager.pull(str(target))
        self._forget_remote(str(target))
        # 內容換了：重啟知識庫服務，問答才讀得到新的頁面。
        return self._kb_change(result)

    def merge_versions(self, job_id: str, name: str) -> dict[str, Any]:
        """合併確認畫面展開一個項目：合併後的、本機的、共享位置的三份內容。"""
        try:
            return {"ok": True, **self.ingest.merge_versions(str(job_id), str(name))}
        except ingest.IngestError as err:
            return {"ok": False, "message": str(err)}

    def merge_adjust(self, job_id: str, name: str, action: str, text: str = "") -> dict[str, Any]:
        """確認合併之前調整其中一個項目：again 請模型照指示重新合併、mine 或 theirs 整個改用一邊、recheck 手動改完後檢查、open 開啟檔案。"""
        job_id, name = str(job_id), str(name)
        try:
            if action == "again":
                self.ingest.merge_again(job_id, name, str(text or ""))
                message = "已開始重新合併這一頁。"
            elif action in ("mine", "theirs"):
                self.ingest.merge_pick(job_id, name, action)
                message = f"已改用{'本機' if action == 'mine' else '共享位置'}的版本。"
            elif action == "recheck":
                self.ingest.merge_recheck(job_id, name)
                message = "檢查通過，已記下你的修改。"
            elif action == "open":
                file = self.ingest.merge_versions(job_id, name)["file"]
                if not os.path.exists(file):
                    return {"ok": False, "message": "合併後沒有這個檔案（其中一邊把它刪掉了）", "state": self.add_state()}
                if not hasattr(os, "startfile"):
                    return {"ok": False, "message": f"這台電腦沒辦法直接開啟檔案，請自己開啟：{file}", "state": self.add_state()}
                os.startfile(file)  # noqa: S606 - 路徑是這筆合併工作的工作區裡、清單上的項目
                message = "已開啟檔案。改完存檔後，按「重新檢查」。"
            else:
                return {"ok": False, "message": f"不認得的動作：{action}", "state": self.add_state()}
        except ingest.IngestError as err:
            return {"ok": False, "message": str(err), "state": self.add_state()}
        return {"ok": True, "message": message, "state": self.add_state()}

    def kb_unlock(self, target: str, key: str, folder: str = "", trust: bool = False) -> dict[str, Any]:
        """輸入維護金鑰。本機複本：解鎖。共享知識庫：金鑰對了就取回可編輯的複本並解鎖。"""
        target, key = str(target), str(key or "")
        found, error = kbmanager.list_knowledge_bases()
        kb = next((item for item in found if item.target == target), None)
        if kb is None:
            return {"ok": False, "message": error or "找不到這個知識庫"}
        if kb.kind == "local":
            result = kbmanager.unlock(target, key)
            self._forget_remote(target)
            return {"ok": result.ok, "message": result.message}
        keyed = (Path(target) / "kb-maintain.json").exists()
        if keyed:
            checked = kbmanager.key_check(target, key)
            if not checked.ok:
                return {"ok": False, "message": checked.message}
        cloned = kbmanager.clone_shared(target, str(folder or ""), bool(trust))
        outcome = self._kb_change(cloned)
        if not cloned.ok:
            return outcome
        outcome["message"] = f"已取回可編輯的複本：{cloned.message}"
        if keyed:
            unlocked = kbmanager.unlock(cloned.message, key)
            if not unlocked.ok:
                outcome["message"] += f"\n但解鎖沒有成功，請在這個知識庫再輸入一次金鑰：{unlocked.message}"
        return outcome

    def kb_key_new(self, target: str) -> dict[str, Any]:
        result, key = kbmanager.renew_key(str(target))
        self._forget_remote(str(target))
        return {"ok": result.ok, "message": "" if result.ok else result.message, "key": key}

    def kb_delete_info(self, target: str) -> dict[str, Any]:
        info = kbmanager.delete_info(str(target))
        if info.get("ok"):
            busy = [job for job in self.ingest.jobs() if job["kb_root"] == info["path"] and job["state"] not in ingest.FINAL_STATES]
            # 有整理中或等確認的入庫時先不讓刪：那些工作的暫存區掛在這個知識庫底下。
            info["blocked"] = ("這個知識庫有整理中或等待確認的入庫。請先到「查看整理進度」完成合併或捨棄，再回來刪除"
                               if busy else "")
        return info

    def kb_delete(self, target: str, typed_name: str) -> dict[str, Any]:
        info = self.kb_delete_info(target)
        if not info.get("ok"):
            return {"ok": False, "message": info.get("message", "")}
        if info["blocked"]:
            return {"ok": False, "message": info["blocked"]}
        if typed_name.strip() != info["name"]:
            return {"ok": False, "message": f"輸入的代號不對。要刪除請輸入：{info['name']}"}
        # 先停掉問答服務，釋放它可能開著的檔案，資料夾才搬得走；刪完再照新的清單啟動。
        self.service.stop()
        result = kbmanager.delete(str(target), typed_name)
        self._restart_service()
        return {"ok": result.ok, "message": result.message}

    def open_path(self, path: str) -> bool:
        """用系統預設的程式開啟知識庫裡的檔案或資料夾（例如用記事本開 SCHEMA.md）。只開已掛載知識庫底下的路徑。"""
        found, _ = kbmanager.list_knowledge_bases()
        target = os.path.abspath(str(path))
        allowed = any(kb.kind == "local" and (target == os.path.abspath(kb.target) or target.startswith(os.path.abspath(kb.target) + os.sep)) for kb in found)
        if not allowed or not os.path.exists(target) or not hasattr(os, "startfile"):
            return False
        os.startfile(target)  # noqa: S606 - 路徑已確認在使用者自己掛載的知識庫底下
        return True

    def _kb_change(self, result: kbmanager.KbResult) -> dict[str, Any]:
        if result.ok:
            # 掛載設定要重啟知識庫服務才生效。放到背景做，設定頁不用等；進行中的回答會接續。
            threading.Thread(target=self._restart_service, name="deska-service-restart", daemon=True).start()
        return {"ok": result.ok, "message": result.message}

    def kb_add(self, path: str, trust: bool) -> dict[str, Any]:
        return self._kb_change(kbmanager.add(str(path or ""), bool(trust)))

    def kb_set_enabled(self, target: str, enabled: bool) -> dict[str, Any]:
        return self._kb_change(kbmanager.set_enabled(str(target), bool(enabled)))

    def kb_remove(self, target: str) -> dict[str, Any]:
        return self._kb_change(kbmanager.remove(str(target)))
