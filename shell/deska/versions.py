"""加入的檔案是不是知識庫裡某份來源的新版。

文件改版時檔名常常跟著變（Spec_V3.3_20261006 → Spec_V3.4_20270101）。知識庫靠檔名認來源，
檔名變了就會被當成全新的一份：整份重做，舊版的內容也還留著。
這裡只看檔名：把版本號與日期拿掉之後一樣、原本的檔名又不一樣，就當成「看起來是新版」，交給使用者決定要不要取代舊版。
不看內容、不問模型：結果可以預期，猜錯時使用者在加入的畫面就看得到。
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath

from . import converter

# 版本號：v3、V3.3、ver2、rev_1_5、version 2。前面不能緊接英數字（NT51932 的 51932 不是版本號）。
_VERSION = re.compile(r"(?<![a-z0-9])(?:version|ver|rev|v)[ ._-]?\d+(?:[._]\d+)*", re.IGNORECASE)
# 日期：20261006、2026-10-06、2026_10_06
_DATE = re.compile(r"(?<!\d)(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:0[1-9]|[12]\d|3[01])(?!\d)")
_SEPARATORS = re.compile(r"[\s_\-.()\[\]]+")
_MIN_KEY_CHARS = 4  # 拿掉版本與日期後剩太短的不比（v1.md、2026.md 這種）


def family(stem: str) -> str:
    """檔名（不含副檔名）拿掉版本號與日期之後剩下的部分。同一份文件的不同版本會得到一樣的結果。"""
    bare = _DATE.sub(" ", _VERSION.sub(" ", stem))
    return _SEPARATORS.sub("_", bare).strip("_").lower()


def raw_name(item: converter.Item) -> str:
    """這個檔案放進 raw/ 之後預期的名稱。轉檔的會變成 .md。"""
    rel = PurePosixPath(item.rel or item.source.name)
    return rel.with_suffix(".md").as_posix() if item.kind == "convert" else rel.as_posix()


def _key(name: str) -> tuple[str, str]:
    path = PurePosixPath(name)
    return path.parent.as_posix(), family(path.stem)


def newer_versions(items: list[converter.Item], known: list[str]) -> list[dict[str, str]]:
    """items 裡哪些看起來是知識庫現有來源的新版。known 是現有來源在 raw/ 裡的相對路徑。

    回傳 [{"path": 檔案的完整路徑, "name": 放進 raw/ 的名稱, "old": 現有來源的名稱}]。
    同一份現有來源只配一個新檔；這次也一起加入的現有來源（檔名完全一樣）不算。
    """
    incoming = {raw_name(item): item for item in items if item.kind in ("text", "convert")}
    by_key: dict[tuple[str, str], list[str]] = {}
    for name in known:
        if name not in incoming:
            by_key.setdefault(_key(name), []).append(name)
    found, taken = [], set()
    for name, item in incoming.items():
        if name in known:
            continue
        key = _key(name)
        if len(key[1]) < _MIN_KEY_CHARS:
            continue
        olds = [old for old in by_key.get(key, []) if old not in taken and PurePosixPath(old).suffix.lower() == PurePosixPath(name).suffix.lower()]
        if len(olds) != 1:
            continue  # 沒有，或有好幾份都像：不猜
        taken.add(olds[0])
        found.append({"path": str(item.source), "name": name, "old": olds[0]})
    return found
