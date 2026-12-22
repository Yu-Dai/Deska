"""精準模式：請看圖模型描述圖片、轉寫腳本處理不了的頁面。

對已經轉好的 Markdown 做後處理，所以五種格式共用同一套邏輯：
找出圖片連結，呼叫模型，把結果以引言區塊插在連結後面。

API 採 OpenAI 相容的 chat completions 格式。金鑰放在哪個 header 由設定檔決定，
因為有些閘道不用 Authorization: Bearer，而是自訂的 header（例如 api-key）。
"""

import base64
import concurrent.futures
import hashlib
import io
import json
import os
import re
import struct
import threading
import urllib.error
import urllib.request

_IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+_assets/[^)\s]+)\)$")
_PAGE_RE = re.compile(r"^> \[此頁.*\]\(([^)\s]+_assets/page-\d+\.png)\)$")
_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
_CONTEXT_LIMIT = 3000
_MIN_SIDE_PX = 48
_MAX_FAILURES = 3
_MAX_WORKERS = 5             # 同時最多請模型看幾張圖
_NEARBY_LINES = 3            # 緊鄰圖片的前幾行文字一定放進提示（例如圖片所在列、圖片位置）
_DECORATIVE_RE = re.compile(r"^\W*類型\W*裝飾\W*$")
_SLIDE_RE = re.compile(r"^!\[slide-\d+\]\(")

MARK_DESCRIBE = "[AI 描述，請對照原圖]"
MARK_TRANSCRIBE = "[AI 轉寫，請對照原圖]"

_DESCRIBE = """你在協助把技術文件裡的圖轉成文字，放進給 AI 檢索與閱讀的知識庫。讀的人看不到原圖，只看得到你寫的內容。
商標、icon 這類裝飾圖對讀的人沒有資訊，知識庫不收：判斷是裝飾就只回一行，不需要描述它，這不算漏掉內容。

先判斷這張圖的類型，從下列擇一：
封包格式、訊息往來、時序圖、流程圖、狀態機、方塊圖、電路圖、數據圖表、表格、畫面截圖、標註照片、照片、裝飾

然後照這個格式輸出：

類型：<上面其中一種>
摘要：<一句話說明這張圖在表達什麼；圖上有圖號或標題就寫進來>

<依類型寫的內容，規則如下>

各類型要寫的內容：

- 封包格式：一張 Markdown 表格，欄位依傳送順序由先到後。欄：欄位｜位置（offset 或位元範圍）｜長度｜值或說明。表格後列出圖上的其他註記。
- 訊息往來：用 ```mermaid 的 sequenceDiagram。參與者名稱與訊息文字照抄，方向依箭頭。
- 時序圖：不要輸出 WaveDrom，依序寫四段：
  1. 「訊號」：每個訊號的名稱，以及它在圖中的行為（閒置準位、何時變化、帶什麼資料）。
  2. 「事件順序」：編號清單，依時間由左到右。每一項寫哪個訊號發生什麼；與前一個事件之間有標註時間參數就寫出來。
  3. 「時間參數」：Markdown 表格。欄：符號｜數值｜單位｜條件（min/max/typ）｜從哪個事件量到哪個事件。
  4. 「註記」：圖上其他文字。
- 流程圖、狀態機：用 ```mermaid 的 flowchart TD 或 stateDiagram-v2。節點文字照抄；判斷框的分支條件寫在箭頭上。圖上每一條箭頭都要有對應的一行，方向依箭頭。
- 方塊圖：用 ```mermaid 的 flowchart LR。方塊名稱照抄；連線上的介面名稱、訊號名、速率寫在箭頭上。逐條看箭頭的頭在哪一端：只有一端有箭頭就用 -->（由沒有箭頭的一端指向有箭頭的一端），兩端都有箭頭才用 <-->。
- Mermaid 的寫法（流程圖、狀態機、方塊圖共用）：每個節點先給一個英文代號，文字放在括號的引號裡，之後用代號連線。不可以把含空白或符號的文字直接當節點名稱。
  整張圖要放在 ```mermaid 和 ``` 兩行之間，第一行寫圖的種類（flowchart TD、flowchart LR、stateDiagram-v2 或 sequenceDiagram），這三行都不能省，少了就畫不出來。完整的樣子：
  ```mermaid
  flowchart TD
  A["Power On"] --> B["Load FW"]
  B --> C{"CRC OK?"}
  C -->|"Yes"| D["Normal Mode"]
  ```
- 電路圖：不要重建整張圖，依序寫三段：
  1. 「元件」：Markdown 表格。欄：編號｜類型｜值或型號。
  2. 「連接（未經驗證，請對照原圖）」：標題要照這樣寫。清單，每個元件一項，寫出它兩端各接到哪裡，例如「R1：3V3 — SDA（上拉）」，網路名稱與腳位名稱照抄。兩條線交叉時，有實心圓點才算相連；沒有圓點或畫成跨線弧就是沒有相連，不要寫成連接。看不出接到哪裡就寫 [?]。
  3. 「功能」：一兩句說明這個電路在做什麼。
- 數據圖表：X 軸與 Y 軸的名稱、單位、範圍；各系列的名稱；測試條件；每個系列的趨勢；再把資料點讀值列成 Markdown 表格，讀值是估計的就在前面加「約」。
- 表格：轉成 Markdown 表格，逐格照抄。
- 畫面截圖：軟體或畫面的名稱；畫面上所有欄位與值，寫成「欄位：值」；被紅框、箭頭或醒目顏色強調的地方與它的內容。
- 標註照片（實物照片或示意圖上有紅框、箭頭、圈選等標註）：先用一句話說明拍的是什麼。再寫「標註」清單，每個標註寫出：形狀與顏色、框住或指向的對象（用圖上的絲印或文字指明，例如「J5 的第 2、3 腳」）、想表達的動作（圖上有文字佐證才寫，沒有就寫「用途未標示」）。最後列出圖上其他可辨識的文字。
- 照片（沒有標註）：一到兩句話說明拍的是什麼。不辨識人物身分。
- 裝飾（商標、icon、浮水印、底圖、分隔線、純裝飾插圖）：只輸出「類型：裝飾」這一行就結束。圖上就算有公司名稱或幾個字也一樣，不要描述、不要摘要。

通則：
- 只寫圖上看得到的內容，不要補充圖上沒有的知識。
- 十六進位值、位元範圍、訊號名稱、元件編號、單位照原樣抄寫。圖上的英文名稱保留原文，其餘用繁體中文。
- 看不清楚的字用 [?] 標示，不可猜測。
- 不要加開場白或結語。"""

