"""AI 整理流程。

整理只看這一次的隨手記，不看筆記本裡現有的頁面，所以花的時間只跟這次寫了多少有關：
  - 內文（_ask）：把隨手記整理成筆記內文。輸出 Markdown。
  - 名稱與提醒（describe）：替這份筆記取名稱、寫一句摘要，找出有明確日期的日程與待辦。輸出 JSON。
  兩個請求同時送出。
放到哪裡（place）不經過模型：存成新頁面，或原樣接在使用者選的現有頁面最後。要和舊內容融合、搬動、重新分類，是筆記助理的事。
另外有重新整理（refine）：把一份已經存檔的筆記交給模型再整理一次。
模型不一定可靠，所以程式端另外把關：圖片不可漏、重新整理時舊筆記不可縮水。
提醒只是建議：模型列出來的要等使用者在預覽時確認才會加入，這裡不寫入任何東西。

筆記與隨手記都是 Markdown。送給模型之前，圖片的寫法 ![…](…) 會先換成一行 [圖片: 檔名]（模型照抄這種記號比較不會出錯），
模型回來之後再換回原本的寫法，所以圖片的說明與大小不會被模型改掉。

要調整 AI 的行為，改這個檔案裡的提示詞。
"""
from __future__ import annotations

import base64
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Callable

from . import modelclient
from .htmlmd import html_to_markdown, looks_like_html
from .modelclient import ModelError
from ..settings import NOTE_LEVEL_CUSTOM as LEVEL_CUSTOM, NOTE_LEVEL_DEFAULT as LEVEL_DEFAULT, ModelSettings as Settings
from .store import DUE_FORMAT, IMAGE_MARK, IMAGE_MD, Store, date_str, image_md, md_to_text

SHRINK_RATIO = 0.7  # 重新整理的結果比原本短這麼多，就當成模型漏了內容
MAX_IMAGES_PER_REQUEST = 12
MAX_TAGS_PER_GROUP = 6
UNFILED = "未分類"  # 使用者還沒選主題的新頁面先放這裡
FALLBACK_TITLE_CHARS = 24
ERROR_PREVIEW_CHARS = 160
DEFAULT_REMINDER_TIME = "09:00"  # 原文只有日期、沒寫時間時用這個時間提醒
MAX_REMINDERS_PER_GROUP = 20
REMINDER_MAX_YEARS_AHEAD = 5  # 日期離現在太遠多半是模型算錯
LEVEL_KEEPS_EVERYTHING = 2  # 整理程度在這以下（含）不該刪內容，重新整理時要檢查有沒有縮水
WEEKDAYS = "一二三四五六日"

LEVEL_RULES = {
    1: "【整理程度：只排版歸類】使用者寫的每一個字都必須原樣保留：不改寫、不修錯字、不刪減、不增加任何內容。你只能決定每句話放在哪個小節、用哪種寫法呈現，以及替小節取標題。",
    2: "【整理程度：修正語句】可以修正錯字、標點與不通順的句子，補上省略的主詞讓句子完整。不可刪減資訊、不可濃縮、不可加入原文沒有的資訊。",
    3: "【整理程度：濃縮改寫】可以合併重複內容、精簡語句、重新組織段落。所有事實（數字、名稱、指令、路徑、日期、人名）必須保留。可以用結論的重點框標出重點，但只能是原文已經有的結論。不可加入原文沒有的資訊或建議。",
    4: "【整理程度：可自行補充】可以濃縮改寫（所有事實必須保留），另外可以補充你確定的相關背景或說明。你補充的內容必須全部放在「> **AI 補充**」開頭的引用區塊裡，不可混進其他段落。",
}

