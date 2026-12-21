"""AI 整理流程。

兩階段，讓中小型模型也穩定：
  1. 分派（route）：隨手記的內容各自歸到哪個主題，一頁可以拆成多個主題；順便找出有明確日期的日程與待辦（提醒）。輸出 JSON。
  2. 合併（merge）：逐主題把新內容併入現有筆記。輸出 Markdown。
另外有重新整理（refine）：把一份已經存檔的筆記交給模型再整理一次。
模型不一定可靠，所以程式端另外把關：原文不可漏、圖片不可漏、舊筆記不可縮水。
提醒只是建議：模型列出來的要等使用者在預覽時確認才會加入，這裡不寫入任何東西。

筆記與隨手記都是 Markdown。送給模型之前，圖片的寫法 ![…](…) 會先換成一行 [圖片: 檔名]（模型照抄這種記號比較不會出錯），
模型回來之後再換回原本的寫法，所以圖片的說明與大小不會被模型改掉。

要調整 AI 的行為，改這個檔案裡的提示詞。
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime
from typing import Any, Callable

from . import modelclient
from .htmlmd import html_to_markdown, looks_like_html
from .modelclient import ModelError
from ..settings import NOTE_LEVEL_CUSTOM as LEVEL_CUSTOM, NOTE_LEVEL_DEFAULT as LEVEL_DEFAULT, ModelSettings as Settings
from .store import DUE_FORMAT, IMAGE_MARK, IMAGE_MD, Store, date_str, image_md, md_to_text

# 現有筆記超過這個字數就不讓模型重寫，只附加新段落。有填 context length 或 max output tokens 時會再依它們縮小。
REWRITE_LIMIT_CHARS = 8000
REWRITE_CONTEXT_SHARE = 0.3  # 現有筆記最多佔 context length 的比例（一個字約當一個 token 估算）
REWRITE_OUTPUT_SHARE = 0.6  # 合併後整份筆記要從輸出吐回來，最多佔 max output tokens 的比例
SHRINK_RATIO = 0.7  # 合併結果比舊筆記短這麼多，就當成模型漏了內容
MAX_IMAGES_PER_REQUEST = 12
MAX_TAGS_PER_GROUP = 6
MAX_TAGS_PER_NOTE = 8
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

ROUTE_SYSTEM = """你是筆記歸檔助手。使用者工作時在便利貼上隨手記東西，你要判斷每一頁的內容該歸到哪個「主題筆記」。

規則：
1. 優先歸入「現有主題」：existing 填那個主題的編號（數字），title 與 category 可以留空，不要抄它的名稱。確實無關才建立新主題：existing 填 null，title 與 category 自己取。
2. 主題是一個專案、系統、工具、議題或會議系列。不要用日期當主題。
3. 一頁通常是一個主題。只有當一頁明顯寫了互不相干的事，才把它拆到不同主題。
4. 不同頁寫的是同一件事，就歸到同一個主題。
5. text 必須是從原文逐字複製的片段，不可改寫。每一頁的每一行都要出現在某個主題裡。
6. category 盡量沿用現有分類，分類數量保持精簡。
7. summary 是這份主題筆記在講什麼的一句話；digest 是這次新增了什麼的一句話。只描述事實。
8. 原文裡單獨一行的 [圖片: 檔名] 代表那個位置有一張圖片。複製原文時連這一行一起複製，圖片要跟著它旁邊的文字歸到同一個主題；images 列出這個主題用到的圖片檔名。
9. reminders 列出原文裡「有明確日期」的日程、會議、截止日與待辦：
   - date 寫成 YYYY-MM-DD。「明天」「下週三」「月底」這類相對日期，依該頁的記錄日期換算。
   - time 是 24 小時制的 HH:MM；原文沒寫幾點就填空字串，不要自己猜。
   - title 用一句話寫要做什麼或是什麼事；text 是對應的原文片段。
   - 沒有明確日期的事（例如「有空再看」「之後要問」「盡快」）不要列。已經發生過的事不要列。
   - 沒有就給空陣列。不確定就不要列。
10. 使用繁體中文。