_SLIDE = """這是一張簡報投影片的整頁截圖。簡報常把紅框、箭頭、圈選和文字方塊疊在圖片上，搭配口頭說明來表達重點；你的工作是把這些重點寫成文字，放進給 AI 檢索與閱讀的知識庫。讀的人看不到原圖。

下方附有程式從投影片抽出的文字、連接關係與版面配置（圖 1、圖 2 是圖片的編號與位置），請用同樣的編號稱呼圖片。

照這個格式輸出，投影片上沒有的段落就整段省略：

摘要：<一到兩句話說明這張投影片想表達的重點>

圖解：<投影片上有用圖案和連線畫成的流程圖或方塊圖時才寫。用 ```mermaid 的 flowchart 重畫：整張圖放在 ```mermaid 和 ``` 兩行之間，第一行寫 flowchart TD 或 flowchart LR；每個節點先給一個英文代號，文字放在括號的引號裡，例如 A["Power On"] --> B{"CRC OK?"}，分支條件寫在箭頭上，方向依箭頭。程式抽出的連接關係有錯誤或遺漏時，在圖後面明確指出>

圖片內容：<投影片上有貼圖片時才寫。每張圖片一段，以「圖 N：」開頭，說明圖片本身是什麼、圖上可辨識的文字與數值>

標註：<圖片上疊有紅框、箭頭、圈選時才寫。清單，每個標註一項，寫出：形狀與顏色、在哪張圖上、框住或指向的對象（用圖上的絲印或文字指明，例如「J5 的第 2、3 腳」）、它搭配投影片上的哪段文字、想表達的動作或結論>

通則：
- 只寫看得到的內容。標註想表達的動作要有投影片上的文字佐證，沒有就寫「用途未標示」。
- 訊號名稱、元件編號、數值、單位照原樣抄寫。圖上的英文名稱保留原文，其餘用繁體中文。
- 看不清楚的字用 [?] 標示，不可猜測。
- 不要加開場白或結語。"""

