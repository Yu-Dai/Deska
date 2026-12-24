"""資料層：全部是磁碟上的一般檔案。

<筆記資料夾>/
  notes/<分類>/<主題>.md      筆記本身：一般的 Markdown 檔，任何編輯器都能開。分類就是資料夾
  assets/                    貼上的圖片（筆記裡寫成 ../../assets/檔名）
  pages.json                 隨手記的頁面（還沒整理的）
  reminders.json             提醒
  kb-links.json              哪些筆記加入過哪個知識庫（notes/kblink.py）
  archive/DATE.json          整理過的隨手記原文（永久留底）
  log.json                   整理紀錄
  undo.json                  最近一次整理的復原資料
  .history/                  每次覆寫前的備份
  .trash/                    最近刪除的筆記，保留 30 天

筆記檔的開頭是幾行資料欄位（title、tags、summary、updated），夾在兩行 --- 之間，後面才是內文。
別的軟體建立的 .md 沒有這幾行也沒關係：標題用檔名，分類用資料夾名稱。
"""
from __future__ import annotations

import base64
import json
import random
import re
import shutil
import string
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TRASH_KEEP_DAYS = 30
LOG_KEEP = 500
NAME_MAX_CHARS = 80
_FOLDERS = ("assets", "notes", "archive", ".history", ".trash")
NOTE_SUFFIX = ".md"
IMG_PREFIX = "../../assets/"  # notes/<分類>/<主題>.md 相對於 assets/
_UID_CHARS = string.ascii_lowercase + string.digits
_IMAGE_DATA_URL = re.compile(r"^data:image/(png|jpeg|gif|webp|bmp);base64,(.+)$", re.DOTALL)
_NUMBERED_SUFFIX = re.compile(r"( \(\d+\))?\.md$")
_NUMBERED_STEM = re.compile(r" \(\d+\)$")
_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FRONT_LINE = re.compile(r"^([A-Za-z_][\w-]*):[ \t]*(.*)$")
# Markdown 的圖片：![說明](路徑 "標題")。只認放在 assets/ 的。
IMAGE_MD = re.compile(r'!\[([^\]\n]*)\]\(<?[^)\s>]*assets/([\w.-]+)>?(?:\s+"([^"\n]*)")?\)')
# 圖片直接寫在文字裡的寫法：![說明](data:image/png;base64,……)
_INLINE_IMAGE_MD = re.compile(r'!\[([^\]\n]*)\]\(<?(data:[^)\s>]*)>?(?:\s+"[^"\n]*")?\)')
_TRASH_ID = re.compile(r"^[\w-]+$", re.ASCII)
DUE_FORMAT = "%Y-%m-%dT%H:%M"  # 提醒時間：使用者電腦的當地時間，到分鐘
REMINDER_TITLE_MAX_CHARS = 200
ASSET_SWEEP_MIN_AGE = timedelta(days=1)
IMAGE_MARK = "[圖片: {}]"  # 送給 AI 的文字裡，圖片所在位置的記號


def date_str(when: datetime | None = None) -> str:
    return (when or datetime.now()).strftime("%Y-%m-%d")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _uid() -> str:
    return f"{_stamp()}-{''.join(random.choices(_UID_CHARS, k=4))}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def safe_name(text: Any) -> str:
    """把標題變成可以當檔名的字串（去掉 Windows 檔名不允許的字元）。"""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', " ", str(text or ""))
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r"^[. ]+|[. ]+$", "", name)[:NAME_MAX_CHARS]
    return name or "未命名"