DESCRIBE_SYSTEM = """使用者工作時在便利貼上隨手記東西。你要替這些內容取一個筆記頁面的名稱，並找出裡面有明確日期的日程與待辦。

規則：
1. title 是這份筆記的名稱：它在講的專案、系統、工具、議題或會議，簡短具體。不要用日期當名稱。
2. summary 用一句話寫這份筆記在講什麼。只描述事實。
3. tags 是幾個關鍵詞，沒有就給空陣列。
4. reminders 列出原文裡「有明確日期」的日程、會議、截止日與待辦：
   - date 寫成 YYYY-MM-DD。「明天」「下週三」「月底」這類相對日期，依該頁的記錄日期換算。
   - time 是 24 小時制的 HH:MM；原文沒寫幾點就填空字串，不要自己猜。
   - title 用一句話寫要做什麼或是什麼事；text 是對應的原文片段。
   - 沒有明確日期的事（例如「有空再看」「之後要問」「盡快」）不要列。已經發生過的事不要列。
   - 沒有就給空陣列。不確定就不要列。
5. 使用繁體中文，專有名詞維持原樣。

只輸出 JSON，不要任何其他文字：
{"title":"頁面名稱","summary":"…","tags":["標籤"],"reminders":[{"title":"要做的事","date":"YYYY-MM-DD","time":"HH:MM 或空字串","text":"原文片段"}]}"""

MERGE_SYSTEM = """你是筆記整理員，負責把使用者的隨手記整理成筆記。你不是顧問，不要給建議。

輸出格式：
- 只輸出筆記內文，用 Markdown 寫。不要開場白、結語、說明，不要用 ``` 把整份內容包起來，不要寫 HTML 標籤。
- 用 ## 分小節，小節底下還要再分才用 ###。不要輸出 # 一級標題。
- 可以用的寫法：段落、- 項目清單、1. 編號清單、- [ ] 待辦（已完成寫 - [x]）、| 表格 |、`行內程式碼`、``` 程式碼區塊、**粗體**、==畫重點==、[文字](網址)。
- 重點框寫成引用區塊，第一行是粗體的標籤，空一行後接內容。標籤只有三種：> **提示**、> **注意**、> **結論**。例如：
  > **注意**
  >
  > 連線前要先開 VPN。
- 指令、路徑、程式碼用 ` 或 ``` 包起來。成對的資料用表格。

內容規則：
- 數字、名稱、指令、路徑、網址、程式碼、錯誤訊息必須原樣保留。
- 圖片：單獨一行的 [圖片: 檔名] 代表那個位置有一張圖片。每一個都要原樣保留、單獨一行，放在它原本旁邊的內容附近。不可修改檔名，不可刪除，不可自己新增。
- ==文字== 是使用者畫的重點，保留 == 記號。
- 看不懂或無法判斷意思的內容，原文照抄放到最後的「## 未整理」小節，不要猜。
- 使用原文的語言，專有名詞維持原樣。"""

_FENCE = re.compile(r"^```([A-Za-z]*)[ \t]*\n(.*)\n```\s*$", re.DOTALL)
_FENCE_LINE = re.compile(r"^\s*```", re.MULTILINE)
_H1 = re.compile(r"^#\s+.*\n+")
_H2 = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_IMAGE_MARK = re.compile(r"\\?\[圖片[:：] ?([\w.-]+)\\?\]")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_IMAGE_TYPES = {"jpg": "jpeg"}

Progress = Callable[[dict[str, Any]], None]


def strip_fence(text: str) -> str:
    """模型有時會用 ``` 把整份輸出包起來。只在確定是外包裝時才拆：標了 markdown，或裡面沒有別的程式碼區塊。"""
    text = text.strip()
    match = _FENCE.match(text)
    if not match:
        return text
    label, inner = match.group(1).lower(), match.group(2)
    if label in ("markdown", "md") or (not label and not _FENCE_LINE.search(inner)):
        return inner.strip()
    return text