_PROMPTS = {
    # 一般圖片：先判斷類型，再依類型用固定格式輸出；裝飾圖只回一行
    "describe": _DESCRIBE,
    # 整頁投影片截圖：一次看整頁，保留疊在圖片上的標註
    "slide": _SLIDE,
    "transcribe": (
        "這是一頁技術文件的截圖，程式抽取的文字可能不完整。請用繁體中文處理這一頁："
        "把頁面上的表格轉寫成 Markdown 表格；圖表、時序圖、方塊圖則用文字描述其內容、訊號與數值。"
        "十六進位值、位元範圍、訊號名稱、單位必須照原樣抄寫；看不清楚的字用 [?] 標示，不可猜測。"
        "下方附有程式已經抽出的文字，其中正確的部分不需要重複。不要加開場白或結語。"),
}


class VisionError(Exception):
    pass


def validate(config):
    """檢查設定是否足以呼叫 API。回傳錯誤訊息，沒問題時回傳 None。"""
    vision = config.get("vision") or {}
    missing = [key for key in ("base_url", "model")
               if not vision.get(key) or "你的" in vision[key] or vision[key] == "模型名稱"]
    key = os.environ.get("TOMD_API_KEY") or vision.get("api_key", "")
    if not key or "你的" in key:
        missing.append("api_key（或環境變數 TOMD_API_KEY）")
    if missing:
        return "精準模式需要先在 config.json 的 vision 區塊填好：" + "、".join(missing)
    return None


