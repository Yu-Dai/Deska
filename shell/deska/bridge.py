"""介面頁面可以呼叫的方法（pywebview 的 js_api）。

每個公開方法都對應 ui/js 裡的一個 Deska.call('名稱', …)。這一層只做轉接與防呆：
任何例外都要變成介面看得懂的回傳值，不能讓頁面的 Promise 無聲無息地失敗。
"""
from __future__ import annotations

import logging
from typing import Any

from .shellcore import ShellCore

log = logging.getLogger("deska")


class Api:
    def __init__(self, core: ShellCore) -> None:
        # 底線開頭：pywebview 只會把不是底線開頭的成員暴露給頁面。
        self._core = core

    # 提問與對話
    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._core.submit(payload if isinstance(payload, dict) else {})
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("submit 失敗")
            return {"ok": False, "error": f"送出時發生未預期的錯誤：{err}"}

    def load_session(self, session_id: str) -> dict[str, Any]:
        return self._core.load_session(str(session_id))

    def list_sessions(self) -> dict[str, Any]:
        return self._core.list_sessions()

    def delete_session(self, session_id: str) -> dict[str, Any]:
        try:
            return self._core.delete_session(str(session_id))
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("delete_session 失敗")
            return {"ok": False, "message": f"刪除時發生未預期的錯誤：{err}"}

    def interrupt(self, session_id: str) -> dict[str, Any]:
        return self._core.interrupt(str(session_id))

    def session_state(self, session_id: str) -> dict[str, Any]:
        return self._core.session_state(str(session_id))

    def chat_ready(self) -> dict[str, Any]:
        return {"sessionId": self._core._chat_session}  # noqa: SLF001 - 同一個套件內的轉接

    # 視窗
    def hide_window(self, name: str) -> None:
        self._core.hide_window(str(name))

    def resize_input(self, height: Any) -> None:
        try:
            self._core.ui.set_input_height(int(height))
        except (TypeError, ValueError):
            pass

    def open_chat(self, session_id: str | None = None) -> None:
        self._core.open_chat(session_id or None)

    def open_settings(self, tab: str | None = None) -> None:
        self._core.open_settings(tab or None)

    def orb_click(self) -> None:
        self._core.orb_click()

    def reset_positions(self) -> dict[str, Any]:
        return self._core.reset_positions()

    def orb_drag(self, dx: Any, dy: Any, done: bool = False) -> None:
        try:
            self._core.orb_drag(int(dx), int(dy), bool(done))
        except (TypeError, ValueError):
            pass

    def get_activity(self) -> dict[str, Any]:
        return self._core.activity()

    def open_viewer(self, payload: dict[str, Any]) -> None:
        if isinstance(payload, dict):
            self._core.open_viewer(payload)

    def known_links(self, hrefs: list[str]) -> list[str]:
        try:
            return self._core.known_links(hrefs if isinstance(hrefs, list) else [])
        except Exception:  # noqa: BLE001 - 見模組說明
            log.exception("known_links 失敗")
            return []

    def reveal_view(self) -> dict[str, Any]:
        try:
            return self._core.reveal_view()
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("reveal_view 失敗")
            return {"ok": False, "message": f"開啟檔案總管時發生未預期的錯誤：{err}"}

    def page_facts(self, reads: list[dict[str, Any]]) -> list[dict[str, Any]] | dict[str, Any]:
        return self._core.page_facts(reads)

    def report_error(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._core.report_error(payload)

    def open_link(self, request: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request, dict):
            return {"ok": False, "message": "連結格式不正確"}
        try:
            return self._core.open_link(request)
        except Exception as err:  # noqa: BLE001 - 開連結失敗要讓使用者看到原因，不能沒有反應
            log.exception("開啟連結失敗")
            return {"ok": False, "message": f"開啟連結時發生錯誤：{err}"}

    def page_images(self, request: dict[str, Any]) -> dict[str, str]:
        return self._core.page_images(request) if isinstance(request, dict) else {}

    def get_view(self) -> dict[str, Any] | None:
        return self._core.current_view()

    # 設定
    def get_state(self) -> dict[str, Any]:
        return self._core.state()

    def save_settings(self, update: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._core.save_settings(update)
        except Exception as err:  # noqa: BLE001
            log.exception("save_settings 失敗")
            return {"ok": False, "problems": [f"儲存時發生未預期的錯誤：{err}"]}

    def test_model(self, update: dict[str, Any]) -> dict[str, Any]:
        return self._core.test_model(update)

    # 知識庫
    def kb_sources(self, target: str) -> dict[str, Any]:
        try:
            return self._core.kb_sources(str(target))
        except Exception as err:  # noqa: BLE001
            log.exception("kb_sources 失敗")
            return {"ok": False, "error": f"讀取來源清單失敗：{err}"}

    def source_remove_info(self, target: str, name: str) -> dict[str, Any]:
        try:
            return self._core.source_remove_info(str(target), str(name))
        except Exception as err:  # noqa: BLE001
            log.exception("source_remove_info 失敗")
            return {"ok": False, "message": f"讀取這份來源的資料失敗：{err}"}

    def source_remove(self, target: str, name: str, typed: str) -> dict[str, Any]:
        try:
            return self._core.source_remove(str(target), str(name), str(typed))
        except Exception as err:  # noqa: BLE001
            log.exception("source_remove 失敗")
            return {"ok": False, "message": f"移除時發生未預期的錯誤：{err}"}

    def kb_list(self) -> dict[str, Any]:
        return self._core.kb_list()

    # 使用者加入的 MCP 伺服器
    def ext_list(self) -> dict[str, Any]:
        return self._safe("ext_list", lambda: self._core.ext_list(), {"ok": False, "message": "讀取 MCP 清單時發生錯誤", "tools": []})

    def ext_parse(self, text: str) -> dict[str, Any]:
        return self._safe("ext_parse", lambda: self._core.ext_parse(text), {"ok": False, "message": "讀取這段設定時發生錯誤"})

    def ext_save(self, entry: dict[str, Any]) -> dict[str, Any]:
        return self._safe("ext_save", lambda: self._core.ext_save(entry), {"ok": False, "message": "儲存 MCP 時發生錯誤"})

    def ext_test(self, entry: dict[str, Any]) -> dict[str, Any]:
        return self._safe("ext_test", lambda: self._core.ext_test(entry), {"ok": False, "message": "測試連線時發生錯誤", "tools": []})

    def ext_toggle(self, tool_id: str, enabled: bool) -> dict[str, Any]:
        return self._safe("ext_toggle", lambda: self._core.ext_toggle(tool_id, enabled), {"ok": False, "message": "切換 MCP 時發生錯誤"})

    def ext_remove(self, tool_id: str) -> dict[str, Any]:
        return self._safe("ext_remove", lambda: self._core.ext_remove(tool_id), {"ok": False, "message": "移除 MCP 時發生錯誤"})

    # Skill 與成品
    def skill_list(self) -> dict[str, Any]:
        return self._safe("skill_list", lambda: self._core.skill_list(), {"ok": False, "message": "讀取 skill 清單時發生錯誤", "skills": []})

    def skill_toggle(self, name: str, enabled: bool) -> dict[str, Any]:
        return self._safe("skill_toggle", lambda: self._core.skill_toggle(str(name), bool(enabled)), {"ok": False, "message": "切換 skill 時發生錯誤"})

    def skill_refresh(self) -> dict[str, Any]:
        return self._safe("skill_refresh", lambda: self._core.skill_refresh(), {"ok": False, "message": "重新整理 skill 時發生錯誤"})

    def skill_open_folder(self) -> dict[str, Any]:
        return self._safe("skill_open_folder", lambda: self._core.skill_open_folder(), {"ok": False, "message": "打不開 skill 的資料夾"})

    def open_artifact(self, request: dict[str, Any]) -> dict[str, Any]:
        return self._safe("open_artifact", lambda: self._core.open_artifact(request if isinstance(request, dict) else {}), {"ok": False, "message": "打開成品時發生錯誤"})

    def save_artifact(self) -> dict[str, Any]:
        return self._safe("save_artifact", lambda: self._core.save_artifact(), {"ok": False, "message": "另存成品時發生錯誤"})

    def scope_choices(self) -> dict[str, Any]:
        return self._safe("scope_choices", lambda: self._core.scope_choices(), {"ok": False, "error": "讀取知識庫清單時發生錯誤", "choices": [], "last": []})

    # 關於與支援、初次導覽
    def _safe(self, name: str, work: Any, fallback: dict[str, Any]) -> dict[str, Any]:
        """出錯時回傳 fallback 加上訊息，不讓例外傳到畫面。"""
        try:
            return work()
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("%s 失敗", name)
            return {**fallback, "message": f"發生未預期的錯誤：{err}"}

    def support_about(self) -> dict[str, Any]:
        return self._safe("support_about", lambda: self._core.support_about(), {"ok": False})

    def support_status(self) -> dict[str, Any]:
        return self._safe("support_status", lambda: self._core.support_status(), {"ok": False, "rows": []})

    def support_export(self) -> dict[str, Any]:
        return self._safe("support_export", lambda: self._core.support_export(), {"ok": False})

    def open_tour(self) -> None:
        self._core.open_tour()

    def tour_state(self) -> dict[str, Any]:
        return self._safe("tour_state", lambda: self._core.tour_state(), {"ok": False})

    def git_state(self) -> dict[str, Any]:
        return self._safe("git_state", lambda: self._core.git_state(), {"ok": False})

    def git_set_identity(self, name: str = "", email: str = "") -> dict[str, Any]:
        return self._safe("git_set_identity", lambda: self._core.git_set_identity(str(name or ""), str(email or "")), {"ok": False})

    def git_open_installer(self) -> dict[str, Any]:
        return self._safe("git_open_installer", lambda: self._core.git_open_installer(), {"ok": False})

    def tour_finish(self, action: str = "") -> dict[str, Any]:
        return self._safe("tour_finish", lambda: self._core.tour_finish(str(action or "")), {"ok": False})

    def tour_try_note(self) -> dict[str, Any]:
        return self._safe("tour_try_note", lambda: self._core.tour_try_note(), {"ok": False})

    def show_input(self) -> None:
        self._core.show_input()

    def open_notebook(self) -> None:
        self._core.notes.open_notebook()

    def kb_add(self, path: str, trust: bool = False) -> dict[str, Any]:
        return self._core.kb_add(path, trust)

    def kb_set_enabled(self, target: str, enabled: bool) -> dict[str, Any]:
        return self._core.kb_set_enabled(target, enabled)

    def kb_remove(self, target: str) -> dict[str, Any]:
        return self._core.kb_remove(target)

    def team_state(self) -> dict[str, Any]:
        return self._core.team_state()

    def team_set_roots(self, roots: list[str]) -> dict[str, Any]:
        return self._core.team_set_roots(roots)

    def team_refresh(self) -> dict[str, Any]:
        return self._core.team_refresh()

    def team_trust(self, root: str) -> dict[str, Any]:
        return self._core.team_trust(root)

    def team_sources(self, path: str) -> dict[str, Any]:
        return self._core.team_sources(path)

    def team_hints(self, question: str) -> dict[str, Any]:
        return self._core.team_hints(question)

    def kb_similar(self, form: dict[str, Any]) -> dict[str, Any]:
        return self._core.kb_similar(form)

    def add_duplicates(self) -> dict[str, Any]:
        return self._core.add_duplicates()

    def kb_browse(self) -> str | None:
        return self._core.ui.pick_folder()

    def kb_create_defaults(self) -> dict[str, Any]:
        return self._core.kb_create_defaults()

    def kb_create(self, form: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._core.kb_create(form if isinstance(form, dict) else {})
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("kb_create 失敗")
            return {"ok": False, "message": f"建立時發生未預期的錯誤：{err}"}

    def kb_share(self, target: str, folder: str, trust: bool = False) -> dict[str, Any]:
        return self._guard("kb_share", "分享", lambda: self._core.kb_share(target, folder, trust))

    def kb_push(self, target: str) -> dict[str, Any]:
        return self._guard("kb_push", "推送", lambda: self._core.kb_push(target))

    def kb_pull(self, target: str) -> dict[str, Any]:
        return self._guard("kb_pull", "更新", lambda: self._core.kb_pull(target))

    def kb_unlock(self, target: str, key: str, folder: str = "", trust: bool = False) -> dict[str, Any]:
        return self._guard("kb_unlock", "解鎖", lambda: self._core.kb_unlock(target, key, folder, trust))

    def kb_key_new(self, target: str) -> dict[str, Any]:
        return self._guard("kb_key_new", "更換金鑰", lambda: self._core.kb_key_new(target))

    def merge_versions(self, job_id: str, name: str) -> dict[str, Any]:
        return self._guard("merge_versions", "讀取內容", lambda: self._core.merge_versions(job_id, name))

    def merge_adjust(self, job_id: str, name: str, action: str, text: str = "") -> dict[str, Any]:
        return self._guard("merge_adjust", "調整", lambda: self._core.merge_adjust(job_id, name, str(action), text))

    @staticmethod
    def _guard(name: str, label: str, work: Any) -> dict[str, Any]:
        try:
            return work()
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("%s 失敗", name)
            return {"ok": False, "message": f"{label}時發生未預期的錯誤：{err}"}

    def kb_delete_info(self, target: str) -> dict[str, Any]:
        return self._core.kb_delete_info(str(target))

    def kb_delete(self, target: str, typed_name: str) -> dict[str, Any]:
        try:
            return self._core.kb_delete(str(target), str(typed_name))
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("kb_delete 失敗")
            return {"ok": False, "message": f"刪除時發生未預期的錯誤：{err}"}

    def open_path(self, path: str) -> bool:
        return self._core.open_path(str(path))

    def context_menu(self, enable: bool | None = None) -> dict[str, Any]:
        return self._core.context_menu(enable if isinstance(enable, bool) else None)

    # 加入我的知識庫
    def open_add(self) -> None:
        self._core.open_add([])

    def add_state(self) -> dict[str, Any]:
        return self._core.add_state()

    def add_jobs(self) -> list[dict[str, Any]]:
        """只回整理中的工作。完整狀態要檢查每個知識庫，比較慢；視窗剛開時先用這個把進度畫出來。"""
        return self._core.ingest.jobs()

    def add_pick(self, folder: bool = False) -> dict[str, Any]:
        return self._core.add_pick(bool(folder))

    def add_remove_path(self, path: str) -> dict[str, Any]:
        return self._core.add_remove_path(str(path))

    def add_clear(self) -> dict[str, Any]:
        return self._core.add_clear()

    def add_versions(self, target: str) -> dict[str, Any]:
        try:
            return self._core.add_versions(str(target or ""))
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("add_versions 失敗")
            return {"ok": False, "error": f"比對檔名時發生未預期的錯誤：{err}", "versions": []}

    def add_submit(self, target: str, mode: str, bundle: bool = False, redo: bool = False, parallel: int | None = None,
                   replaces: dict[str, str] | None = None) -> dict[str, Any]:
        try:
            return self._core.add_submit(str(target), str(mode), bool(bundle), bool(redo), parallel, replaces if isinstance(replaces, dict) else None)
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("add_submit 失敗")
            return {"ok": False, "error": f"加入時發生未預期的錯誤：{err}"}

    def ingest_summary(self) -> dict[str, Any]:
        return self._core.ingest_summary()

    def preview_job_page(self, job_id: str, page: str) -> dict[str, Any]:
        return self._core.preview_job_page(str(job_id), str(page))

    def ingest_action(self, action: str, job_id: str, name: str = "") -> dict[str, Any]:
        try:
            return self._core.ingest_action(str(action), str(job_id), str(name or ""))
        except Exception as err:  # noqa: BLE001
            log.exception("ingest_action 失敗")
            return {"ok": False, "message": f"發生未預期的錯誤：{err}", "state": self._core.add_state()}
