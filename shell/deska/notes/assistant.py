"""筆記助理：筆記本右側面板裡的對話，幫使用者查筆記、整理筆記。

和問答是分開的：自己的服務（agent/notes.config.ts）、自己的對話紀錄（note-sessions/）、只有處理筆記的工具。
助理改不到筆記：它的修改只記在那場對話自己的暫存檔（workspace/changes.json，見 agent/tools/notetools.ts）。
這裡把暫存的修改整理成清單給筆記本顯示前後對照，使用者按確定才真的寫入；寫入後可以復原最近一次。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

from .. import paths
from ..client import ApiError
from ..service import AgentService, ServiceError, build_notes_env
from ..settings import Settings
from ..tasks import STATUS_RUNNING, Coordinator, Task
from .store import IMAGE_MD, Store

log = logging.getLogger(__name__)

EVENT_ASSISTANT = "assistant:event"
EVENT_ASSISTANT_STATE = "assistant:state"
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_CHANGES_FILE = "changes.json"
_APPLIED_FILE = "applied.json"
# 使用者目前打開哪一頁、上一輪之後確定或放棄了哪些修改，放在訊息最前面給模型看；面板顯示訊息時會把它拿掉。
CONTEXT_OPEN, CONTEXT_CLOSE = "〔", "〕"
_LOST_MIN_CHARS = 2
OP_CREATE, OP_DELETE, OP_MODIFY, OP_MOVE = "create", "delete", "modify", "move"


class AssistantError(ValueError):
    """訊息已經寫成可以直接給使用者看的文字。"""


def plain_line(line: str) -> str:
    """比對用：一行內容去掉 Markdown 記號與空白。標題、表格分隔線、程式碼圍欄、太短的行不比。和 notetools.ts 的 plainLine 相同。"""
    if re.match(r"\s*(#{1,6}\s|```|~~~)", line) or re.match(r"\s*\|?[\s:|-]+\|?\s*$", line):
        return ""
    text = IMAGE_MD.sub(" ", line)
    text = re.sub(r"^\s*(>+|[-*+]|\d+[.)])\s+", "", text)
    text = re.sub(r"[*_`~|\\\s]", "", text).lower()
    return text if len(text) >= _LOST_MIN_CHARS else ""


def _name(category: str, title: str) -> str:
    return f"{category}/{title}"


class NoteAssistant:
    def __init__(self, get_store: Callable[[], Store], get_settings: Callable[[], Settings], lock: threading.RLock,
                 post: Callable[[str, Any], None], changed: Callable[[], None]) -> None:
        self._get_store = get_store
        self._lock = lock          # 和筆記其他讀寫共用同一把鎖
        self._post = post          # 把事件送到筆記本視窗（不等畫面）
        self._changed = changed    # 筆記有變動，請各視窗重新整理
        self._root: Path | None = None
        self._notes: list[str] = []  # 下一則訊息要順便告訴模型的事（確定或放棄了哪些修改）
        self.service = AgentService(on_log=lambda line: log.info("notes-agent: %s", line), config="notes.config.ts")
        self.tasks = Coordinator(self.service, get_settings, self._env)
        self.tasks.on_event = self._on_event
        self.tasks.on_finished = self._on_finished

    def _env(self, settings: Settings, token: str) -> dict[str, str]:
        self._root = self._get_store().root
        return build_notes_env(settings, token, str(self._root))

    # ---- 服務 ----

    def reset(self) -> None:
        """模型設定或筆記資料夾改了：停掉服務，下次用到時照新的設定啟動。"""
        self.service.stop()

    def stop(self) -> None:
        self.tasks.stop()

    def _ready(self) -> None:
        # 筆記資料夾換了位置：服務還指著舊的，重啟
        if self.service.running and self._root != self._get_store().root:
            self.service.stop()

    # ---- 對話 ----

    def send(self, text: str, session_id: str | None, page: str | None) -> dict[str, Any]:
        text = str(text or "").strip()
        if not text:
            raise AssistantError("請輸入要請助理做的事。")
        self._ready()
        context = []
        if page:
            store = self._get_store()
            try:
                meta = store.read_note(page)["meta"]
                context.append(f"{CONTEXT_OPEN}目前打開的頁面：{_name(meta['category'], meta['title'])}{CONTEXT_CLOSE}")
            except (OSError, ValueError):
                pass
        with self._lock:
            context += [f"{CONTEXT_OPEN}{note}{CONTEXT_CLOSE}" for note in self._notes]
            self._notes = []
        known = self._known(session_id)
        try:
            sid = self.tasks.submit("\n".join([*context, text]), session_id=known)
        except (ServiceError, ApiError) as err:
            raise AssistantError(f"筆記助理沒有啟動成功：{err}") from err
        if known is None:
            self._drop_other_sessions(sid)
        return {"session": sid}

    def _drop_other_sessions(self, keep: str) -> None:
        """筆記助理不留對話歷史：開了新的對話，先前的紀錄（訊息、暫存的修改、復原資料）就刪掉，資料夾不會越來越大。"""
        root = paths.note_sessions_dir()
        if not root.is_dir():
            return
        for folder in root.iterdir():
            task = self.tasks.task(folder.name)
            if folder.name == keep or not folder.is_dir() or (task is not None and task.status == STATUS_RUNNING):
                continue
            shutil.rmtree(folder, ignore_errors=True)

    def forget(self, session_id: str) -> None:
        """面板按了「開新對話」：這場對話的紀錄直接刪掉。"""
        if not _SESSION_ID.match(session_id or ""):
            return
        task = self.tasks.task(session_id)
        if task is not None and task.status == STATUS_RUNNING:
            raise AssistantError("助理還在做事，先按「停止」。")
        shutil.rmtree(paths.note_sessions_dir() / session_id, ignore_errors=True)

    def _known(self, session_id: str | None) -> str | None:
        """面板記著的對話如果已經不在（紀錄被清掉），就開新的。"""
        if not session_id or not _SESSION_ID.match(session_id):
            return None
        return session_id if (paths.note_sessions_dir() / session_id).is_dir() else None

    def interrupt(self, session_id: str) -> bool:
        try:
            return self.tasks.interrupt(session_id)
        except (ServiceError, ApiError, OSError):
            return False

    def snapshot(self, session_id: str | None) -> dict[str, Any]:
        """面板打開時要畫的東西：這場對話的紀錄、是不是還在跑、還沒確定的修改。對話不在了就回空的。"""
        sid = self._known(session_id)
        if sid is None:
            return {"session": None, "events": [], "running": False, "draft": "", "changes": [], "canUndo": False}
        self._ready()
        try:
            events = self.tasks.client().history(sid)["events"]
        except (ServiceError, ApiError, OSError) as err:
            raise AssistantError(f"讀不到筆記助理的對話紀錄：{err}") from err
        task = self.tasks.task(sid)
        return {"session": sid, "events": events, "running": bool(task and task.status == STATUS_RUNNING),
                "draft": task.draft if task else "", "changes": self.changes(sid), "canUndo": self.can_undo(sid)}

    def _on_event(self, session_id: str, event: dict[str, Any]) -> None:
        self._post(EVENT_ASSISTANT, {"session": session_id, "event": event})

    def _on_finished(self, task: Task, message: str) -> None:
        self._post(EVENT_ASSISTANT_STATE, {"session": task.session_id, "status": task.status,
                                           "message": task.error if task.error else "", "changes": self._safe_changes(task.session_id)})

    def _safe_changes(self, session_id: str) -> list[dict[str, Any]]:
        try:
            return self.changes(session_id)
        except (AssistantError, OSError, ValueError):
            log.warning("讀不到筆記助理暫存的修改", exc_info=True)
            return []

    # ---- 暫存的修改 ----

    def _workspace(self, session_id: str) -> Path:
        if not _SESSION_ID.match(session_id or ""):
            raise AssistantError("對話的代號不正確")
        return paths.note_sessions_dir() / session_id / "workspace"

    def _load(self, session_id: str) -> dict[str, dict[str, Any]]:
        file = self._workspace(session_id) / _CHANGES_FILE
        if not file.is_file():
            return {}
        return dict(json.loads(file.read_text(encoding="utf-8")).get("pages") or {})

    def _save(self, session_id: str, pages: dict[str, dict[str, Any]]) -> None:
        file = self._workspace(session_id) / _CHANGES_FILE
        file.parent.mkdir(parents=True, exist_ok=True)
        temp = file.with_name(file.name + ".tmp")
        temp.write_text(json.dumps({"pages": pages}, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(file)

    def _current(self, store: Store, rel: str) -> dict[str, Any] | None:
        try:
            return store.read_note(rel)
        except (OSError, ValueError):
            return None

    def changes(self, session_id: str) -> list[dict[str, Any]]:
        """還沒確定的修改，一頁一筆：做了什麼、前後的內容、有沒有內容不見了、這段期間使用者是不是自己改過。"""
        with self._lock:
            store = self._get_store()
            staged = self._load(session_id)
            if not staged:
                return []
            notes = {note["rel"]: store.read_note(note["rel"]) for note in store.list_notes()}
            # 全部確定之後，筆記裡會有的每一行
            kept: set[str] = set()
            for rel, note in notes.items():
                if rel not in staged:
                    kept.update(plain_line(line) for line in note["md"].split("\n"))
            for page in staged.values():
                if not page.get("deleted"):
                    kept.update(plain_line(line) for line in str(page.get("md") or "").split("\n"))
            rows = []
            for key, page in staged.items():
                base, deleted = page.get("base"), bool(page.get("deleted"))
                old_md, new_md = str(page.get("baseMd") or ""), "" if deleted else str(page.get("md") or "")
                current = notes.get(base) if base else None
                old_name = _name(current["meta"]["category"], current["meta"]["title"]) if current else ""
                new_name = _name(page["category"], page["title"])
                op = OP_DELETE if deleted else OP_CREATE if not base else OP_MODIFY if new_md != old_md else OP_MOVE
                conflict = ""
                if base and current is None:
                    conflict = "這一頁已經不在了（被刪除或改名）。"
                elif base and current["md"].strip() != old_md.strip():
                    conflict = "助理讀過之後，這一頁又被改過。直接寫入會蓋掉那些修改。"
                lost = []
                seen: set[str] = set()
                for line in old_md.split("\n") if base else []:
                    plain = plain_line(line)
                    if plain and plain not in kept and plain not in seen:
                        seen.add(plain)
                        lost.append(line.strip())
                rows.append({"key": key, "op": op, "rel": base, "name": old_name if deleted else new_name,
                             "oldName": old_name, "renamed": bool(base) and not deleted and bool(old_name) and old_name != new_name,
                             "category": page["category"], "title": page["title"],
                             "oldMd": old_md, "newMd": new_md, "conflict": conflict, "lost": lost})
            return rows

    def discard(self, session_id: str, keys: list[str] | None = None) -> list[dict[str, Any]]:
        """放棄修改（keys 沒給就是全部）。筆記沒有被動過，只是把暫存的拿掉。"""
        with self._lock:
            staged = self._load(session_id)
            dropped = [self._label(page) for key, page in staged.items() if keys is None or key in keys]
            self._save(session_id, {key: page for key, page in staged.items() if keys is not None and key not in keys})
            if dropped:
                self._notes.append(f"使用者放棄了這些修改，這幾頁維持原樣：{'、'.join(dropped)}")
        return self.changes(session_id)

    @staticmethod
    def _label(page: dict[str, Any]) -> str:
        base = str(page.get("base") or "")
        return base[len("notes/"):-len(".md")] if base.startswith("notes/") else _name(page["category"], page["title"])

    def apply(self, session_id: str, keys: list[str] | None = None) -> dict[str, Any]:
        """把修改寫進筆記（keys 沒給就是全部）。這段期間被使用者改過的頁面不寫，留在清單上。"""
        with self._lock:
            store = self._get_store()
            rows = [row for row in self.changes(session_id) if keys is None or row["key"] in keys]
            staged = self._load(session_id)
            applied: list[dict[str, Any]] = []
            skipped: list[dict[str, str]] = []
            for row in rows:
                if row["conflict"]:
                    skipped.append({"name": row["name"], "message": row["conflict"]})
                    continue
                key, rel = row["key"], row["rel"]
                before = self._current(store, rel) if rel else None
                saved = {"rel": rel, "title": before["meta"]["title"], "category": before["meta"]["category"], "tags": before["meta"]["tags"],
                         "summary": before["meta"]["summary"], "md": before["md"]} if before else None
                try:
                    if row["op"] == OP_DELETE:
                        store.delete_note(rel)
                        applied.append({"op": OP_DELETE, "name": row["name"], "before": saved})
                    else:
                        target = store.write_note({"rel": rel, "title": row["title"], "category": row["category"],
                                                   "tags": saved["tags"] if saved else [], "summary": saved["summary"] if saved else "",
                                                   "md": row["newMd"]})
                        applied.append({"op": row["op"], "name": row["name"], "rel": target, "md": store.read_note(target)["md"], "before": saved})
                except (OSError, ValueError) as err:
                    skipped.append({"name": row["name"], "message": f"寫入失敗：{err}"})
                    continue
                staged.pop(key, None)
            self._save(session_id, staged)
            if applied:
                file = self._workspace(session_id) / _APPLIED_FILE
                file.write_text(json.dumps(applied, ensure_ascii=False), encoding="utf-8")
                self._notes.append(f"使用者已經確定寫入這些修改：{'、'.join(item['name'] for item in applied)}")
        if applied:
            self._changed()
        return {"applied": [{"name": item["name"], "rel": item.get("rel"), "op": item["op"]} for item in applied],
                "skipped": skipped, "changes": self.changes(session_id), "canUndo": self.can_undo(session_id)}

    def can_undo(self, session_id: str) -> bool:
        return (self._workspace(session_id) / _APPLIED_FILE).is_file()

    def undo(self, session_id: str) -> dict[str, Any]:
        """復原最近一次寫入：把那幾頁還原成寫入前的樣子。寫入之後又被改過的頁面不動。"""
        with self._lock:
            store = self._get_store()
            file = self._workspace(session_id) / _APPLIED_FILE
            if not file.is_file():
                raise AssistantError("沒有可以復原的寫入。")
            restored: list[str] = []
            skipped: list[dict[str, str]] = []
            for item in json.loads(file.read_text(encoding="utf-8")):
                before, name = item.get("before"), item["name"]
                try:
                    if item["op"] == OP_DELETE:
                        store.write_note({key: value for key, value in before.items() if key != "rel"})
                    else:
                        current = self._current(store, item["rel"])
                        if current is None or current["md"].strip() != str(item["md"]).strip():
                            skipped.append({"name": name, "message": "寫入之後這一頁又被改過，沒有還原。"})
                            continue
                        if before is None:
                            store.delete_note(item["rel"])
                        else:
                            store.write_note({**before, "rel": item["rel"]})
                    restored.append(name)
                except (OSError, ValueError) as err:
                    skipped.append({"name": name, "message": f"還原失敗：{err}"})
            file.unlink(missing_ok=True)
            if restored:
                self._notes.append(f"使用者復原了剛才的寫入，這幾頁回到修改前的樣子：{'、'.join(restored)}")
        if restored:
            self._changed()
        return {"restored": restored, "skipped": skipped}
