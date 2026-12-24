"""筆記的頁面（隨手記、筆記本、提醒視窗）可以呼叫的方法（pywebview 的 js_api）。每個公開方法對應 ui/notes/bridge.js 裡的一個 api.名稱。

這一層只做轉接與防呆：每個方法都回傳 {"ok": True, "data": …} 或 {"ok": False, "error": "給使用者看的訊息"}，
任何例外都要變成後者，不能讓頁面的 Promise 無聲無息地失敗。
"""
from __future__ import annotations

import functools
import logging
from datetime import datetime
from typing import Any, Callable

from . import osutil
from .core import WINDOW_ALERT, WINDOW_STICKY, NotesCore
from .store import DUE_FORMAT
from .modelclient import ModelError

log = logging.getLogger("deska")


def _exposed(locked: bool = True) -> Callable[[Callable[..., Any]], Callable[..., dict[str, Any]]]:
    """locked：執行時是否排隊。會等模型或等使用者的方法不排隊，否則整個介面會被卡住。"""

    def wrap(method: Callable[..., Any]) -> Callable[..., dict[str, Any]]:
        @functools.wraps(method)
        def call(self: "NotesApi", *args: Any) -> dict[str, Any]:
            try:
                if locked:
                    with self._core.lock:
                        return {"ok": True, "data": method(self, *args)}
                return {"ok": True, "data": method(self, *args)}
            except (ModelError, ValueError) as err:
                return {"ok": False, "error": str(err)}
            except Exception as err:  # noqa: BLE001 - 見模組說明
                log.exception("%s 失敗", method.__name__)
                return {"ok": False, "error": f"發生未預期的錯誤：{err}"}

        return call

    return wrap


def _group(group: Any) -> dict[str, Any]:
    """整理預覽送回來的那一組內容：缺東西就明講，不要到後面才出錯。"""
    if (not isinstance(group, dict) or not isinstance(group.get("source"), str) or not isinstance(group.get("images"), list)
            or not isinstance(group.get("originals"), dict) or not str(group.get("title") or "").strip()):
        raise ValueError("重新整理需要的資料不完整，請取消後重新整理一次。")
    return group