def _unesc(text: str) -> str:
    return text.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def md_to_text(markdown: Any) -> str:
    """Markdown 去掉記號後的純文字（搜尋、比長度用）。"""
    text = IMAGE_MD.sub(" ", str(markdown or ""))
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*(#{1,6}|>+|[-*+]|\d+\.)\s+", " ", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\|?[\s:|-]+\|?\s*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`=~|\[\]\\]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def md_to_search_text(markdown: Any) -> str:
    """搜尋用的文字：盡量和畫面上看到的一樣。粗體之類的記號直接拿掉（不換成空白），字中間有格式也找得到；
    底線留著，TP_I2C_SDA 這種名稱才找得到。"""
    text = IMAGE_MD.sub(" ", str(markdown or ""))
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*(#{1,6}|>+|[-*+]|\d+\.)\s+", " ", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\|?[\s:|-]+\|?\s*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|~=<>])", r"\1", text)      # 編輯器存檔時加的跳脫符號
    text = re.sub(r"\*\*|~~|==|`|(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])", "", text)
    text = text.replace("|", " ")
    return re.sub(r"\s+", " ", text).strip()


def images_in(markdown: Any) -> list[str]:
    """內容裡用到的圖片檔名，照出現順序，不重複。"""
    return list(dict.fromkeys(match.group(2) for match in IMAGE_MD.finditer(str(markdown or ""))))


def image_md(name: str, alt: str = "") -> str:
    return f"![{alt}]({IMG_PREFIX}{name})"


def format_note_file(meta: dict[str, Any], body: str) -> str:
    def line(value: Any) -> str:
        return re.sub(r"\s*\r?\n\s*", " ", str(value if value is not None else "")).strip()

    tags = ", ".join(line(tag).replace(",", " ") for tag in meta.get("tags") or [])
    front = ["---", f"title: {line(meta['title'])}", f"tags: [{tags}]", f"summary: {line(meta.get('summary'))}",
             f"updated: {line(meta.get('updated'))}", "---", ""]
    return "\n".join(front) + "\n" + str(body or "").strip() + "\n"


def parse_note_file(raw: str) -> dict[str, Any]:
    """回傳 meta（檔案開頭的資料欄位）與 md（內文）。沒有資料欄位的檔案整份都是內文。"""
    raw = raw.lstrip("\ufeff")
    meta: dict[str, Any] = {}
    body = raw
    front = _FRONT.match(raw)
    if front:
        for row in front.group(1).splitlines():
            found = _FRONT_LINE.match(row)
            if found:
                value = found.group(2).strip()
                meta[found.group(1)] = value[1:-1] if len(value) > 1 and value[0] == value[-1] == '"' and '"' not in value[1:-1] else value
        body = raw[front.end():]
    tags = str(meta.get("tags", "")).strip().strip("[]")
    meta["tags"] = [tag.strip().strip("\"'") for tag in tags.split(",") if tag.strip()]
    return {"meta": meta, "md": body.replace("\r\n", "\n").strip()}


def _has_content(page: dict[str, Any]) -> bool:
    return bool(page["md"].strip())


def _new_page() -> dict[str, Any]:
    return {"id": _uid(), "md": "", "images": [], "updated": _now_iso()}


def parse_due(value: Any) -> datetime | None:
    try:
        return datetime.strptime(str(value), DUE_FORMAT)
    except ValueError:
        return None


class Store:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        for folder in _FOLDERS:
            (self.root / folder).mkdir(parents=True, exist_ok=True)

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @staticmethod
    def _read_json(file: Path, fallback: Any) -> Any:
        try:
            return json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return fallback

    @staticmethod
    def _write(file: Path, content: str) -> None:
        """先寫到暫存檔再換名，寫到一半當機也不會留下半個檔案。一律用 \\n 換行。"""
        file.parent.mkdir(parents=True, exist_ok=True)
        temp = file.with_name(file.name + ".tmp")
        temp.write_bytes(content.encode("utf-8"))
        temp.replace(file)

    def _write_json(self, file: Path, data: Any, indent: int | None = 2) -> None:
        self._write(file, json.dumps(data, ensure_ascii=False, indent=indent))

    def resolve_note(self, rel: Any) -> Path:
        """只允許存取 notes/ 內的 .md。"""
        target = (self.root / str(rel)).resolve()
        if self.path("notes") not in target.parents or target.suffix != NOTE_SUFFIX:
            raise ValueError(f"不允許的路徑：{rel}")
        return target

    def asset_path(self, name: str) -> Path:
        return self.path("assets", Path(str(name)).name)

    # ---------- 隨手記頁面 ----------

    def list_pages(self) -> list[dict[str, Any]]:
        """每一頁：md 是使用者寫的內容（Markdown）；images 是內容裡用到的圖片檔名。"""
        pages = self._read_json(self.path("pages.json"), [])
        if not isinstance(pages, list) or not pages:
            pages = [_new_page()]
            self._save_pages(pages)
        return pages

    def _save_pages(self, pages: list[dict[str, Any]]) -> None:
        self._write_json(self.path("pages.json"), pages)

    def add_page(self) -> dict[str, Any]:
        pages = self.list_pages()
        # 已經有空白頁就直接用它，避免空白頁越積越多。
        for page in pages:
            if not _has_content(page):
                return page
        page = _new_page()
        pages.append(page)
        self._save_pages(pages)
        return page

    def update_page(self, page_id: str, md: Any) -> dict[str, Any] | None:
        pages = self.list_pages()
        page = next((item for item in pages if item["id"] == page_id), None)
        if page is None:
            return None
        page["md"] = str(md if md is not None else "")
        page["images"] = images_in(page["md"])
        page["updated"] = _now_iso()
        self._save_pages(pages)
        return page

    def add_asset(self, data_url: Any) -> str | None:
        """把貼上的圖片存進 assets/，回傳檔名；不是圖片就回傳 None。"""
        match = _IMAGE_DATA_URL.match(str(data_url or ""))
        if not match:
            return None
        try:
            data = base64.b64decode(match.group(2))
        except ValueError:
            return None
        name = f"{_uid()}.{'jpg' if match.group(1) == 'jpeg' else match.group(1)}"
        self.path("assets", name).write_bytes(data)
        return name

    def absorb_inline_images(self) -> int:
        """隨手記裡直接寫在文字中的圖片（data: 開頭、整張圖編成一長串字）存成 assets/ 的檔案，內容改成引用檔案。回傳處理了幾張。
        從網頁、Word、Teams 複製含圖片的內容貼上時會出現這種寫法。不處理的話這一長串字會被當成文字送給模型。"""
        pages = self.list_pages()
        count = 0

        def swap(match: re.Match[str]) -> str:
            nonlocal count
            count += 1
            name = self.add_asset(match.group(2))
            return image_md(name, match.group(1)) if name else "（這裡原本有一張圖片，格式無法加入）"

        for page in pages:
            md = _INLINE_IMAGE_MD.sub(swap, str(page.get("md") or ""))
            if md != page.get("md"):
                page["md"], page["images"], page["updated"] = md, images_in(md), _now_iso()
        if count:
            self._save_pages(pages)
        return count

    def sweep_assets(self) -> int:
        """清掉沒有任何地方用到的圖片（例如貼上後又刪掉的）。只清放了一天以上的，回傳清掉幾個。
        筆記、隨手記、留底、備份、最近刪除、復原資料只要有一處提到檔名就保留。"""
        files = [file for file in self.path("assets").iterdir() if file.is_file()
                 and datetime.now() - datetime.fromtimestamp(file.stat().st_mtime) > ASSET_SWEEP_MIN_AGE]
        if not files:
            return 0
        used: set[str] = set()
        sources = [self.path("pages.json"), self.path("undo.json")]
        for folder, pattern in (("notes", f"*{NOTE_SUFFIX}"), (".history", "*"), (".trash", "*.json"), ("archive", "*.json")):
            sources.extend(self.path(folder).rglob(pattern))
        names = [file.name for file in files]
        for source in sources:
            try:
                text = source.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                if source.is_file():
                    return 0  # 有檔案讀不了就不清，寧可多留
                continue
            used.update(name for name in names if name in text)
        removed = 0
        for file in files:
            if file.name not in used:
                file.unlink(missing_ok=True)
                removed += 1
        return removed

    def delete_page(self, page_id: str) -> None:
        pages = self.list_pages()
        page = next((item for item in pages if item["id"] == page_id), None)
        if page is None:
            return
        for name in page["images"]:
            self.asset_path(name).unlink(missing_ok=True)
        self._save_pages([item for item in pages if item["id"] != page_id])
        self.list_pages()  # 確保至少留一頁

    # ---------- 筆記 ----------

    def _note_meta(self, file: Path, meta: dict[str, Any]) -> dict[str, Any]:
        """檔名與資料夾說了算：別的軟體改了檔名或搬了資料夾，標題與分類跟著變。
        檔案開頭的 title 只在它對得上檔名時才用（標題有檔名不能用的字元時，完整的標題只存在那裡）。"""
        stem = file.stem
        title = str(meta.get("title") or "").strip()
        if not title or safe_name(title) != _NUMBERED_STEM.sub("", stem):
            title = stem
        return {"title": title, "category": file.parent.name, "tags": meta.get("tags") or [], "summary": str(meta.get("summary") or ""),
                "updated": str(meta.get("updated") or "") or date_str(datetime.fromtimestamp(file.stat().st_mtime))}

    def _read(self, file: Path) -> dict[str, Any]:
        parsed = parse_note_file(file.read_text(encoding="utf-8", errors="replace"))
        return {"meta": self._note_meta(file, parsed["meta"]), "md": parsed["md"], "stamp": str(file.stat().st_mtime_ns)}

    def list_notes(self) -> list[dict[str, Any]]:
        notes = []
        for category in self.path("notes").iterdir():
            if not category.is_dir() or category.name.startswith("."):
                continue
            for file in category.glob(f"*{NOTE_SUFFIX}"):
                try:
                    meta = self._read(file)["meta"]
                except OSError:
                    continue
                notes.append({"rel": f"notes/{category.name}/{file.name}", **meta})
        return sorted(notes, key=lambda note: (note["category"].casefold(), note["title"].casefold()))

    def find_note(self, title: Any) -> dict[str, Any] | None:
        wanted = str(title or "").strip().lower()
        return next((note for note in self.list_notes() if note["title"].strip().lower() == wanted), None)

    def read_note(self, rel: str) -> dict[str, Any]:
        """meta、md（內文）、stamp（檔案的修改時間，用來發現別的軟體改過這個檔）。"""
        return {"rel": rel, **self._read(self.resolve_note(rel))}

    def note_stamp(self, rel: str) -> str:
        try:
            return str(self.resolve_note(rel).stat().st_mtime_ns)
        except OSError:
            return ""

    def _backup(self, rel: str) -> None:
        source = self.resolve_note(rel)
        if source.exists():
            flat = re.sub(r"[\\/]", "__", rel)
            shutil.copyfile(source, self.path(".history", f"{_stamp()}__{flat}"))

    def write_note(self, note: dict[str, Any]) -> str:
        """新增或覆寫。標題或分類改了就搬檔案。回傳新的相對路徑。"""
        rel = note.get("rel") or None
        title = str(note.get("title") or "").strip() or "未命名"
        category = str(note.get("category") or "").strip() or "未分類"
        tags = [str(tag) for tag in note.get("tags") or []]
        wanted = f"notes/{safe_name(category)}/{safe_name(title)}"
        target = rel
        if not rel or _NUMBERED_SUFFIX.sub("", rel) != wanted:
            target = f"{wanted}{NOTE_SUFFIX}"
            number = 2
            while self.path(target).exists() and target != rel:
                target = f"{wanted} ({number}){NOTE_SUFFIX}"
                number += 1
        if rel:
            self._backup(rel)
        meta = {"title": title, "tags": tags, "summary": str(note.get("summary") or ""), "updated": date_str()}
        self._write(self.resolve_note(target), format_note_file(meta, str(note.get("md") or "")))
        if rel and rel != target:
            self._remove_files(rel)
            self._retarget_reminders(rel, target)
            self._retarget_kb_link(rel, target)
        return target

    def _remove_files(self, rel: str) -> None:
        file = self.resolve_note(rel)
        file.unlink(missing_ok=True)
        try:
            file.parent.rmdir()  # 分類資料夾空了就一起拿掉；還有東西時會失敗，不用管
        except OSError:
            pass

    def relocate(self, rel: str, title: str | None = None, category: str | None = None) -> str:
        """改名或換分類：內容不動，只搬位置。"""
        note = self.read_note(rel)
        meta = note["meta"]
        return self.write_note({"rel": rel, "title": title or meta["title"], "category": category or meta["category"],
                                "tags": meta["tags"], "summary": meta["summary"], "md": note["md"]})

    def rename_category(self, old: str, new: Any) -> None:
        new = str(new or "").strip()
        if not new or new == old:
            return
        for note in [item for item in self.list_notes() if item["category"] == old]:
            self.relocate(note["rel"], category=new)

    def delete_note(self, rel: str) -> None:
        """刪除：搬到 .trash/，30 天內可以還原。"""
        note = self.read_note(rel)
        trash_id = _uid()
        entry = {"id": trash_id, "deletedAt": _now_iso(), "meta": note["meta"], "md": note["md"]}
        self._write_json(self.path(".trash", f"{trash_id}.json"), entry, indent=None)
        self._remove_files(rel)
        self.set_kb_link(rel, None)

    def list_trash(self) -> list[dict[str, Any]]:
        entries = []
        now = datetime.now(timezone.utc)
        for file in self.path(".trash").glob("*.json"):
            entry = self._read_json(file, None)
            if not isinstance(entry, dict):
                continue
            try:
                age = now - datetime.fromisoformat(entry["deletedAt"].replace("Z", "+00:00"))
            except (KeyError, ValueError, AttributeError):
                continue
            if age.days >= TRASH_KEEP_DAYS:
                file.unlink(missing_ok=True)
            else:
                entries.append({"id": entry["id"], "title": entry["meta"].get("title", ""), "category": entry["meta"].get("category", ""), "deletedAt": entry["deletedAt"]})
        return sorted(entries, key=lambda item: item["deletedAt"], reverse=True)

    def _trash_file(self, trash_id: Any) -> Path:
        if not _TRASH_ID.match(str(trash_id)):
            raise ValueError(f"不允許的項目：{trash_id}")
        return self.path(".trash", f"{trash_id}.json")

    def restore_trash(self, trash_id: str) -> str:
        entry = self._read_json(self._trash_file(trash_id), None)
        if not isinstance(entry, dict):
            raise ValueError("這個頁面已經不在「最近刪除」裡。")
        meta = entry["meta"]
        title = meta.get("title", "")
        number = 2
        while self.find_note(title):
            title = f"{meta.get('title', '')} ({number})"
            number += 1
        rel = self.write_note({"title": title, "category": meta.get("category"), "tags": meta.get("tags"), "summary": meta.get("summary"), "md": entry.get("md")})
        self._trash_file(trash_id).unlink(missing_ok=True)
        return rel

    def purge_trash(self, trash_id: str) -> None:
        self._trash_file(trash_id).unlink(missing_ok=True)

    def search(self, query: Any) -> list[dict[str, Any]]:
        query = str(query or "").strip().lower()
        if not query:
            return []
        found = []
        for note in self.list_notes():
            text = md_to_search_text(self.read_note(note["rel"])["md"])
            index = text.lower().find(query)
            if index < 0 and query not in note["title"].lower():
                continue
            found.append({**note, "snippet": "" if index < 0 else text[max(0, index - 24):index + 56], "count": text.lower().count(query)})
        return found

    # ---------- 整理：寫入、紀錄、復原 ----------

    def commit(self, items: list[dict[str, Any]], page_ids: list[str]) -> list[dict[str, str]]:
        """把整理結果寫進筆記，清掉整理過的隨手記頁面（原文留在 archive/），並記下復原需要的資料。"""
        ids = set(page_ids or [])
        pages = self.list_pages()
        done = [page for page in pages if page["id"] in ids]
        at = _now_iso()
        undo: dict[str, Any] = {"at": at, "pages": done, "notes": []}
        log = self._read_json(self.path("log.json"), [])
        saved = []
        for item in items:
            rel = item.get("rel") or None
            previous = None
            if rel and self.resolve_note(rel).exists():
                previous = self.resolve_note(rel).read_text(encoding="utf-8")
            new_rel = self.write_note(item)
            for reminder in item.get("reminders") or []:
                self.add_reminder({**reminder, "rel": new_rel}, batch=at)
            undo["notes"].append({"rel": new_rel, "prevRel": rel if previous is not None else None, "prev": previous})
            log.insert(0, {"at": at, "rel": new_rel, "title": item.get("title", ""), "digest": item.get("digest") or "", "isNew": previous is None})
            saved.append({"rel": new_rel, "title": item.get("title", "")})
        if done:
            archive = self.path("archive", f"{date_str()}.json")
            self._write_json(archive, self._read_json(archive, []) + [{**page, "organizedAt": at} for page in done])
        self._save_pages([page for page in pages if page["id"] not in ids])
        self.list_pages()
        self._write_json(self.path("log.json"), log[:LOG_KEEP])
        self._write_json(self.path("undo.json"), undo, indent=None)
        return saved

    def can_undo(self) -> bool:
        return self.path("undo.json").exists()

    def undo(self) -> bool:
        undo = self._read_json(self.path("undo.json"), None)
        if not isinstance(undo, dict):
            return False
        for note in undo["notes"]:
            self._backup(note["rel"])
            self._remove_files(note["rel"])
            if note["prev"] is not None:
                self._write(self.resolve_note(note["prevRel"]), note["prev"])
        self._save_pages(undo["pages"] + [page for page in self.list_pages() if _has_content(page)])
        self._save_reminders([item for item in self.list_reminders() if item.get("batch") != undo["at"]])
        log = [entry for entry in self._read_json(self.path("log.json"), []) if entry.get("at") != undo["at"]]
        self._write_json(self.path("log.json"), log)
        self.path("undo.json").unlink(missing_ok=True)
        return True

    def list_log(self) -> list[dict[str, Any]]:
        return self._read_json(self.path("log.json"), [])

    # ---------- 提醒 ----------

    def list_reminders(self) -> list[dict[str, Any]]:
        """每一筆：title 要做的事；due 提醒時間；alertAt 下一次要跳通知的時間（延後時會往後移）；
        shown 這次的通知跳過了沒；done 完成了沒；rel 相關的筆記；source 隨手記裡的原文。"""
        items = self._read_json(self.path("reminders.json"), [])
        items = [item for item in items if isinstance(item, dict) and parse_due(item.get("due"))] if isinstance(items, list) else []
        return sorted(items, key=lambda item: item["due"])

    def _save_reminders(self, items: list[dict[str, Any]]) -> None:
        self._write_json(self.path("reminders.json"), items)

    def add_reminder(self, data: dict[str, Any], batch: str | None = None) -> dict[str, Any]:
        title = re.sub(r"\s+", " ", str(data.get("title") or "")).strip()[:REMINDER_TITLE_MAX_CHARS]
        if not title:
            raise ValueError("提醒要有內容。")
        if not parse_due(data.get("due")):
            raise ValueError("提醒時間的格式不對，請寫成 2026-01-31 14:30 這樣。")
        due = str(data["due"])
        item = {"id": _uid(), "title": title, "due": due, "alertAt": due, "shown": False, "done": False,
                "rel": str(data.get("rel") or ""), "source": str(data.get("source") or ""), "created": _now_iso(), "batch": batch}
        self._save_reminders([*self.list_reminders(), item])
        return item

    def update_reminder(self, reminder_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        """可以改 title、due、done。改了時間就重新排通知。"""
        items = self.list_reminders()
        item = next((entry for entry in items if entry["id"] == reminder_id), None)
        if item is None:
            return None
        if "title" in changes:
            title = re.sub(r"\s+", " ", str(changes["title"] or "")).strip()[:REMINDER_TITLE_MAX_CHARS]
            if not title:
                raise ValueError("提醒要有內容。")
            item["title"] = title
        if "due" in changes and changes["due"] != item["due"]:
            if not parse_due(changes["due"]):
                raise ValueError("提醒時間的格式不對，請寫成 2026-01-31 14:30 這樣。")
            item.update(due=str(changes["due"]), alertAt=str(changes["due"]), shown=False)
        if "done" in changes:
            item["done"] = bool(changes["done"])
        self._save_reminders(items)
        return item

    def snooze_reminder(self, reminder_id: str, until: datetime) -> None:
        items = self.list_reminders()
        for item in items:
            if item["id"] == reminder_id:
                item.update(alertAt=until.strftime(DUE_FORMAT), shown=False, done=False)
        self._save_reminders(items)

    def delete_reminder(self, reminder_id: str) -> None:
        self._save_reminders([item for item in self.list_reminders() if item["id"] != reminder_id])

    def alerts(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """時間到了、還沒完成的提醒。"""
        stamp = (now or datetime.now()).strftime(DUE_FORMAT)
        return [item for item in self.list_reminders() if not item.get("done") and str(item.get("alertAt") or item["due"]) <= stamp]

    def mark_alerts_shown(self, ids: list[str]) -> None:
        items = self.list_reminders()
        for item in items:
            if item["id"] in ids:
                item["shown"] = True
        self._save_reminders(items)

    # ---------- 加入知識庫的紀錄 ----------

    def kb_links(self) -> dict[str, dict[str, Any]]:
        """筆記（rel）→ 它加入過哪個知識庫。內容的意義見 notes/kblink.py。"""
        links = self._read_json(self.path("kb-links.json"), {})
        return {str(rel): link for rel, link in links.items() if isinstance(link, dict)} if isinstance(links, dict) else {}

    def set_kb_link(self, rel: str, link: dict[str, Any] | None) -> None:
        links = self.kb_links()
        if link is None:
            if rel not in links:
                return
            del links[rel]
        else:
            links[rel] = link
        self._write_json(self.path("kb-links.json"), links)

    def _retarget_kb_link(self, old_rel: str, new_rel: str) -> None:
        """筆記改名或換分類：紀錄跟著走。知識庫裡的來源名稱不變，之後再加入是更新同一份，不會多出一份。"""
        link = self.kb_links().get(old_rel)
        if link is not None:
            self.set_kb_link(old_rel, None)
            self.set_kb_link(new_rel, link)

    def _retarget_reminders(self, old_rel: str, new_rel: str) -> None:
        items = self.list_reminders()
        if any(item.get("rel") == old_rel for item in items):
            for item in items:
                if item.get("rel") == old_rel:
                    item["rel"] = new_rel
            self._save_reminders(items)
