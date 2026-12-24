"""把使用者選的檔案整理成可以放進知識庫 raw/ 的文字檔。

- 文字檔（UTF-8）：原樣使用。
- PDF、Office 檔：用 to-markdown 技能的腳本轉成 Markdown（連同圖片資料夾）。
- 其他二進位檔、舊版 Office 格式：不處理，並說明原因。

轉檔在暫存資料夾進行，不會動到來源檔，也不會動到知識庫。
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib
import io
import logging
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import nothink, paths
from .notes import modelclient
from . import teamdir
from .settings import ModelSettings

log = logging.getLogger(__name__)

MODE_FAST = "fast"
MODE_PRECISE = "precise"
CONVERTIBLE = {".pdf", ".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".ppsx", ".csv", ".msg", ".eml"}
LEGACY = {".xls": ".xlsx", ".xlsb": ".xlsx", ".ppt": ".pptx", ".pps": ".pptx", ".doc": ".docx", ".rtf": ".docx"}
# 與 llm-wiki 認得的圖片格式相同。文件引用到的圖片，kb ingest start 會搬到知識庫的 assets/。
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
MAX_TEXT_BYTES = 20 * 1024 * 1024
MAX_FILES = 200
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
_SNIFF_BYTES = 8192
_tomd_lock = threading.Lock()


@dataclass
class Item:
    source: Path
    kind: str  # "text" 原樣使用；"convert" 需要轉檔；"asset" 隨文件帶入的圖片；"skip" 不處理
    reason: str = ""
    # 放進 raw/ 之後的相對路徑。選資料夾時保留原本的資料夾結構，文件裡用相對路徑引用的圖片才找得到。
    rel: str = ""


@dataclass
class Prepared:
    """準備好的檔案都在 folder 裡，檔名就是要放進 raw/ 的名稱。"""
    folder: Path
    sources: list[str] = field(default_factory=list)   # 要入庫的來源檔（相對於 folder）
    messages: list[str] = field(default_factory=list)  # 要讓使用者看到的訊息（轉檔的檢查結果、略過的原因）
    failed: list[str] = field(default_factory=list)
    # 每份來源的原始檔在哪裡（來源名稱 → 完整路徑）。知識庫只存轉檔後的檔案，這個給「查看來源」顯示用。
    origins: dict[str, str] = field(default_factory=dict)


class ConversionStopped(BaseException):
    """使用者按了停止。繼承 BaseException：轉檔工具會接住一般的例外繼續做下一張圖，這個要直接穿出去。"""


class Control:
    """轉檔期間讓呼叫的人知道進度、中途停下。兩個回報函式都必須立刻返回。"""

    def __init__(self, progress: Callable[[str], None] = lambda step: None,
                 activity: Callable[[str], None] = lambda text: None,
                 pictures: Callable[[list[dict[str, Any]]], None] = lambda rows: None) -> None:
        self.progress = progress    # 換了一個階段或一個檔案
        self.activity = activity    # 同一個階段裡的小進度（看完幾張圖、模型在做什麼）
        self.pictures = pictures    # 正在請模型看的每一張圖：檔名、開始時間、模型此刻在做什麼、最新的輸出
        self.stopped = False
        self._lock = threading.Lock()
        self._requests: set[modelclient.Cancel] = set()   # 正在等模型的請求（同時看好幾張圖時不只一個）

    def stop(self) -> None:
        """使用者按了停止：正在等模型的請求全部立刻中斷，之後不再開始新的。"""
        with self._lock:
            self.stopped = True
            requests = list(self._requests)
        for request in requests:
            request.stop()

    def check(self) -> None:
        if self.stopped:
            raise ConversionStopped()

    @contextlib.contextmanager
    def request(self):
        """一次對模型的請求。離開時自動登出；期間按停止，這個請求會被中斷。"""
        cancel = modelclient.Cancel()
        with self._lock:
            self._requests.add(cancel)
            stopped = self.stopped
        if stopped:
            cancel.stop()
        try:
            yield cancel
        finally:
            with self._lock:
                self._requests.discard(cancel)


def _is_text(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            head = handle.read(_SNIFF_BYTES)
        if b"\x00" in head:
            return False
        path.read_bytes().decode("utf-8")
        return True
    except (OSError, UnicodeDecodeError):
        return False


def classify(path: Path, in_folder: bool = False) -> Item:
    extension = path.suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        if in_folder:
            return Item(path, "asset", "圖片：被同一批的文件引用時，會一起歸檔到知識庫的 assets")
        return Item(path, "skip", "單獨的圖片不能加入。請選擇引用它的文件所在的資料夾，圖片會跟著文件一起歸檔")
    if path.name.startswith("~$"):
        return Item(path, "skip", "Office 的暫存檔")
    if extension in LEGACY:
        return Item(path, "skip", f"舊格式不能直接轉，請用 Office 開啟後另存成 {LEGACY[extension]} 再加入")
    if extension in CONVERTIBLE:
        return Item(path, "convert")
    try:
        size = path.stat().st_size
    except OSError as err:
        return Item(path, "skip", f"讀不到檔案：{err}")
    if size > MAX_TEXT_BYTES:
        return Item(path, "skip", f"檔案超過 {MAX_TEXT_BYTES // 1024 // 1024} MB")
    if size == 0:
        return Item(path, "skip", "空檔案")
    if _is_text(path):
        return Item(path, "text")
    return Item(path, "skip", "不是 UTF-8 文字檔，也不是可以轉檔的格式（PDF、docx、xlsx、pptx、csv、信件 msg 與 eml）")


def scan(inputs: list[str]) -> list[Item]:
    """展開資料夾，逐一分類。資料夾內的隱藏資料夾與相依套件資料夾不看。"""
    items: list[Item] = []
    for raw in inputs:
        path = Path(raw)
        if path.is_dir():
            for folder, folders, names in os.walk(path):
                folders[:] = sorted(name for name in folders if name not in _SKIP_DIRS and not name.startswith("."))
                for name in sorted(names):
                    item = classify(Path(folder) / name, in_folder=True)
                    item.rel = (Path(path.name) / item.source.relative_to(path)).as_posix()
                    items.append(item)
                    if len(items) >= MAX_FILES:
                        return items
        elif path.is_file():
            item = classify(path)
            item.rel = path.name
            items.append(item)
        else:
            items.append(Item(path, "skip", "找不到這個檔案或資料夾"))
    return items


def tomd_available() -> tuple[bool, str]:
    script = paths.tomd_dir() / "scripts" / "to_markdown.py"
    if script.exists():
        return True, ""
    return False, f"找不到轉檔工具（to-markdown）。預期位置：{paths.tomd_dir()}。開發環境請確認倉庫裡的 packages/to-markdown 資料夾還在"


_STAGE_TEXT = {"waiting": "等模型開始回應", "thinking": "模型思考中", "replying": "模型正在寫", "retrying": "重新送出"}
VISION_PARALLEL_MAX = 5        # 與轉檔工具的上限相同
VISION_PARALLEL_DEFAULT = 3
_VISION_MAX_SIDE = 1600        # 送給模型前，圖片最長邊縮到這個大小以內（與轉檔工具的預設相同）
# 一張圖的輸出上限（token，含思考）。不沿用設定頁的最大輸出長度：那是給問答與入庫用的，通常很大，
# 模型看圖時偶爾會繞圈思考，沒有上限就會一路寫到額度用完。實測一張圖連思考最多用到約 2500。
VISION_MAX_TOKENS = 6000
_PICTURE_STATES = {"waiting": "waiting", "thinking": "thinking", "replying": "writing", "retrying": "retry"}   # 與入庫畫面用的狀態名稱相同
_PICTURE_TAIL_CHARS = 160


def clamp_parallel(value: Any) -> int:
    try:
        return max(1, min(VISION_PARALLEL_MAX, int(value)))
    except (TypeError, ValueError):
        return VISION_PARALLEL_DEFAULT


def _tomd_module() -> Any:
    scripts = str(paths.tomd_dir() / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    return importlib.import_module("to_markdown")


class _Watching:
    """精準方式請模型看圖。交給轉檔工具的 vision.run 當作 client 用，可以同時被好幾條執行緒呼叫。

    用的是 Deska 自己連模型的方式（notes.modelclient），和問答、入庫、整理筆記同一份模型設定，
    不經過系統的代理伺服器，回應用串流讀，而且可以中途停下。
    和其他用途不同的兩點：關掉模型的思考（extra，見 nothink），每張圖有自己的輸出上限（VISION_MAX_TOKENS）。"""

    def __init__(self, vision: Any, model: ModelSettings, control: Control, total: int, names: dict[str, str], extra: dict[str, Any]) -> None:
        self.model = model.model    # 轉檔工具用模型名稱認快取：換了模型，圖要重新看
        self._vision, self._settings, self._control = vision, model, control
        self._total, self._names, self._extra = total, names, extra
        self._lock = threading.Lock()
        self._done = 0
        self._rows: dict[int, dict[str, Any]] = {}   # 正在看的每一張（以執行緒區分）

    def _show(self) -> None:
        with self._lock:
            rows = [dict(row) for row in self._rows.values()]
            done = self._done
        text = f"已完成 {done}/{self._total} 張"
        if rows:
            text += f"，正在看 {len(rows)} 張"
        self._control.activity(text)
        self._control.pictures(rows)

    def finished(self, done: int, total: int) -> None:
        with self._lock:
            self._done = done
        self._show()

    def ask(self, prompt: str, data: bytes, mime: str) -> str:
        self._control.check()
        ticket = threading.get_ident()
        name = self._names.get(hashlib.sha1(data).hexdigest(), "圖片")
        data, mime = self._vision._shrink(data, mime, _VISION_MAX_SIDE)
        picture = {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"}}
        now = time.time()
        row = {"label": name, "phase": "看圖中", "source": "", "activity": "", "started_at": now, "model_state": "waiting",
               "model_since": now, "model_chars": 0, "model_last_at": now, "model_tail": "", "model_note": ""}

        def report(activity: dict[str, Any]) -> None:
            # 讀取模型輸出的迴圈呼叫的，模型每吐幾個字就進來一次：只更新數字，換了狀態才整理一次給介面的清單。
            state = _PICTURE_STATES.get(activity.get("stage", ""), "waiting")
            moment = time.time()
            with self._lock:
                switched = row["model_state"] != state
                if switched:
                    row.update({"model_state": state, "model_since": moment})
                row.update({"model_chars": activity.get("thinking" if state == "thinking" else "reply", 0), "model_last_at": moment,
                            "model_tail": str(activity.get("tail") or "")[-_PICTURE_TAIL_CHARS:], "model_note": str(activity.get("note") or "")})
            if switched:
                self._show()
            else:
                self._control.pictures([dict(item) for item in list(self._rows.values())])

        with self._lock:
            self._rows[ticket] = row
        self._show()
        try:
            with self._control.request() as cancel:
                return modelclient.chat(self._settings, [{"role": "user", "content": [{"type": "text", "text": prompt}, picture]}],
                                        max_tokens=VISION_MAX_TOKENS, strict=True, extra=self._extra, on_activity=report, cancel=cancel)
        except modelclient.Cancelled:
            raise ConversionStopped() from None
        except modelclient.ModelError as err:
            if self._control.stopped:
                raise ConversionStopped() from None
            # 轉檔工具認得 VisionError：這張圖記成警告，繼續下一張；連續幾張都失敗才不再問。
            if isinstance(err, modelclient.Truncated):
                thought = f"，其中思考用掉 {err.thinking} 個字" if err.thinking else ""
                what = "沒有寫出描述" if isinstance(err, modelclient.EmptyReply) else "描述沒有寫完"
                raise self._vision.VisionError(f"模型{what}（一張圖的輸出上限是 {VISION_MAX_TOKENS} 個 token{thought}）") from err
            raise self._vision.VisionError(str(err)) from err
        finally:
            with self._lock:
                self._rows.pop(ticket, None)


def _no_thinking(model: ModelSettings, control: Control) -> tuple[dict[str, Any], list[str]]:
    """看圖時要放進請求、用來關掉思考的欄位，以及要給使用者看的訊息。這個端點沒試過就先試一次（幾個很小的請求）。"""
    method = nothink.known(model)
    if not method:
        control.progress("確認這個端點怎麼關掉模型的思考（同一個模型只做一次）")
        try:
            with control.request() as cancel:
                method = nothink.detect(model, cancel, control.activity)
        except modelclient.Cancelled:
            raise ConversionStopped() from None
        except modelclient.ModelError as err:
            if control.stopped:
                raise ConversionStopped() from None
            return {}, [f"[警告] 沒辦法確認這個端點怎麼關掉模型的思考（{err}），這次看圖沒有關掉思考，下次會再試"]
    return nothink.extra_body(method), ([f"[提醒] {nothink.describe(nothink.UNSUPPORTED)}"] if method == nothink.UNSUPPORTED else [])


def _look_at_pictures(documents: list[tuple[Path, Path, str]], model: ModelSettings, control: Control, parallel: int) -> list[str]:
    """精準方式的第二階段：所有文件要看的圖放在一起，同時請模型看 parallel 張，描述寫回各自的文件。

    documents 的每一項是（轉好的 .md、這份文件的看圖紀錄要存在哪裡、來源檔名）。回傳要給使用者看的訊息。
    看過的圖記在紀錄裡：停止後再繼續、或重試時，同一張圖不用再問一次。"""
    vision = _tomd_module().vision
    jobs = []
    for document, cache, name in documents:
        warnings: list[str] = []
        job = vision.plan(document.read_text(encoding="utf-8"), str(document.parent), model.model, warnings, cache_path=str(cache))
        jobs.append((document, name, job, warnings))
    total = vision.count_pending([job for _, _, job, _ in jobs])
    known = sum(job.stats["ai_cached"] for _, _, job, _ in jobs)
    messages = []
    if total:
        extra, messages = _no_thinking(model, control)
        # 用圖片內容認出是哪一張（轉檔工具問模型時只給內容，不給檔名）
        names = {target["key"].split(":", 1)[0]: f"{name}：{Path(target['link']).name}" for _, name, job, _ in jobs for target in job.pending}
        parallel = min(clamp_parallel(parallel), total)
        control.progress(f"請模型看圖：共 {total} 張，同時看 {parallel} 張" + (f"（另有 {known} 張之前看過，不用再看）" if known else ""))
        watching = _Watching(vision, model, control, total, names, extra)
        control.activity(f"已完成 0/{total} 張")
        vision.run([job for _, _, job, _ in jobs], watching, workers=parallel, on_progress=watching.finished,
                   should_stop=lambda: control.stopped)
        control.pictures([])
        control.check()
    for document, name, job, warnings in jobs:
        markdown, stats = job.render()
        document.write_text(markdown, encoding="utf-8", newline="\n")
        if stats["ai_calls"] or stats["ai_cached"] or stats["ai_skipped"] or warnings:
            parts = [f"模型看了 {stats['ai_calls']} 張圖"]
            if stats["ai_cached"]:
                parts.append(f"{stats['ai_cached']} 張之前看過")
            if stats["ai_decorative"]:
                parts.append(f"{stats['ai_decorative']} 張是商標這類裝飾圖，不寫描述")
            if stats["ai_skipped"]:
                parts.append(f"{stats['ai_skipped']} 張太小或格式不能看，略過")
            messages.append(f"[看圖] {name}：" + "，".join(parts))
        else:
            # 選了精準卻一張都沒看，要講出來：不講的話看起來和「看過了」沒有分別
            messages.append(f"[看圖] {name}：這份文件裡沒有找到需要請模型看的圖")
        messages += [f"  [警告] {warning}" for warning in warnings]
    return messages


def _run_tomd(arguments: list[str]) -> tuple[int, str]:
    """在同一個行程內執行 to-markdown 的進入點（打包後沒有獨立的 python 可以呼叫）。
    它用 sys.argv 讀參數、用 print 回報，所以執行期間要獨佔這兩樣東西。"""
    output = io.StringIO()
    with _tomd_lock:
        saved_argv = sys.argv
        try:
            module = _tomd_module()
            sys.argv = ["to_markdown.py", *arguments]
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                try:
                    code = module.main()
                except SystemExit as stop:
                    code = stop.code if isinstance(stop.code, int) else 1
        except Exception as err:  # noqa: BLE001 - 轉檔工具的任何錯誤都要變成給使用者看的訊息
            return 1, f"{output.getvalue()}\n[失敗] 轉檔工具發生錯誤：{err!r}"
        finally:
            sys.argv = saved_argv
    return int(code or 0), output.getvalue()


def quick_text(item: Item, work_dir: Path) -> str:
    """查重用：很快地拿到一份檔案的文字。文字檔直接讀；其他的用快速轉檔（不問模型）。轉不出來回傳空字串。"""
    if item.kind == "text":
        try:
            return item.source.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    if item.kind != "convert" or not tomd_available()[0]:
        return ""
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)
    config = work_dir / "tomd-config.json"
    config.write_text("{}", encoding="utf-8")
    _run_tomd([str(item.source), "-o", str(work_dir / "out"), "--mode", MODE_FAST, "--config", str(config)])
    produced = work_dir / "out" / f"{item.source.stem}.md"
    try:
        return produced.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def precise_ready(model: ModelSettings) -> tuple[bool, str]:
    if not model.is_configured:
        return False, "還沒設定模型"
    if not model.supports_images:
        return False, "設定頁標示這個模型看不懂圖片。精準方式要請模型描述圖片"
    return True, ""


# 圖片資料夾叫「檔名_assets」，檔名裡的空白、括號這類不能出現在 Markdown 圖片路徑裡的字元換成底線。
# 規則由轉檔工具決定（tomd/mdutil.py 的 assets_dir_name），這裡要和它一樣；test_ingest 有一個測試在對照。
_ASSET_FOLDER_SUFFIX = "_assets"
_UNSAFE_IN_LINK = re.compile(r"[\s()<>\[\]#?%&\"']+")


def asset_folder_name(stem: str) -> str:
    return _UNSAFE_IN_LINK.sub("_", stem) + _ASSET_FOLDER_SUFFIX


def _unique_name(folder: Path, name: str) -> str:
    """同一批裡路徑相同時加上編號，避免互相覆蓋。name 可以含子資料夾。

    圖片資料夾的名稱也不能撞到（「a b.docx」和「a_b.docx」的圖片資料夾同名）。"""
    candidate, index = name, 2
    relative = Path(name)
    while (folder / candidate).exists() or (folder / candidate).with_name(asset_folder_name(Path(candidate).stem)).exists():
        candidate = relative.with_name(f"{relative.stem}-{index}{relative.suffix}").as_posix()
        index += 1
    return candidate


def prepare(items: list[Item], work_dir: Path, mode: str, model: ModelSettings, control: Control | None = None,
            parallel: int = VISION_PARALLEL_DEFAULT) -> Prepared:
    """把一批檔案準備到 work_dir/raw。轉檔失敗的檔案列在 failed，其他檔案照常進行。
    要轉檔的檔案一個一個轉：每換一個檔案回報一次進度，也在這時候看使用者有沒有按停止（丟出 ConversionStopped）。
    精準方式最後請模型看圖，同時看 parallel 張。"""
    control = control or Control()
    out = work_dir / "raw"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    prepared = Prepared(folder=out)

    for item in items:
        if item.kind == "skip":
            prepared.messages.append(f"[略過] {item.source.name}：{item.reason}")
        elif item.kind == "text":
            name = _unique_name(out, item.rel or item.source.name)
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item.source, out / name)
            prepared.sources.append(name)
            prepared.origins[name] = str(item.source)
        elif item.kind == "asset":
            # 圖片照原本的相對位置放，文件裡的相對路徑才對得上。
            target = out / (item.rel or item.source.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item.source, target)

    to_convert = [item for item in items if item.kind == "convert"]
    if not to_convert:
        prepared.messages += shrink_images(out)
        return prepared
    available, problem = tomd_available()
    if not available:
        prepared.failed += [item.source.name for item in to_convert]
        prepared.messages.append(f"[失敗] {problem}")
        return prepared

    converted = work_dir / "converted"
    if converted.exists():
        shutil.rmtree(converted)
    precise = mode == MODE_PRECISE
    # 不用轉檔工具自己的設定檔；給一個空的，避免讀到技能資料夾裡使用者自己的 config.json。
    config = work_dir / "tomd-config.json"
    config.write_text("{}", encoding="utf-8")
    # 精準方式分兩個階段：這裡先用程式把每個檔的內容抽出來（不問模型），全部抽完再一起請模型看圖。
    arguments = ["--mode", mode, "--config", str(config)] + (["--defer-vision"] if precise else [])
    cache_dir = work_dir / "vision-cache"   # 模型描述過的圖記在這裡，留在工作區
    to_watch: list[tuple[Path, Path, str]] = []

    for number, item in enumerate(to_convert, start=1):
        control.check()
        control.progress(f"{'抽取內容' if precise else '轉檔'} {number}/{len(to_convert)}：{item.source.name}")
        target = converted / str(number)
        stem = item.source.stem
        _, output = _run_tomd([str(item.source), "-o", str(target), *arguments])
        # 最後一行是整批的統計（完成幾個、輸出資料夾），一個檔一行沒有意義。
        prepared.messages += [line for line in output.splitlines() if line.strip() and "輸出資料夾：" not in line]

        produced = target / f"{stem}.md"
        if not produced.exists():
            prepared.failed.append(item.source.name)
            continue
        folder = Path(item.rel).parent if item.rel else Path()
        name = _unique_name(out, (folder / produced.name).as_posix())
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        assets = target / asset_folder_name(stem)
        if assets.is_dir() and any(assets.iterdir()):
            # 圖片資料夾要和 .md 放在一起，kb ingest start 會把它搬到 assets/ 並改好路徑。
            # 同一個資料夾裡有同名不同格式的檔案時 .md 會加上編號，圖片資料夾跟著改名，文件裡的引用一起改。
            placed = (out / name).with_name(asset_folder_name(Path(name).stem))
            if placed.name != assets.name:
                produced.write_text(produced.read_text(encoding="utf-8").replace(f"({assets.name}/", f"({placed.name}/"), encoding="utf-8")
            shutil.move(str(assets), placed)
        # 第一行記下原始檔的指紋：之後有人拿同一個檔案來，不用比內容就知道加過了（見 teamdir）。
        produced.write_text(teamdir.mark_origin(produced.read_text(encoding="utf-8"), teamdir.fingerprint(item.source)), encoding="utf-8")
        shutil.move(str(produced), out / name)
        prepared.sources.append(name)
        prepared.origins[name] = str(item.source)
        to_watch.append((out / name, cache_dir / (hashlib.sha1(str(item.source).encode("utf-8")).hexdigest() + ".json"), item.source.name))
    control.check()
    # 轉檔產生的圖片與資料夾裡帶進來的圖片，都在這裡一起檢查格式與大小。
    # 先做這一步再請模型看圖：EMF、WMF、TIFF、BMP 轉成 PNG 之後模型才看得到。
    prepared.messages += usable_images(out)
    prepared.messages += shrink_images(out)
    if precise and to_watch:
        prepared.messages += _look_at_pictures(to_watch, model, control, parallel)
    return prepared


# ---- 圖片格式 ----
# Office 文件裡常有 EMF、WMF、TIFF、BMP 這類圖片，轉檔時會原樣取出來放在「檔名_assets」資料夾。
# 知識庫只收 IMAGE_EXTENSIONS 那幾種：其他的留在 raw/ 會被當成「二進位檔」，kb ingest commit 整個擋下，
# 連同一批的其他文件也過不了，而模型沒有辦法處理檔案。所以放進知識庫之前先轉成 PNG；
# 轉不了的拿掉，並在文件裡原本的位置留一句說明。處理的是暫存區裡的複本。

_VECTOR_DPI = 144   # EMF、WMF 是向量圖，預設的 72 dpi 畫出來字太小


def _to_png(path: Path) -> Path:
    """把一張圖片另存成同名的 PNG，回傳新檔案。做不到時丟出例外。"""
    from PIL import Image

    with Image.open(path) as opened:
        try:
            opened.load(dpi=_VECTOR_DPI)   # 只有向量格式收這個參數
        except TypeError:
            opened.load()
        image = opened.convert("RGBA" if opened.mode in ("RGBA", "LA", "P") else "RGB")
    target = path.with_suffix(".png")
    number = 1
    while target.exists():
        number += 1
        target = path.with_name(f"{path.stem}-{number}.png")
    image.save(target, format="PNG", optimize=True)
    return target


def usable_images(folder: Path) -> list[str]:
    """把 folder 底下轉檔產生的圖片資料夾裡、知識庫不收的格式轉成 PNG，引用它的文件一起改。回傳要給使用者看的訊息。"""
    messages, converted = [], 0
    for assets in sorted(path for path in folder.rglob(f"*{_ASSET_FOLDER_SUFFIX}") if path.is_dir()):
        # 圖片資料夾的名稱是從文件的檔名換算來的（空白換成底線），所以用同一個規則找回文件
        document = assets.with_name(assets.name[: -len(_ASSET_FOLDER_SUFFIX)] + ".md")
        if not document.is_file():
            document = next((path for path in sorted(assets.parent.glob("*.md")) if asset_folder_name(path.stem) == assets.name), document)
        strange = [path for path in sorted(assets.iterdir()) if path.is_file() and path.suffix.lower() not in IMAGE_EXTENSIONS]
        if not strange:
            continue
        text = document.read_text(encoding="utf-8") if document.is_file() else ""
        for path in strange:
            link = f"{assets.name}/{path.name}"
            try:
                replacement = _to_png(path)
            except Exception as err:  # noqa: BLE001 - 這一張轉不了就拿掉並告訴使用者，其他照常處理
                log.info("converter: %s 轉成 PNG 沒有成功：%s", path, err)
                note = f"（原文件這裡有一張 {path.suffix.lower() or '未知格式'} 的圖，無法轉成知識庫可用的格式，沒有帶進來）"
                text = re.sub(r"!\[[^\]\n]*\]\(" + re.escape(link) + r"\)", note, text)
                messages.append(f"[警告] {document.name} 裡的圖片 {path.name} 無法轉成 PNG（{err}），這張圖沒有帶進知識庫，文件裡原本的位置留了一句說明")
            else:
                text = text.replace(f"({link})", f"({assets.name}/{replacement.name})")
                converted += 1
            path.unlink()
        if document.is_file():
            document.write_text(text, encoding="utf-8")
        if not any(assets.iterdir()):
            assets.rmdir()
    if converted:
        messages.insert(0, f"[提醒] 有 {converted} 張圖片是知識庫不收的格式（例如 EMF、WMF、TIFF），已轉成 PNG。原始檔案沒有被修改")
    return messages


# ---- 圖片大小 ----
# llm-wiki 規定知識庫裡單張圖片不能超過 1 MB，超過時 kb ingest commit 會擋下，而模型沒有辦法處理圖片。
# 所以在檔案放進知識庫之前就先把過大的圖片壓到上限以內。處理的是暫存區裡的複本，使用者的原檔不會被動到。

KB_IMAGE_LIMIT_BYTES = 1024 * 1024
_IMAGE_TARGET_BYTES = 1000 * 1024          # 留一點餘裕
_MAX_SIDE_START = 2400                      # 先把特別大的圖縮到這個邊長以內
_MIN_SIDE = 480                             # 再小就看不清楚了，到這裡還壓不下來就放棄
_SHRINK_STEP = 0.85
_JPEG_QUALITIES = (88, 80, 72, 64)
_RASTER = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _encode(image, extension: str, quality: int) -> bytes:
    buffer = io.BytesIO()
    if extension in (".jpg", ".jpeg"):
        image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
    elif extension == ".webp":
        image.save(buffer, format="WEBP", quality=quality, method=4)
    else:
        image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _shrink_one(path: Path) -> str:
    """把一張圖片壓到上限以內，檔名與格式不變（文件裡是用檔名引用的）。成功回傳空字串，做不到回傳原因。"""
    from PIL import Image

    extension = path.suffix.lower()
    with Image.open(path) as opened:
        if getattr(opened, "is_animated", False):
            return "是動畫，無法自動壓縮"
        image = opened.copy()
    if extension == ".gif":
        image = image.convert("P", palette=Image.Palette.ADAPTIVE)
    longest = max(image.size)
    scale = min(1.0, _MAX_SIDE_START / longest)
    palette_tried = False
    while True:
        side = max(1, int(longest * scale))
        resized = image if scale >= 1.0 else image.resize(
            (max(1, int(image.width * scale)), max(1, int(image.height * scale))), Image.Resampling.LANCZOS)
        qualities = _JPEG_QUALITIES if extension in (".jpg", ".jpeg", ".webp") else (0,)
        for quality in qualities:
            if extension == ".gif":
                buffer = io.BytesIO()
                resized.save(buffer, format="GIF", optimize=True)
                data = buffer.getvalue()
            else:
                data = _encode(resized, extension, quality)
            if len(data) <= _IMAGE_TARGET_BYTES:
                path.write_bytes(data)
                return ""
        if extension == ".png" and not palette_tried and resized.mode in ("RGB", "RGBA"):
            # PNG 是無失真格式，照片類的內容很難壓小。先試著減少顏色數（對截圖、圖表幾乎看不出差別）再考慮縮小尺寸。
            palette_tried = True
            reduced = resized.quantize(colors=256, method=Image.Quantize.FASTOCTREE if resized.mode == "RGBA" else Image.Quantize.MEDIANCUT)
            data = _encode(reduced, extension, 0)
            if len(data) <= _IMAGE_TARGET_BYTES:
                path.write_bytes(data)
                return ""
            image = reduced
        if side <= _MIN_SIDE:
            return f"縮到 {side} 像素仍然超過上限"
        scale *= _SHRINK_STEP


def shrink_images(folder: Path) -> list[str]:
    """把 folder 底下超過知識庫上限的圖片壓小。回傳要給使用者看的訊息。"""
    oversized = [path for path in sorted(folder.rglob("*")) if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
                 and path.stat().st_size > KB_IMAGE_LIMIT_BYTES]
    if not oversized:
        return []
    messages, shrunk, saved = [], 0, 0
    for path in oversized:
        before = path.stat().st_size
        name = path.relative_to(folder).as_posix()
        if path.suffix.lower() not in _RASTER:
            messages.append(f"[警告] {name} 有 {before // 1024} KB，超過知識庫的 1024 KB 上限，而且是無法自動壓縮的格式。引用它的文件會無法加入，請先自行縮小")
            continue
        try:
            problem = _shrink_one(path)
        except Exception as err:  # noqa: BLE001 - 圖片壞掉或格式特殊時，回報這一張，其他照常處理
            problem = f"處理時發生錯誤：{err}"
        if problem:
            messages.append(f"[警告] {name} 有 {before // 1024} KB，超過知識庫的 1024 KB 上限，自動壓縮沒有成功（{problem}）。引用它的文件會無法加入，請先自行縮小")
        else:
            shrunk += 1
            saved += before - path.stat().st_size
    if shrunk:
        messages.insert(0, f"[提醒] 有 {shrunk} 張圖片超過知識庫的 1024 KB 上限，已自動壓縮（共減少 {saved // 1024} KB）。原始檔案沒有被修改")
    return messages