class NotesApi:
    def __init__(self, core: NotesCore) -> None:
        # 底線開頭：pywebview 只會把不是底線開頭的成員暴露給頁面。
        self._core = core

    # ---------- 隨手記 ----------

    @_exposed()
    def list_pages(self) -> dict[str, Any]:
        core = self._core
        return {"pages": core.store.list_pages(), "lastPage": core.settings.last_page, "dataDir": str(core.store.root)}

    @_exposed()
    def add_page(self) -> dict[str, Any]:
        page = self._core.store.add_page()
        self._core.changed()
        return page

    @_exposed()
    def update_page(self, page_id: str, md: str) -> None:
        self._core.store.update_page(str(page_id), md)
        self._core.changed(skip=WINDOW_STICKY)  # 隨手記自己正在打字，不用通知它

    @_exposed()
    def delete_page(self, page_id: str) -> None:
        self._core.store.delete_page(str(page_id))
        self._core.changed()

    @_exposed()
    def remember_page(self, page_id: str) -> None:
        if self._core.settings.last_page != str(page_id):
            self._core.settings.last_page = str(page_id)
            self._core.save_settings()

    # ---------- 整理 ----------

    @_exposed()
    def request_organize(self, scope: str, page_id: str | None = None, pick: bool = False) -> None:
        self._core.open_notebook({"type": "organize", "scope": str(scope), "pageId": page_id, "pick": bool(pick)})

    @_exposed(locked=False)
    def organize(self, page_ids: list[str] | None, options: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._core.organize(page_ids if isinstance(page_ids, list) else None, options)

    @_exposed(locked=False)
    def remerge(self, group: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._core.remerge(_group(group), options)

    @_exposed()
    def place(self, group: dict[str, Any]) -> dict[str, Any]:
        return self._core.place(_group(group))

    @_exposed()
    def commit(self, items: list[dict[str, Any]], page_ids: list[str]) -> list[dict[str, str]]:
        saved = self._core.store.commit(items, page_ids)
        self._core.reminders_changed()
        return saved

    @_exposed(locked=False)
    def cancel_organize(self) -> None:
        self._core.cancel_organize()

    # ---------- 加入知識庫 ----------

    @_exposed(locked=False)
    def kb_targets(self) -> dict[str, Any]:
        return self._core.kb_targets()

    @_exposed(locked=False)
    def add_to_kb(self, rels: list[str], target: str | None = None) -> dict[str, Any]:
        if not isinstance(rels, list) or not rels:
            raise ValueError("沒有指定要加入哪一個頁面。")
        return self._core.add_to_kb([str(rel) for rel in rels], str(target) if target else None)

    @_exposed()
    def set_add_after_save(self, enabled: bool) -> None:
        self._core.set_add_after_save(enabled is True)

    @_exposed()
    def open_kb_progress(self) -> None:
        self._core._kb().open_progress()

    @_exposed()
    def undo(self) -> bool:
        done = self._core.store.undo()
        self._core.reminders_changed()
        return done

    # ---------- 筆記 ----------

    @_exposed()
    def list_notes(self) -> dict[str, Any]:
        return self._core.notes_state()

    @_exposed()
    def read_note(self, rel: str) -> dict[str, Any]:
        return self._core.store.read_note(str(rel))

    @_exposed()
    def note_stamp(self, rel: str) -> str:
        """筆記檔的修改時間。頁面用它發現別的軟體改過這個檔。"""
        return self._core.store.note_stamp(str(rel))

    @_exposed(locked=False)
    def refine(self, rel: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """把一份已經存檔的筆記交給 AI 重新整理，回傳預覽用的結果。"""
        return self._core.refine(str(rel), options)

    @_exposed()
    def write_note(self, note: dict[str, Any]) -> str:
        rel = self._core.store.write_note(note)
        self._core.changed()
        return rel

    @_exposed()
    def delete_note(self, rel: str) -> None:
        self._core.store.delete_note(str(rel))
        self._core.changed()

    @_exposed()
    def relocate_note(self, rel: str, to: dict[str, Any]) -> str:
        to = to if isinstance(to, dict) else {}
        new_rel = self._core.store.relocate(str(rel), title=to.get("title"), category=to.get("category"))
        self._core.changed()
        return new_rel

    @_exposed()
    def rename_category(self, old: str, new: str) -> None:
        self._core.store.rename_category(str(old), new)
        self._core.changed()

    @_exposed()
    def search(self, query: str) -> list[dict[str, Any]]:
        return self._core.store.search(query)

    @_exposed()
    def restore_trash(self, trash_id: str) -> str:
        rel = self._core.store.restore_trash(str(trash_id))
        self._core.changed()
        return rel

    @_exposed()
    def purge_trash(self, trash_id: str) -> None:
        self._core.store.purge_trash(str(trash_id))
        self._core.changed()

    @_exposed()
    def add_asset(self, data_url: str) -> str | None:
        return self._core.store.add_asset(data_url)

    # ---------- 筆記助理 ----------
    # 都不排隊：送訊息要等服務啟動，讀紀錄要問服務；需要鎖的地方助理自己會拿。

    @_exposed(locked=False)
    def assistant_send(self, text: str, session_id: str | None = None, page: str | None = None) -> dict[str, Any]:
        return self._core.assistant.send(text, session_id, page)

    @_exposed(locked=False)
    def assistant_stop(self, session_id: str) -> bool:
        return self._core.assistant.interrupt(str(session_id))

    @_exposed(locked=False)
    def assistant_snapshot(self, session_id: str | None = None) -> dict[str, Any]:
        return self._core.assistant.snapshot(session_id)

    @_exposed(locked=False)
    def assistant_apply(self, session_id: str, keys: list[str] | None = None) -> dict[str, Any]:
        return self._core.assistant.apply(str(session_id), keys)

    @_exposed(locked=False)
    def assistant_discard(self, session_id: str, keys: list[str] | None = None) -> list[dict[str, Any]]:
        return self._core.assistant.discard(str(session_id), keys)

    @_exposed(locked=False)
    def assistant_forget(self, session_id: str) -> None:
        self._core.assistant.forget(str(session_id))

    @_exposed(locked=False)
    def assistant_undo(self, session_id: str) -> dict[str, Any]:
        return self._core.assistant.undo(str(session_id))

    @_exposed()
    def view_image(self, src: str, title: str = "") -> dict[str, Any]:
        """把筆記裡的一張圖放到檢視視窗放大看。src 是頁面上那張圖的網址。"""
        return self._core.view_image(str(src or ""), str(title or ""))

    @_exposed()
    def reveal_note(self, rel: str) -> None:
        osutil.reveal_file(self._core.store.resolve_note(rel))

    @_exposed()
    def reveal_category(self, name: str) -> None:
        osutil.open_folder(self._core.category_folder(name))

    @_exposed(locked=False)
    def read_clipboard(self) -> dict[str, str] | None:
        return osutil.read_clipboard()

    # ---------- 提醒 ----------

    @_exposed()
    def list_alerts(self) -> dict[str, Any]:
        """時間到了、還沒處理的提醒（提醒視窗用）。"""
        return {"alerts": self._core.store.alerts(), "now": datetime.now().strftime(DUE_FORMAT)}

    @_exposed()
    def add_reminder(self, data: dict[str, Any]) -> dict[str, Any]:
        item = self._core.store.add_reminder(data if isinstance(data, dict) else {})
        self._core.reminders_changed()
        return item

    @_exposed()
    def update_reminder(self, reminder_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        item = self._core.store.update_reminder(str(reminder_id), changes if isinstance(changes, dict) else {})
        self._core.reminders_changed()
        return item

    @_exposed()
    def snooze_reminder(self, reminder_id: str, minutes: Any) -> None:
        try:
            self._core.snooze_reminder(str(reminder_id), int(minutes))
        except (TypeError, ValueError) as err:
            raise ValueError("延後的時間不對。") from err

    @_exposed()
    def delete_reminder(self, reminder_id: str) -> None:
        self._core.store.delete_reminder(str(reminder_id))
        self._core.reminders_changed()

    @_exposed()
    def open_reminder(self, reminder_id: str) -> None:
        self._core.open_reminder(str(reminder_id))

    @_exposed()
    def close_alert(self) -> None:
        self._core.ui.hide(WINDOW_ALERT)

    # ---------- 設定 ----------

    @_exposed()
    def get_config(self) -> dict[str, Any]:
        return self._core.public_settings()

    # ---------- 視窗 ----------

    @_exposed()
    def open_notebook(self, command: dict[str, Any] | None = None) -> None:
        self._core.open_notebook(command if isinstance(command, dict) else None)

    @_exposed()
    def open_settings(self) -> None:
        self._core.open_settings()

    @_exposed()
    def show_sticky(self) -> None:
        self._core.show_sticky()

    @_exposed()
    def ask_kb(self) -> None:
        self._core.ask_kb()

    @_exposed()
    def open_chat(self) -> None:
        self._core.open_chat()

    @_exposed()
    def open_data_dir(self) -> None:
        self._core.open_notes_folder()

    @_exposed()
    def open_external(self, url: str) -> None:
        osutil.open_url(str(url))

    @_exposed()
    def hide_sticky(self) -> None:
        self._core.ui.hide(WINDOW_STICKY)

    @_exposed()
    def sticky_focus(self, focused: bool) -> None:
        self._core.set_sticky_focused(focused)

    @_exposed()
    def resize_sticky(self, width: Any, height: Any) -> None:
        try:
            self._core.ui.resize_sticky(int(width), int(height))
        except (TypeError, ValueError):
            pass
