"""把使用者選的檔案整理成可以放進知識庫 raw/ 的文字檔。

- 文字檔（UTF-8）：原樣使用。
- PDF、Office 檔：用 to-markdown 技能的腳本轉成 Markdown（連同圖片資料夾）。
- 其他二進位檔、舊版 Office 格式：不處理，並說明原因。

轉檔在暫存資料夾進行，不會動到來源檔，也不會動到知識庫。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import shutil
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from .settings import ModelSettings

MODE_FAST = "fast"
MODE_PRECISE = "precise"
CONVERTIBLE = {".pdf", ".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".ppsx", ".csv"}
LEGACY = {".xls": ".xlsx", ".xlsb": ".xlsx", ".ppt": ".pptx", ".pps": ".pptx", ".doc": ".docx", ".rtf": ".docx"}
MAX_TEXT_BYTES = 20 * 1024 * 1024
MAX_FILES = 200
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
_SNIFF_BYTES = 8192
_tomd_lock = threading.Lock()


@dataclass
class Item:
    source: Path
    kind: str  # "text" 原樣使用；"convert" 需要轉檔；"skip" 不處理
    reason: str = ""


@dataclass
class Prepared:
    """準備好的檔案都在 folder 裡，檔名就是要放進 raw/ 的名稱。"""
    folder: Path
    sources: list[str] = field(default_factory=list)   # 要入庫的來源檔（相對於 folder）
    messages: list[str] = field(default_factory=list)  # 要讓使用者看到的訊息（轉檔的檢查結果、略過的原因）
    failed: list[str] = field(default_factory=list)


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


def classify(path: Path) -> Item:
    extension = path.suffix.lower()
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
                    items.append(classify(Path(folder) / name))
                    if len(items) >= MAX_FILES:
                        return items
        elif path.is_file():
            items.append(classify(path))
        else:
            items.append(Item(path, "skip", "找不到這個檔案或資料夾"))
    return items


def tomd_available() -> tuple[bool, str]:
    script = paths.tomd_dir() / "scripts" / "to_markdown.py"
    if script.exists():
        return True, ""
    return False, f"找不到轉檔工具（to-markdown）。預期位置：{paths.tomd_dir()}。開發環境請用環境變數 DESKA_TOMD 指到 MySkill_Repo 的 to-markdown 資料夾"


def _run_tomd(arguments: list[str], api_key: str) -> tuple[int, str]:
    """在同一個行程內執行 to-markdown 的進入點（打包後沒有獨立的 python 可以呼叫）。
    它用 sys.argv 讀參數、用 print 回報，所以執行期間要獨佔這兩樣東西。"""
    scripts = str(paths.tomd_dir() / "scripts")
    output = io.StringIO()
    with _tomd_lock:
        saved_argv, saved_key = sys.argv, os.environ.get("TOMD_API_KEY")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        try:
            module = importlib.import_module("to_markdown")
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
    """同一批裡檔名相同（來自不同資料夾）時加上編號，避免互相覆蓋。"""
    candidate, index = name, 2
    stem, suffix = Path(name).stem, Path(name).suffix
    while (folder / candidate).exists():
        candidate = f"{stem}-{index}{suffix}"
        index += 1
    return candidate


def prepare(items: list[Item], work_dir: Path, mode: str, model: ModelSettings) -> Prepared:
    """把一批檔案準備到 work_dir/raw。轉檔失敗的檔案列在 failed，其他檔案照常進行。"""
    out = work_dir / "raw"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    prepared = Prepared(folder=out)

    for item in items:
        if item.kind == "skip":
            prepared.messages.append(f"[略過] {item.source.name}：{item.reason}")
        elif item.kind == "text":
            name = _unique_name(out, item.source.name)
            shutil.copyfile(item.source, out / name)
            prepared.sources.append(name)

    to_convert = [item for item in items if item.kind == "convert"]
    if not to_convert:
        return prepared
    available, problem = tomd_available()
    if not available:
        prepared.failed += [item.source.name for item in to_convert]
        prepared.messages.append(f"[失敗] {problem}")
        return prepared

    converted = work_dir / "converted"
    if converted.exists():
        shutil.rmtree(converted)
    arguments = [*(str(item.source) for item in to_convert), "-o", str(converted), "--mode", mode]
    api_key = ""
    if mode == MODE_PRECISE:
        arguments += ["--config", str(_vision_config(model, work_dir))]
        api_key = model.api_key
    else:
        # 快速方式不需要設定檔；給一個空的，避免讀到技能資料夾裡使用者自己的 config.json。
        empty = work_dir / "tomd-config.json"
        empty.write_text("{}", encoding="utf-8")
        arguments += ["--config", str(empty)]
    _, log = _run_tomd(arguments, api_key)
    prepared.messages += [line for line in log.splitlines() if line.strip()]

    for item in to_convert:
        produced = converted / f"{item.source.stem}.md"
        if not produced.exists():
            prepared.failed.append(item.source.name)
            continue
        name = _unique_name(out, produced.name)
        shutil.move(str(produced), out / name)
        assets = converted / f"{item.source.stem}_assets"
        if assets.is_dir():
            # 圖片資料夾要和 .md 放在一起，kb ingest start 會把它搬到 assets/ 並改好路徑。
            shutil.move(str(assets), out / assets.name)
        prepared.sources.append(name)
    return prepared
