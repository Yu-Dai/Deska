"""把筆記加入知識庫。

筆記本身不動：加入時另外產生一份給知識庫用的 Markdown（標題當第一行、圖片放在旁邊的資料夾），
交給「加入我的知識庫」的流程去整理，照樣停在「等你確認」。

每份筆記記一筆紀錄（筆記資料夾的 kb-links.json）：
  kb、title   加入到哪個知識庫（資料夾路徑與顯示名稱）
  source      在知識庫裡的來源名稱（raw/ 底下的相對路徑）。第一次加入時依分類與主題決定，之後不變：
              筆記改名或換分類後再加入，更新的還是同一份來源，知識庫裡不會多出一份舊的
  hash        已經進知識庫的那一版內容
  pending     送出去、還沒有結果的那一次：{"job": 工作編號, "hash": 那一版內容}
"""
from __future__ import annotations

import hashlib
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from .store import IMAGE_MD, Store, safe_name

SOURCE_FOLDER = "筆記"     # 知識庫 raw/ 底下放筆記的資料夾
IMAGE_FOLDER = "images"    # 匯出時圖片放在 .md 旁邊的這個資料夾；知識庫整理時會搬到它的 assets/
EXPORT_KEEP_SECONDS = 7 * 24 * 3600

STATUS_NONE = "none"        # 沒加入過
STATUS_QUEUED = "queued"    # 送出去了，整理中或等確認
STATUS_ADDED = "added"      # 知識庫裡的是最新的
STATUS_CHANGED = "changed"  # 加入之後筆記又改過

# 工作的結果（ingest 的狀態名稱）：內容進了知識庫／放棄了。其他狀態代表還沒有結果。
_JOB_DONE = ("merged", "unchanged")
_JOB_DROPPED = ("discarded",)


def export_text(note: dict[str, Any]) -> str:
    """給知識庫的內容：主題當標題，圖片改成指向旁邊的資料夾。圖片的說明用使用者寫的那一句（沒有就空白）。"""
    def image(match: Any) -> str:
        return f"![{match.group(3) or ''}]({IMAGE_FOLDER}/{match.group(2)})"

    return f"# {note['meta']['title']}\n\n{IMAGE_MD.sub(image, note['md']).strip()}\n"


def content_hash(note: dict[str, Any]) -> str:
    return hashlib.sha256(export_text(note).encode("utf-8")).hexdigest()


def source_name(note: dict[str, Any]) -> str:
    return f"{SOURCE_FOLDER}/{safe_name(note['meta']['category'])}/{safe_name(note['meta']['title'])}.md"


def status(store: Store, rel: str, link: dict[str, Any] | None) -> str:
    if not link:
        return STATUS_NONE
    if link.get("pending"):
        return STATUS_QUEUED
    if not link.get("hash"):
        return STATUS_NONE
    try:
        return STATUS_ADDED if content_hash(store.read_note(rel)) == link["hash"] else STATUS_CHANGED
    except (OSError, ValueError):
        return STATUS_NONE


def statuses(store: Store) -> dict[str, dict[str, str]]:
    """每份加入過（或正在加入）的筆記的狀態。沒加入過的不列。"""
    found = {}
    for rel, link in store.kb_links().items():
        state = status(store, rel, link)
        if state != STATUS_NONE:
            found[rel] = {"status": state, "kb": str(link.get("kb") or ""), "title": str(link.get("title") or "")}
    return found


def export(store: Store, rels: list[str], out_root: Path) -> tuple[Path, dict[str, dict[str, Any]]]:
    """把這幾份筆記寫成給知識庫的檔案。回傳要交給入庫流程的資料夾，以及每份筆記這次的來源名稱與內容版本。"""
    _sweep(out_root)
    folder = out_root / f"{time.strftime('%Y%m%d-%H%M%S')}-{hashlib.sha256(''.join(rels).encode('utf-8')).hexdigest()[:6]}" / SOURCE_FOLDER
    links = store.kb_links()
    sent: dict[str, dict[str, Any]] = {}
    for rel in rels:
        note = store.read_note(rel)
        if not note["md"].strip():
            raise ValueError(f"「{note['meta']['title']}」還沒有內容，沒有東西可以加入。")
        source = str((links.get(rel) or {}).get("source") or source_name(note))
        target = folder.parent / source
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(export_text(note), encoding="utf-8")
        for match in IMAGE_MD.finditer(note["md"]):
            image = store.asset_path(match.group(2))
            if image.is_file():
                (target.parent / IMAGE_FOLDER).mkdir(exist_ok=True)
                shutil.copyfile(image, target.parent / IMAGE_FOLDER / image.name)
        sent[rel] = {"source": source, "hash": content_hash(note)}
    return folder, sent


def _sweep(out_root: Path) -> None:
    """清掉很久以前匯出的暫存檔。入庫流程一開始就會把檔案複製到它自己的工作區，這裡留幾天是給排隊或停下來的工作用。"""
    if not out_root.is_dir():
        return
    for item in out_root.iterdir():
        try:
            if time.time() - item.stat().st_mtime > EXPORT_KEEP_SECONDS:
                shutil.rmtree(item, ignore_errors=True)
        except OSError:
            continue


def mark_sent(store: Store, sent: dict[str, dict[str, Any]], kb: str, title: str, job: str) -> None:
    links = store.kb_links()
    for rel, item in sent.items():
        previous = links.get(rel) or {}
        # 換了知識庫：之前那一版是進了別的知識庫，在新的這個裡面等於沒加入過。
        kept = previous.get("hash", "") if previous.get("kb") == kb else ""
        store.set_kb_link(rel, {"kb": kb, "title": title, "source": item["source"], "hash": kept, "pending": {"job": job, "hash": item["hash"]}})


def settle(store: Store, job_state: Callable[[str], str | None]) -> bool:
    """看送出去的工作有沒有結果了，有就更新紀錄。job_state 回傳工作目前的狀態，找不到這筆工作時回傳 None。
    有任何紀錄變動時回傳 True。"""
    changed = False
    for rel, link in store.kb_links().items():
        pending = link.get("pending")
        if not isinstance(pending, dict):
            continue
        state = job_state(str(pending.get("job") or ""))
        if state in _JOB_DONE:
            link = {**link, "hash": pending.get("hash", "")}
        elif state is not None and state not in _JOB_DROPPED:
            continue  # 還在整理，或等使用者確認
        link = {key: value for key, value in link.items() if key != "pending"}
        # 放棄了，而且之前也沒加入過：整筆紀錄拿掉。
        store.set_kb_link(rel, link if link.get("hash") else None)
        changed = True
    return changed