def parse_json(text: str) -> dict[str, Any]:
    text = modelclient.strip_think(text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ModelError(f"AI 沒有回傳可用的結果，請再試一次。原始回應：{text[:ERROR_PREVIEW_CHARS]}")
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as err:
        raise ModelError("AI 回傳的格式有誤，請再試一次。") from err
    return data if isinstance(data, dict) else {}


def to_markers(markdown: str) -> tuple[str, dict[str, str]]:
    """圖片的 Markdown 寫法換成記號。回傳換好的文字，以及每張圖原本的寫法（之後換回來用）。"""
    originals: dict[str, str] = {}

    def swap(match: re.Match[str]) -> str:
        originals.setdefault(match.group(2), match.group(0))
        return IMAGE_MARK.format(match.group(2))

    return IMAGE_MD.sub(swap, markdown or ""), originals


def from_markers(text: str, originals: dict[str, str], allowed: set[str] | None = None) -> str:
    """記號換回圖片的 Markdown 寫法。allowed 有給時，不在裡面的記號直接拿掉（模型自己編的檔名）。"""
    def swap(match: re.Match[str]) -> str:
        name = match.group(1)
        if allowed is not None and name not in allowed:
            return ""
        return originals.get(name) or image_md(name)

    return _IMAGE_MARK.sub(swap, text)


def _has_image(text: str, name: str) -> bool:
    return IMAGE_MARK.format(name) in text or f"assets/{name}" in text


def _norm(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strings(value: Any) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _local_date(iso: Any) -> str:
    """頁面的更新時間（UTC）換成使用者電腦上的日期。"""
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return date_str()


def _day_label(day: str) -> str:
    return f"{day}（星期{WEEKDAYS[datetime.strptime(day, '%Y-%m-%d').weekday()]}）"


def parse_reminders(raw: Any, now: datetime | None = None) -> list[dict[str, Any]]:
    """把模型列出的提醒整理成固定格式；日期讀不懂或離譜的直接丟掉。
    回傳的每一筆：title、due（當地時間）、source（原文）、timeGuessed（原文沒寫時間，用了預設時間）、past（時間已經過了）。"""
    now = now or datetime.now()
    found: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
        time_text = str(item.get("time") or "").strip()
        clock = _TIME.match(time_text)
        try:
            day = datetime.strptime(str(item.get("date") or "").strip(), "%Y-%m-%d")
        except ValueError:
            continue
        if not title or abs((day - now).days) > 366 * REMINDER_MAX_YEARS_AHEAD:
            continue
        hour, minute = (int(clock.group(1)), int(clock.group(2))) if clock else map(int, DEFAULT_REMINDER_TIME.split(":"))
        due = day.replace(hour=hour, minute=minute)
        # 只有日期的事項，當天都還算數；有寫時間的，過了就是過了。
        past = due < now if clock else due.date() < now.date()
        found.append({"title": title, "due": due.strftime(DUE_FORMAT), "source": str(item.get("text") or "").strip(),
                      "timeGuessed": not clock, "past": past})
    unique = {(item["title"], item["due"]): item for item in found}
    return list(unique.values())[:MAX_REMINDERS_PER_GROUP]


def _section(body: str, title: str) -> str:
    """接到現有頁面最後的那一段。開頭不是小節標題就補一個，免得新內容看起來屬於那一頁原本的最後一節。"""
    body = body.strip()
    return body if body.startswith("## ") else f"## {title}\n\n{body}"


class Organizer:
    def __init__(self, store: Store, settings: Settings, chat: Callable[..., str] = modelclient.chat) -> None:
        self.store = store
        self.settings = settings
        self._chat = chat  # 測試時可以換成假的
        self.on_activity: modelclient.Activity | None = None  # 模型有動靜時呼叫（見 modelclient.Activity）
        self.cancel: modelclient.Cancel | None = None           # 使用者可以中途取消

    def chat(self, system: str, text: str, images: list[str] | None = None) -> str:
        content: Any = text
        if self.settings.supports_images and images:
            content = [{"type": "text", "text": text}]
            for name in images[:MAX_IMAGES_PER_REQUEST]:
                file = self.store.asset_path(name)
                if not file.exists():
                    continue
                kind = file.suffix.lstrip(".").lower()
                data = base64.b64encode(file.read_bytes()).decode("ascii")
                content.append({"type": "image_url", "image_url": {"url": f"data:image/{_IMAGE_TYPES.get(kind, kind)};base64,{data}"}})
        extra: dict[str, Any] = {"on_activity": self.on_activity} if self.on_activity else {}
        if self.cancel:
            extra["cancel"] = self.cancel
        return self._chat(self.settings, [{"role": "system", "content": system}, {"role": "user", "content": content}], **extra)

    def describe(self, pages: list[dict[str, Any]], texts: dict[str, str]) -> dict[str, Any]:
        """替這次的內容取頁面名稱、寫摘要，並找出要提醒的日程。只看這次的隨手記。"""
        blocks = [f"（記錄日期：{_day_label(_local_date(page.get('updated')))}）\n{_IMAGE_MARK.sub('', texts[page['id']]).strip()}" for page in pages]
        task = f"今天是 {_day_label(date_str())}。\n\n# 隨手記\n\n" + "\n\n=====\n\n".join(blocks)
        data = parse_json(self.chat(DESCRIBE_SYSTEM, task))
        first_line = md_to_text(_IMAGE_MARK.sub("", "\n".join(texts.values())).strip().split("\n")[0])
        return {
            "title": str(data.get("title") or "").strip() or (first_line or "未命名")[:FALLBACK_TITLE_CHARS],
            "summary": str(data.get("summary") or "").strip(),
            "tags": _strings(data.get("tags"))[:MAX_TAGS_PER_GROUP],
            "reminders": parse_reminders(data.get("reminders")),
        }

    def _ask(self, rule_level: int, custom: str, task: str, images: list[str]) -> str:
        """問模型並把回覆整理成乾淨的 Markdown 內文（圖片還是記號）。"""
        rule = f"【使用者指定的整理方式】\n{custom.strip()}" if rule_level == LEVEL_CUSTOM and custom.strip() else LEVEL_RULES.get(rule_level, LEVEL_RULES[LEVEL_DEFAULT])
        out = strip_fence(modelclient.strip_think(self.chat(f"{MERGE_SYSTEM}\n\n{rule}", task, images)))
        if looks_like_html(out):
            out = html_to_markdown(out)  # 模型沒照規定、回了 HTML
        return _H1.sub("", out.strip() + "\n", count=1).strip()

    def _free_title(self, title: str) -> str:
        """新頁面的名稱不能和現有頁面一樣：一樣的話存檔時會蓋到那一頁。"""
        candidate, number = title, 2
        while self.store.find_note(candidate):
            candidate = f"{title}（{number}）"
            number += 1
        return candidate

    def write(self, group: dict[str, Any], level: int = LEVEL_DEFAULT, custom: str = "") -> str:
        """請模型把這一組隨手記整理成筆記內文（圖片已換回原本的寫法）。"""
        images = list(group["images"])
        task = f"把下面的隨手記整理成筆記內文。\n\n# 隨手記\n{group['source']}"
        out = self._ask(level, custom, task, images)
        if not md_to_text(out) and not any(_has_image(out, name) for name in images):
            raise ModelError("AI 沒有回傳整理後的內容。請再試一次。")
        # 模型自己編的圖片先拿掉並收尾，再補上它漏掉的：順序反過來的話，中間會多出空行
        lost = [IMAGE_MARK.format(name) for name in images if not _has_image(out, name)]
        kept = from_markers(out, group["originals"], set(images)).strip()
        return "\n\n".join(part for part in [kept, from_markers("\n\n".join(lost), group["originals"], set(images))] if part)

    def place(self, group: dict[str, Any], body: str) -> dict[str, Any]:
        """整理好的內文要放到哪裡，回傳預覽用的結果（還沒寫入磁碟）。不經過模型。

        group["into"] 是使用者選的現有頁面：內文原樣接在那一頁的最後。沒選就是存成新頁面。"""
        home = self.store.find_note(group["into"]) if group.get("into") else None
        base = {"digest": group["summary"], "fallback": False, "reminders": [dict(item) for item in group.get("reminders") or [] if isinstance(item, dict)],
                "group": {**group, "body": body}}
        if home:
            old_md = self.store.read_note(home["rel"])["md"]
            return {**base, "rel": home["rel"], "title": home["title"], "category": home["category"], "tags": home["tags"], "summary": home["summary"],
                    "isNew": False, "md": f"{old_md.rstrip()}\n\n{_section(body, group['title'])}".strip(), "oldMd": old_md}
        return {**base, "rel": None, "title": group["title"], "category": group["category"], "tags": group["tags"], "summary": group["summary"],
                "isNew": True, "md": body, "oldMd": ""}

    def merge(self, group: dict[str, Any], level: int = LEVEL_DEFAULT, custom: str = "") -> dict[str, Any]:
        """換一種整理方式：同一組隨手記請模型再整理一次，放回使用者選的地方。"""
        return self.place(group, self.write(group, level, custom))

    def refine(self, note: dict[str, Any], level: int = LEVEL_DEFAULT, custom: str = "") -> dict[str, Any]:
        """把一份已經存檔的筆記（store.read_note 的結果）重新整理一次，回傳預覽用的結果（還沒寫入磁碟）。"""
        meta = note["meta"]
        old_md = note["md"]
        if not md_to_text(old_md) and not IMAGE_MD.search(old_md):
            raise ModelError("這份筆記還沒有內容，沒有東西可以整理。")
        marked, originals = to_markers(old_md)
        task = (f"下面是主題「{meta['title']}」目前的筆記，使用者可能自己加了一些還沒整理的內容。"
                f"依整理程度的規定把整份筆記重新整理一次，輸出整理後的完整筆記內文。\n\n# 目前的筆記\n{marked}")
        out = self._ask(level, custom, task, list(originals))
        fallback = False
        shrunk = level <= LEVEL_KEEPS_EVERYTHING and len(md_to_text(out)) < len(md_to_text(old_md)) * SHRINK_RATIO
        if not md_to_text(out) or shrunk:
            out, fallback = marked, True  # 模型疑似漏掉內容：不採用
        lost = [IMAGE_MARK.format(name) for name in originals if not _has_image(out, name)]
        md = from_markers("\n\n".join([out, *lost]), originals, set(originals)).strip()
        return {"rel": note["rel"], "title": meta["title"], "category": meta["category"], "tags": meta["tags"], "summary": meta["summary"],
                "digest": "重新整理整個頁面", "isNew": False, "md": md, "oldMd": old_md, "fallback": fallback, "reminders": [], "group": None, "refine": True}

    def run(self, pages: list[dict[str, Any]], level: int = LEVEL_DEFAULT, custom: str = "", on_progress: Progress | None = None,
            target: dict[str, str] | None = None) -> dict[str, Any]:
        """把選的隨手記整理成一份。target 是使用者開始前就指定的去處：title 是頁面（接在那一頁最後；沒有這一頁就用這個名稱開新頁面），
        category 是主題（新頁面放在這個主題）。沒指定就是「未分類」的新頁面，使用者在預覽時再決定。"""
        progress = on_progress or (lambda _payload: None)
        pages = [page for page in pages if page["md"].strip()]
        if not pages:
            raise ModelError("沒有可以整理的內容。先在隨手記寫點東西。")
        progress({"message": f"正在整理 {len(pages)} 頁隨手記"})
        texts: dict[str, str] = {}
        originals: dict[str, str] = {}
        for page in pages:
            texts[page["id"]], found = to_markers(page["md"])
            originals = {**found, **originals}
        images = list(dict.fromkeys(name for page in pages for name in page["images"]))
        source = "\n\n".join(text.strip() for text in texts.values())
        extra = [IMAGE_MARK.format(name) for name in images if not _has_image(source, name)]
        group: dict[str, Any] = {"source": "\n\n".join([source, *extra]), "images": images,
                                 "originals": {name: originals[name] for name in images if name in originals}}
        # 兩個請求互不相干，同時送：等的時間是比較久的那一個（內文），不是兩個加起來
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="deska-note-organize") as pool:
            writing = pool.submit(self.write, group, level, custom)
            describing = pool.submit(self.describe, pages, texts)
            for done in as_completed([writing, describing]):
                if done.exception() is not None:
                    if self.cancel is not None:
                        self.cancel.stop()   # 一個失敗了，另一個不用等它跑完
                    raise done.exception()
            body, about = writing.result(), describing.result()
        want_title = str((target or {}).get("title") or "").strip()
        want_category = str((target or {}).get("category") or "").strip()
        home = self.store.find_note(want_title) if want_title else None
        group.update(about, title=want_title if want_title and not home else self._free_title(about["title"]),
                     category=want_category or UNFILED, into=home["title"] if home else "")
        return {"results": [self.place(group, body)], "pageIds": [page["id"] for page in pages]}