def _image_size(data):
    """讀出 PNG 或 GIF 的寬高；其他格式回傳 None。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    return None


def _shrink(data, mime, max_side):
    """圖片太大時縮小。沒有安裝 Pillow 就原樣送出。"""
    try:
        from PIL import Image
    except ImportError:
        return data, mime
    try:
        picture = Image.open(io.BytesIO(data))
        if max(picture.size) <= max_side:
            return data, mime
        picture.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        picture.convert("RGB").save(buffer, "PNG")
        return buffer.getvalue(), "image/png"
    except Exception:
        return data, mime


class Client:
    def __init__(self, config):
        vision = config["vision"]
        base = vision["base_url"].rstrip("/")
        self.url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.model = vision["model"]
        key = os.environ.get("TOMD_API_KEY") or vision["api_key"]
        self.headers = {
            "Content-Type": "application/json",
            vision.get("api_key_header") or "Authorization":
                (vision.get("api_key_prefix") or "") + key,
        }
        self.timeout = int(vision.get("timeout_seconds", 120))
        self.max_side = int(vision.get("max_image_side_px", 1600))
        self.max_tokens = int(vision.get("max_output_tokens", 6000))
        # 每次請求都附加的欄位，以及「回傳空白時重試」才附加的欄位（用來關掉模型的思考）
        self.extra_body = vision.get("extra_body") or {}
        self.retry_extra_body = vision.get("retry_extra_body") or {}

    def ask(self, prompt, data, mime):
        data, mime = _shrink(data, mime, self.max_side)
        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {
                    "url": "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))}},
            ]}],
        }
        answer = self._post(dict(payload, **self.extra_body), self.timeout)
        if answer:
            return answer
        # 會思考的模型有時把輸出額度全部用在思考，回傳空白。重試一次：關掉思考（有設定時）並放寬額度
        retry = dict(payload, **self.extra_body)
        retry.update(self.retry_extra_body)
        retry["max_tokens"] = self.max_tokens * 2
        return self._post(retry, self.timeout)

    def ping(self):
        """送一個最小的純文字請求，確認網址與金鑰可用。失敗時丟出 VisionError。"""
        self._post({"model": self.model, "max_tokens": 1,
                    "messages": [{"role": "user", "content": "ping"}]}, min(self.timeout, 20))

    def _post(self, payload, timeout):
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers=self.headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:200]
            raise VisionError("HTTP %d：%s" % (error.code, " ".join(detail.split())))
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise VisionError(str(error))
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise VisionError("回應格式不符預期：%s" % json.dumps(payload, ensure_ascii=False)[:200])
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return _THINK_RE.sub("", content or "").strip()


# 模型常把 Mermaid 的內容寫出來，卻漏掉外面的 ```mermaid 或第一行的圖種類，這樣讀的人看到的是一堆箭頭，畫面也畫不出圖。
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_DIAGRAM_HEAD_RE = re.compile(r"^\s*(flowchart|graph)\s+(TD|TB|BT|LR|RL)\s*;?\s*$|^\s*(sequenceDiagram|stateDiagram(-v2)?)\s*$")
_NODE = r"(?:\[\*\]|[A-Za-z_][\w.-]*(?:\[.*?\]|\{.*?\}|\(.*?\))?)"
_EDGE_RE = re.compile(r"^\s*%s\s*(<-->|-->|---|-\.->|==>|--\s*[^-<>|]+\s*-->)" % _NODE)
_MESSAGE_RE = re.compile(r"^\s*[^\s:>-][^:>-]*?\s*--?>>?[+-]?\s*[^\s:][^:]*:")
_DIAGRAM_EXTRA_RE = re.compile(r"^\s*(participant|actor|subgraph|end|Note (over|left of|right of)|state|direction|classDef|class|style|linkStyle)\b|^\s*%%")


def _fence_diagrams(text):
    """把沒有包在 ```mermaid 裡的 Mermaid 內容包起來，並補上第一行的圖種類。已經寫對的不動。"""
    lines = text.splitlines()
    wide = "方塊圖" in (lines[0] if lines else "")
    out, index, fenced = [], 0, False
    while index < len(lines):
        line = lines[index]
        if _FENCE_RE.match(line):
            body_at = index + 1
            # 有包起來但漏了第一行的圖種類
            if not fenced and re.match(r"^\s*(```|~~~)\s*mermaid\s*$", line, re.I) and body_at < len(lines) \
                    and not _DIAGRAM_HEAD_RE.match(lines[body_at]) and (_EDGE_RE.match(lines[body_at]) or _MESSAGE_RE.match(lines[body_at])):
                out += [line, _diagram_head(lines[body_at:], wide)]
            else:
                out.append(line)
            fenced = not fenced
            index += 1
            continue
        if fenced:
            out.append(line)
            index += 1
            continue
        head = bool(_DIAGRAM_HEAD_RE.match(line))
        end = index + 1 if head else index
        edges = 0
        while end < len(lines) and not _FENCE_RE.match(lines[end]):
            if _EDGE_RE.match(lines[end]) or _MESSAGE_RE.match(lines[end]):
                edges += 1
            elif not (edges or head) or not _DIAGRAM_EXTRA_RE.match(lines[end]):
                break
            end += 1
        # 單獨一行像箭頭的文字不算，要有圖種類開頭或連續兩行以上
        if edges >= 2 or (head and edges >= 1):
            block = [item.strip() for item in lines[index:end]]
            out += ["```mermaid"] + ([] if head else [_diagram_head(block, wide)]) + block + ["```"]
            index = end
            continue
        out.append(line)
        index += 1
    return "\n".join(out)


def _diagram_head(lines, wide):
    for line in lines:
        if _FENCE_RE.match(line):
            break
        if "[*]" in line:
            return "stateDiagram-v2"
        if _MESSAGE_RE.match(line) and not _EDGE_RE.match(line):
            return "sequenceDiagram"
    return "flowchart LR" if wide else "flowchart TD"


def _quote(mark, text, inline):
    lines = text.splitlines()
    if inline and len(lines) == 1:
        return "> %s %s" % (mark, lines[0])
    return "\n".join(["> " + mark, ">"] + [("> " + line).rstrip() for line in lines])


