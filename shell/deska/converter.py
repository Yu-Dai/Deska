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
import json
import logging
import os
import re
import shutil
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import paths
from .notes import modelclient
from .settings import ModelSettings

log = logging.getLogger(__name__)

MODE_FAST = "fast"
MODE_PRECISE = "precise"
CONVERTIBLE = {".pdf", ".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".ppsx", ".csv"}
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


@dataclass
class Control:
    """轉檔期間讓呼叫的人知道進度、中途停下。兩個回報函式都必須立刻返回。"""
    progress: Callable[[str], None] = lambda step: None    # 換了一個檔案
    activity: Callable[[str], None] = lambda text: None    # 同一個檔案裡的小進度（請模型看第幾張圖、模型在做什麼）
    cancel: modelclient.Cancel = field(default_factory=modelclient.Cancel)

    def check(self) -> None:
        if self.cancel.stopped:
            raise ConversionStopped()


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
    return Item(path, "skip", "不是 UTF-8 文字檔，也不是可以轉檔的格式（PDF、docx、xlsx、pptx、csv）")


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


def _vision_client(vision: Any, model: ModelSettings, control: Control) -> type:
    """精準方式請模型看圖時，改用 Deska 自己連模型的方式（notes.modelclient），不用轉檔工具內建的那一個。
    這樣和問答、入庫、整理筆記用的是同一份模型設定：思考程度、最大輸出長度、等待秒數都照設定頁，
    不經過系統的代理伺服器，回應用串流讀（看得到模型在做什麼），而且可以中途停下。"""

    class Client(vision.Client):
        def __init__(self, config: dict[str, Any]) -> None:
            super().__init__(config)
            self._asked = 0

        def ask(self, prompt: str, data: bytes, mime: str) -> str:
            control.check()
            self._asked += 1
            head = f"請模型看第 {self._asked} 張圖"
            control.activity(head)
            data, mime = vision._shrink(data, mime, self.max_side)
            picture = {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"}}

            def report(activity: dict[str, Any]) -> None:
                parts = [_STAGE_TEXT.get(activity.get("stage", ""), "")]
                if activity.get("thinking"):
                    parts.append(f"思考 {activity['thinking']} 字")
                if activity.get("reply"):
                    parts.append(f"已寫 {activity['reply']} 字")
                control.activity(f"{head}（{'、'.join(part for part in parts if part)}）")

            try:
                return modelclient.chat(model, [{"role": "user", "content": [{"type": "text", "text": prompt}, picture]}],
                                        on_activity=report, cancel=control.cancel)
            except modelclient.Cancelled:
                raise ConversionStopped() from None
            except modelclient.ModelError as err:
                # 轉檔工具認得這種錯誤：這張圖記成警告，繼續下一張；連續幾張都失敗才不再問。
                raise vision.VisionError(str(err)) from err

    return Client


def _run_tomd(arguments: list[str], api_key: str, model: ModelSettings | None = None, control: Control | None = None) -> tuple[int, str]:
    """在同一個行程內執行 to-markdown 的進入點（打包後沒有獨立的 python 可以呼叫）。
    它用 sys.argv 讀參數、用 print 回報，所以執行期間要獨佔這兩樣東西。
    給了 model 與 control 時，請模型看圖的部分換成 Deska 自己的連線方式（見 _vision_client）。"""
    scripts = str(paths.tomd_dir() / "scripts")
    output = io.StringIO()
    with _tomd_lock:
        saved_argv, saved_key = sys.argv, os.environ.get("TOMD_API_KEY")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        vision = original_client = None
        try:
            module = importlib.import_module("to_markdown")
            if model is not None and control is not None:
                vision = module.vision
                original_client, vision.Client = vision.Client, _vision_client(vision, model, control)
            sys.argv = ["to_markdown.py", *arguments]
            if api_key:
                os.environ["TOMD_API_KEY"] = api_key
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                try:
                    code = module.main()
                except SystemExit as stop:
                    code = stop.code if isinstance(stop.code, int) else 1
        except Exception as err:  # noqa: BLE001 - 轉檔工具的任何錯誤都要變成給使用者看的訊息
            return 1, f"{output.getvalue()}\n[失敗] 轉檔工具發生錯誤：{err!r}"
        finally:
            if vision is not None:
                vision.Client = original_client
            sys.argv = saved_argv
            if saved_key is None:
                os.environ.pop("TOMD_API_KEY", None)
            else:
                os.environ["TOMD_API_KEY"] = saved_key
    return int(code or 0), output.getvalue()


def precise_ready(model: ModelSettings) -> tuple[bool, str]:
    if not model.is_configured:
        return False, "還沒設定模型"
    if not model.supports_images:
        return False, "設定頁標示這個模型看不懂圖片。精準方式要請模型描述圖片"
    return True, ""


def _vision_config(model: ModelSettings, folder: Path) -> Path:
    """精準方式用 Deska 的模型設定。金鑰不寫進這個檔案，改用環境變數交給轉檔工具。"""
    config = {"vision": {
        "base_url": model.base_url, "model": model.model, "api_key": "",
        "api_key_header": model.api_key_header or "Authorization",
        "api_key_prefix": "" if model.api_key_header else "Bearer ",
    }}
    target = folder / "tomd-config.json"
    target.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return target


def _unique_name(folder: Path, name: str) -> str:
    """同一批裡路徑相同時加上編號，避免互相覆蓋。name 可以含子資料夾。"""
    candidate, index = name, 2
    relative = Path(name)
    while (folder / candidate).exists():
        candidate = relative.with_name(f"{relative.stem}-{index}{relative.suffix}").as_posix()
        index += 1
    return candidate


_VISION_CACHE = "vision_cache.json"   # 轉檔工具放在圖片資料夾裡的紀錄：哪張圖模型已經描述過、寫了什麼


def prepare(items: list[Item], work_dir: Path, mode: str, model: ModelSettings, control: Control | None = None) -> Prepared:
    """把一批檔案準備到 work_dir/raw。轉檔失敗的檔案列在 failed，其他檔案照常進行。
    要轉檔的檔案一個一個轉：每換一個檔案回報一次進度，也在這時候看使用者有沒有按停止（丟出 ConversionStopped）。"""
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
    if precise:
        config, api_key = _vision_config(model, work_dir), model.api_key or "-"   # 轉檔工具要求有金鑰才肯開始；實際連線用的是設定頁的
    else:
        # 快速方式不需要設定檔；給一個空的，避免讀到技能資料夾裡使用者自己的 config.json。
        config, api_key = work_dir / "tomd-config.json", ""
        config.write_text("{}", encoding="utf-8")
    # 模型描述過的圖記在這裡，留在工作區：停止後再繼續、或重試時，同一張圖不用再問一次。
    cache_dir = work_dir / "vision-cache"

    for number, item in enumerate(to_convert, start=1):
        control.check()
        control.progress(f"轉檔 {number}/{len(to_convert)}：{item.source.name}" + ("（精準方式，會請模型看圖）" if precise else ""))
        target = converted / str(number)
        stem = item.source.stem
        saved = cache_dir / (hashlib.sha1(str(item.source).encode("utf-8")).hexdigest() + ".json")
        if precise and saved.is_file():
            (target / f"{stem}_assets").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(saved, target / f"{stem}_assets" / _VISION_CACHE)
        try:
            _, log = _run_tomd([str(item.source), "-o", str(target), "--mode", mode, "--config", str(config)], api_key,
                               model if precise else None, control if precise else None)
        finally:
            # 這個檔不是圖片，不能跟著進知識庫；被停下來時也要收好。
            cache = target / f"{stem}_assets" / _VISION_CACHE
            if cache.is_file():
                cache_dir.mkdir(exist_ok=True)
                shutil.move(str(cache), saved)
        # 最後一行是整批的統計（完成幾個、輸出資料夾），一個檔一行沒有意義。
        prepared.messages += [line for line in log.splitlines() if line.strip() and "輸出資料夾：" not in line]

        produced = target / f"{stem}.md"
        if not produced.exists():
            prepared.failed.append(item.source.name)
            continue
        folder = Path(item.rel).parent if item.rel else Path()
        name = _unique_name(out, (folder / produced.name).as_posix())
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        assets = target / f"{stem}_assets"
        if assets.is_dir() and any(assets.iterdir()):
            # 圖片資料夾要和 .md 放在一起，kb ingest start 會把它搬到 assets/ 並改好路徑。
            # 同一個資料夾裡有同名不同格式的檔案時 .md 會加上編號，圖片資料夾跟著改名，文件裡的引用一起改。
            placed = (out / name).with_name(Path(name).stem + "_assets")
            if placed.name != assets.name:
                produced.write_text(produced.read_text(encoding="utf-8").replace(f"({assets.name}/", f"({placed.name}/"), encoding="utf-8")
            shutil.move(str(assets), placed)
        shutil.move(str(produced), out / name)
        prepared.sources.append(name)
        prepared.origins[name] = str(item.source)
    control.check()
    # 轉檔產生的圖片與資料夾裡帶進來的圖片，都在這裡一起檢查格式與大小。
    prepared.messages += usable_images(out)
    prepared.messages += shrink_images(out)
    return prepared


# ---- 圖片格式 ----
# Office 文件裡常有 EMF、WMF、TIFF、BMP 這類圖片，轉檔時會原樣取出來放在「檔名_assets」資料夾。
# 知識庫只收 IMAGE_EXTENSIONS 那幾種：其他的留在 raw/ 會被當成「二進位檔」，kb ingest commit 整個擋下，
# 連同一批的其他文件也過不了，而模型沒有辦法處理檔案。所以放進知識庫之前先轉成 PNG；
# 轉不了的拿掉，並在文件裡原本的位置留一句說明。處理的是暫存區裡的複本。

_ASSET_FOLDER_SUFFIX = "_assets"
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
        document = assets.with_name(assets.name[: -len(_ASSET_FOLDER_SUFFIX)] + ".md")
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