只輸出 JSON，不要任何其他文字：
{"groups":[{"existing":現有主題的編號或 null,"title":"主題名稱","category":"分類","tags":["標籤"],"summary":"…","digest":"…","items":[{"page":"頁面 id","text":"原文片段"}],"images":["圖片檔名"],"reminders":[{"title":"要做的事","date":"YYYY-MM-DD","time":"HH:MM","text":"原文片段"}]}]}"""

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


def rewrite_limit(settings: Settings) -> int:
    """現有筆記多長以內才交給模型重寫整份。"""
    limit = REWRITE_LIMIT_CHARS
    if settings.context_length:
        limit = min(limit, int(settings.context_length * REWRITE_CONTEXT_SHARE))
    if settings.max_output_tokens:
        limit = min(limit, int(settings.max_output_tokens * REWRITE_OUTPUT_SHARE))
    return limit


def _fold(groups: list[dict[str, Any]], title: str, category: str) -> dict[str, Any]:
    """好幾組併成一組：使用者指定全部歸到同一頁時用。"""
    return {
        "title": title,
        "category": category,
        "tags": list(dict.fromkeys(tag for group in groups for tag in group["tags"]))[:MAX_TAGS_PER_GROUP],
        "summary": next((group["summary"] for group in groups if group["summary"]), ""),
        "digest": "；".join(dict.fromkeys(group["digest"] for group in groups if group["digest"])),
        "items": [item for group in groups for item in group["items"]],
        "images": list(dict.fromkeys(name for group in groups for name in group["images"])),
        "reminders": [item for group in groups for item in group["reminders"]],
        "originals": {name: mark for group in groups for name, mark in (group.get("originals") or {}).items()},
    }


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

    def route(self, pages: list[dict[str, Any]], notes: list[dict[str, Any]], wish: str = "") -> list[dict[str, Any]]:
        """頁面 → 主題群組（每個群組帶著要併入的原文與圖片）。"""
        # 現有主題用編號讓模型選，不讓它抄名稱：名稱裡有括號或符號時，抄錯一個字就會被當成新主題。
        existing = "\n".join(f"{number}. 分類「{note['category']}」的主題「{note['title']}」：{note['summary']}"
                             for number, note in enumerate(notes, 1)) or "（目前沒有任何主題）"
        blocks = []
        texts: dict[str, str] = {}
        originals: dict[str, str] = {}
        for page in pages:
            texts[page["id"]], found = to_markers(page["md"])
            originals = {**found, **originals}
            block = f"[頁面 id: {page['id']}]（記錄日期：{_day_label(_local_date(page.get('updated')))}）\n{texts[page['id']].strip()}"
            if page["images"]:
                block += f"\n這一頁的圖片檔名：{'、'.join(page['images'])}"
            blocks.append(block)
        all_images = [name for page in pages for name in page["images"]]
        task = f"今天是 {_day_label(date_str())}。\n\n# 現有主題\n{existing}\n\n# 便利貼頁面\n\n" + "\n\n=====\n\n".join(blocks)
        if wish:
            task += f"\n\n# 使用者的指定\n{wish}"
        data = parse_json(self.chat(ROUTE_SYSTEM, task, all_images))

        page_ids = {page["id"] for page in pages}
        groups: list[dict[str, Any]] = []
        used_images: set[str] = set()
        for raw in data.get("groups") if isinstance(data.get("groups"), list) else []:
            if not isinstance(raw, dict):
                continue
            items = []
            for item in raw.get("items") if isinstance(raw.get("items"), list) else []:
                if isinstance(item, dict) and str(item.get("page")) in page_ids and str(item.get("text") or "").strip():
                    items.append({"page": str(item["page"]), "text": str(item["text"]).strip()})
            # 圖片跟著原文裡的記號走；模型另外列在 images 的也算。
            marked = [name for item in items for name in _IMAGE_MARK.findall(item["text"])]
            images = [name for name in [*marked, *_strings(raw.get("images"))] if name in all_images and name not in used_images]
            images = list(dict.fromkeys(images))
            if not items and not images:
                continue
            number = raw.get("existing")
            if isinstance(number, str) and number.strip().isdigit():
                number = int(number)
            if isinstance(number, bool) or not isinstance(number, int):
                number = None
            if number is not None and not 1 <= number <= len(notes):
                raise ModelError(f"AI 把內容歸到編號 {number} 的主題，但現有的主題只有 {len(notes)} 個。請再試一次。")
            home = notes[number - 1] if number is not None else None
            title = home["title"] if home else str(raw.get("title") or "").strip()
            if not title:
                continue
            used_images.update(images)
            groups.append({
                "title": title,
                "category": home["category"] if home else str(raw.get("category") or "未分類").strip(),
                "tags": _strings(raw.get("tags"))[:MAX_TAGS_PER_GROUP],
                "summary": str(raw.get("summary") or "").strip(),
                "digest": str(raw.get("digest") or "").strip(),
                "items": items,
                "images": images,
                "reminders": parse_reminders(raw.get("reminders")),
            })

        # 保險：每一頁的每一行、每一張圖都必須被分派到。漏掉的補進該頁所屬的主題。
        for page in pages:
            mine = [group for group in groups
                    if any(item["page"] == page["id"] for item in group["items"]) or any(name in page["images"] for name in group["images"])]
            covered = _norm("".join(item["text"] for group in mine for item in group["items"] if item["page"] == page["id"]))
            text = texts[page["id"]]
            lost_lines = [line for line in re.split(r"\r?\n", text) if _norm(line) and _norm(line) not in covered]
            lost_images = [name for name in page["images"] if name not in used_images]
            if not lost_lines and not lost_images:
                continue
            if mine:
                home = mine[0]
            else:
                first_line = md_to_text(_IMAGE_MARK.sub("", text).strip().split("\n")[0])
                home = {"title": (first_line or "未命名")[:FALLBACK_TITLE_CHARS], "category": "未分類", "tags": [], "summary": "", "digest": "", "items": [], "images": [], "reminders": []}
                groups.append(home)
            if lost_lines:
                home["items"].append({"page": page["id"], "text": "\n".join(lost_lines)})
            home["images"].extend(lost_images)
            used_images.update(lost_images)

        # 同名主題合併成一組
        merged: list[dict[str, Any]] = []
        for group in groups:
            same = next((item for item in merged if item["title"].lower() == group["title"].lower()), None)
            if same:
                same["items"].extend(group["items"])
                same["images"].extend(group["images"])
                same["reminders"].extend(group["reminders"])
            else:
                merged.append(group)
        for group in merged:
            group["originals"] = {name: originals[name] for name in group["images"] if name in originals}
        return merged

    def _ask(self, rule_level: int, custom: str, task: str, images: list[str]) -> str:
        """問模型並把回覆整理成乾淨的 Markdown 內文（圖片還是記號）。"""
        rule = f"【使用者指定的整理方式】\n{custom.strip()}" if rule_level == LEVEL_CUSTOM and custom.strip() else LEVEL_RULES.get(rule_level, LEVEL_RULES[LEVEL_DEFAULT])
        out = strip_fence(modelclient.strip_think(self.chat(f"{MERGE_SYSTEM}\n\n{rule}", task, images)))
        if looks_like_html(out):
            out = html_to_markdown(out)  # 模型沒照規定、回了 HTML
        return _H1.sub("", out.strip() + "\n", count=1).strip()

    def merge(self, group: dict[str, Any], level: int = LEVEL_DEFAULT, custom: str = "") -> dict[str, Any]:
        """把一組新內容併入主題，回傳預覽用的結果（還沒寫入磁碟）。"""
        found = self.store.find_note(group["title"])
        old_md = self.store.read_note(found["rel"])["md"] if found else ""
        old_text = md_to_text(old_md)
        old_marked, old_originals = to_markers(old_md)
        new_originals = group.get("originals") if isinstance(group.get("originals"), dict) else {}
        originals = {**{str(k): str(v) for k, v in new_originals.items()}, **old_originals}
        images = set(group["images"])
        allowed = images | set(old_originals)

        # 不屬於這一組的圖片記號拿掉（同一頁的圖可能被分到別的主題）
        source = "\n\n".join(item["text"] for item in group["items"])
        source = _IMAGE_MARK.sub(lambda mark: mark.group(0) if mark.group(1) in images else "", source).strip()
        extra = [IMAGE_MARK.format(name) for name in group["images"] if not _has_image(source, name)]
        append_only = len(old_text) > rewrite_limit(self.settings)

        image_note = f"\n\n# 另外要放進筆記的圖片（原樣使用這些記號，各佔一行）\n" + "\n".join(extra) if extra else ""
        title = group["title"]
        if not old_text:
            task = f"把下面的隨手記整理成主題「{title}」的筆記內文。\n\n# 隨手記\n{source}{image_note}"
        elif append_only:
            heads = "、".join(_H2.findall(old_md))
            task = f"主題「{title}」已有筆記（小節：{heads}）。只把下面的新隨手記整理成要附加的內容，不要重複輸出舊筆記。\n\n# 新隨手記\n{source}{image_note}"
        else:
            task = (f"把「新隨手記」併入主題「{title}」的「現有筆記」，輸出合併後的完整筆記內文。現有筆記的內容必須全部保留、不要改寫；"
                    f"新內容放進相關的小節，沒有相關小節才新增。整理程度的規定只適用於新隨手記。\n\n# 現有筆記\n{old_marked}\n\n# 新隨手記\n{source}{image_note}")

        out = self._ask(level, custom, task, group["images"])
        added = f"## {date_str()} 新增"
        fallback = False
        if not old_text:
            md = out
        elif append_only:
            md = f"{old_marked}\n\n{added}\n\n{out}"
        elif len(md_to_text(out)) < len(old_text) * SHRINK_RATIO or any(not _has_image(out, name) for name in old_originals):
            # 模型合併時疑似漏掉舊內容：不採用，保留舊筆記並把新內容原文附加。
            md = f"{old_marked}\n\n{added}\n\n{source}"
            fallback = True
        else:
            md = out

        lost = [IMAGE_MARK.format(name) for name in group["images"] if not _has_image(md, name)]
        md = from_markers("\n\n".join([md, *lost]), originals, allowed).strip()

        tags = list(dict.fromkeys([*(found["tags"] if found else []), *group["tags"]]))[:MAX_TAGS_PER_NOTE]
        return {
            "rel": found["rel"] if found else None,
            "title": found["title"] if found else title,
            "category": found["category"] if found else group["category"],
            "tags": tags,
            "summary": group["summary"] or (found["summary"] if found else ""),
            "digest": group["digest"],
            "isNew": not found,
            "md": md,
            "oldMd": old_md,
            "fallback": fallback,
            "reminders": [dict(item) for item in group.get("reminders") or [] if isinstance(item, dict)],
            "group": group,
        }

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
        """target：使用者開始前就指定要歸到哪裡。title 是頁面（全部併進這一頁），category 是主題（頁面由模型決定）。
        指定是事後強制的，不靠模型聽話：模型分錯的也會被放回指定的地方。"""
        progress = on_progress or (lambda _payload: None)
        pages = [page for page in pages if page["md"].strip()]
        if not pages:
            raise ModelError("沒有可以整理的內容。先在隨手記寫點東西。")
        progress({"message": f"正在看 {len(pages)} 頁隨手記該歸到哪裡"})
        notes = self.store.list_notes()
        want_title = str((target or {}).get("title") or "").strip()
        want_category = str((target or {}).get("category") or "").strip()
        wish = ""
        if want_title:
            home = self.store.find_note(want_title)
            want_category = home["category"] if home else want_category
            wish = f"所有內容都歸到同一個主題「{want_title}」，不要拆開。"
        elif want_category:
            notes = [note for note in notes if note["category"] == want_category]
            wish = f"category 一律用「{want_category}」。只能歸入上面列出的現有主題，或建立新主題。"
        groups = self.route(pages, notes, wish)
        if want_title and groups:
            groups = [_fold(groups, want_title, want_category or groups[0]["category"])]
        elif want_category:
            for group in groups:
                group["category"] = want_category
        results = []
        for index, group in enumerate(groups, start=1):
            progress({"message": f"正在整理 {index}/{len(groups)}：{group['title']}"})
            results.append(self.merge(group, level, custom))
        return {"results": results, "pageIds": [page["id"] for page in pages]}