class Job:
    """一份文件裡要請模型看的圖。plan() 建立，run() 填入模型的回答，render() 組回 Markdown。

    拆成三步是為了讓呼叫的人在問模型之前就知道總共幾張（pending），
    也讓好幾份文件的圖可以放在一起、同時問好幾張。
    """

    def __init__(self, lines, targets, cache_path, cache, warnings, skipped):
        self.lines = lines
        self.targets = targets          # 依出現順序。每個：index、link、kind、path、mime、key、prompt、answer
        self.cache_path = cache_path
        self.cache = cache
        self.warnings = warnings
        self.stats = {"ai_calls": 0, "ai_cached": sum(1 for t in targets if t["answer"] is not None),
                      "ai_skipped": skipped, "ai_decorative": 0}

    @property
    def pending(self):
        """還沒有答案、要問模型的圖。"""
        return [target for target in self.targets if target["answer"] is None]

    def render(self):
        """回傳 (加上 AI 內容的 Markdown, 統計)。"""
        answers = {target["index"]: target for target in self.targets if target["answer"]}
        out = []
        for index, line in enumerate(self.lines):
            out.append(line)
            target = answers.get(index)
            if target is None:
                continue
            if target["kind"] == "describe" and _DECORATIVE_RE.match(target["answer"]):
                self.stats["ai_decorative"] += 1     # 商標、icon、浮水印：不寫描述
                continue
            mark = MARK_TRANSCRIBE if target["kind"] == "transcribe" else MARK_DESCRIBE
            out.append("")
            out.append(_quote(mark, _fence_diagrams(target["answer"]), inline=False))
        return "\n".join(out), self.stats


def plan(markdown, out_dir, model, warnings, cache_path=None):
    """找出這份 Markdown 裡要請模型看的圖，回傳 Job。不會呼叫模型。

    model 是模型名稱，用來認快取：同一張圖、同一種看法、同一個模型問過就不再問。
    cache_path 沒給時，快取放在圖片資料夾裡的 vision_cache.json。
    """
    lines = markdown.split("\n")
    # 每個圖片所在段落（以 ## 標題為界）的文字，當作提示的對照資料
    section_of, sections, current = {}, {}, 0
    for index, line in enumerate(lines):
        if line.startswith("## "):
            current = index
        section_of[index] = current
        if not _IMAGE_RE.match(line) and not line.startswith("> "):
            sections.setdefault(current, []).append(line)
    # 有整頁截圖的投影片：整頁看一次就好，頁內的圖片不再各看一次
    whole_slide = {section_of[index] for index, line in enumerate(lines) if _SLIDE_RE.match(line)}

    targets, cache, skipped = [], None, 0
    for index, line in enumerate(lines):
        page = _PAGE_RE.match(line)
        image = _IMAGE_RE.match(line)
        if not page and not image:
            continue
        link = page.group(1) if page else image.group(2)
        if page:
            kind = "transcribe"
        elif image.group(1).startswith("slide-"):
            kind = "slide"
        else:
            kind = "describe"
            if section_of[index] in whole_slide:
                continue

        path = os.path.join(out_dir, link.replace("/", os.sep))
        mime = _MIME.get(os.path.splitext(path)[1].lower())
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        size = _image_size(data)
        if mime is None or (size and max(size) < _MIN_SIDE_PX):
            skipped += 1
            continue

        if cache is None:
            cache_path = cache_path or os.path.join(os.path.dirname(path), "vision_cache.json")
            try:
                with open(cache_path, encoding="utf-8") as handle:
                    cache = json.load(handle)
            except (OSError, ValueError):
                cache = {}
        key = "%s:%s:%s" % (hashlib.sha1(data).hexdigest(), kind, model)
        targets.append({
            "index": index, "link": link, "kind": kind, "path": path, "mime": mime, "key": key,
            "prompt": _build_prompt(kind, lines, index, sections.get(section_of[index], [])),
            "answer": cache.get(key),
        })
    return Job(lines, targets, cache_path, cache or {}, warnings, skipped)


def _unique_pending(jobs):
    """要問模型的圖。同一份文件裡同一張圖出現好幾次只問一次，其餘的用它的答案。"""
    todo, seen = [], set()
    for job in jobs:
        for target in job.pending:
            if (id(job), target["key"]) not in seen:
                seen.add((id(job), target["key"]))
                todo.append((job, target))
    return todo


def count_pending(jobs):
    """還要請模型看幾張圖（已經有快取的不算）。"""
    return len(_unique_pending(jobs))


def run(jobs, client, workers=1, on_progress=None, should_stop=None):
    """替 jobs 裡還沒有答案的圖問模型，同時最多問 workers 張。回傳 (問了幾張, 總共幾張要問)。

    on_progress(done, total)：每問完一張呼叫一次（成功或失敗都算）。
    should_stop()：回傳 True 時不再送出新的請求；已經送出的會等它回來。
    client.ask 丟出 VisionError 以外的例外時，同樣不再送新的請求，等已送出的結束後把例外往外丟。
    連續 _MAX_FAILURES 張失敗就不再問剩下的圖（閘道壞掉時不要每張都等到逾時）。
    """
    todo = _unique_pending(jobs)
    total = len(todo)
    lock = threading.Lock()
    state = {"done": 0, "failures": 0, "halted": False, "error": None}

    def one(job, target):
        with lock:
            if state["halted"] or state["error"] or (should_stop and should_stop()):
                return
        try:
            with open(target["path"], "rb") as handle:
                data = handle.read()
            answer = client.ask(target["prompt"], data, target["mime"])
        except (VisionError, OSError) as error:
            with lock:
                state["failures"] += 1
                job.warnings.append("看圖 API 呼叫失敗（%s）：%s" % (target["link"], error))
                if state["failures"] >= _MAX_FAILURES and not state["halted"]:
                    state["halted"] = True
                    job.warnings.append("連續失敗 %d 次，其餘圖片不再呼叫 API" % state["failures"])
            return
        except BaseException as error:  # 呼叫的人用例外表示要中止：停下來，等一下往外丟
            with lock:
                state["error"] = state["error"] or error
            return
        with lock:
            state["failures"] = 0
            job.stats["ai_calls"] += 1
            if not answer:
                job.warnings.append("看圖模型對 %s 回傳空白，這張圖沒有描述" % target["link"])
                return
            job.cache[target["key"]] = answer
            if job.cache_path:
                folder = os.path.dirname(job.cache_path)
                if folder:
                    os.makedirs(folder, exist_ok=True)
                with open(job.cache_path, "w", encoding="utf-8") as handle:
                    json.dump(job.cache, handle, ensure_ascii=False, indent=1)

    def tracked(job, target):
        one(job, target)
        with lock:
            state["done"] += 1
            done = state["done"]
        if on_progress:
            on_progress(done, total)

    workers = max(1, min(int(workers or 1), _MAX_WORKERS, total or 1))
    if workers == 1:
        for job, target in todo:
            tracked(job, target)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(lambda pair: tracked(*pair), todo))
    for job in jobs:
        for target in job.targets:
            if target["answer"] is None:
                target["answer"] = job.cache.get(target["key"])
    if state["error"]:
        raise state["error"]
    return sum(job.stats["ai_calls"] for job in jobs), total


def annotate(markdown, out_dir, config, warnings, client=None, workers=None, on_progress=None, should_stop=None):
    """回傳 (加上 AI 內容的 Markdown, 統計)。

    workers 沒給時用設定檔 vision.parallel（預設 1，最多 5）：同時請模型看幾張圖。
    """
    client = client or Client(config)
    if workers is None:
        workers = (config.get("vision") or {}).get("parallel", 1)
    job = plan(markdown, out_dir, client.model, warnings)
    run([job], client, workers, on_progress, should_stop)
    return job.render()


def _build_prompt(kind, lines, index, section):
    """提示加上圖片所在段落的文字；緊鄰圖片的幾行就算段落被截斷也一定附上。"""
    prompt = _PROMPTS[kind]
    context = "\n".join(section).strip()[:_CONTEXT_LIMIT]
    nearby = []
    for line in reversed(lines[:index]):
        if line.startswith("## ") or len(nearby) >= _NEARBY_LINES:
            break
        if line.strip() and not line.startswith("> ") and not _IMAGE_RE.match(line):
            nearby.insert(0, line)
    if context:
        prompt += "\n\n程式已抽出的內容：\n" + context
    if nearby and kind == "describe":
        prompt += "\n\n緊鄰這張圖的文字：\n" + "\n".join(nearby)
    return prompt


def count_targets(markdown):
    """估計精準方式要看幾張圖。回傳 (圖片數, 整頁截圖數)。"""
    images = pages = 0
    for line in markdown.split("\n"):
        if _PAGE_RE.match(line):
            pages += 1
        elif _IMAGE_RE.match(line):
            images += 1
    return images, pages
