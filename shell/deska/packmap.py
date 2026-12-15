"""整包一起看的來源（例如一包程式碼）：產生「套件地圖」、先分好組、檢查模型交回的分工。

這裡的事都由程式做，不用模型：
- 建議要不要當成整包：看程式碼檔佔多少。
- 套件地圖：檔案清單、誰引用誰、每個檔案定義了什麼、可能的進入點。它會存成一份來源放進 raw/，概觀頁引用它。
- 先分組：同名的 .c 與 .h 一組，同一個資料夾的小檔案併在一起。模型規劃時可以調整。
- 檢查分工：每個檔案都要剛好分到一組。不合格就報錯，不會改用別的分法。
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

CODE_EXTENSIONS = {
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".cs",
    ".kt", ".swift", ".s", ".asm", ".v", ".sv", ".vhd", ".dts", ".dtsi", ".sh", ".bat", ".ps1", ".cmake", ".mk",
}
_C_FAMILY = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh"}
_SCRIPT = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
_MARKDOWN = {".md", ".markdown"}
SUGGEST_MIN_CODE_FILES = 2
SUGGEST_CODE_RATIO = 0.5
GROUP_MAX_FILES = 6
GROUP_MAX_LINES = 3000
MAX_FLOWS = 3
_MAX_NAMES_PER_FILE = 40
_MAX_HEADINGS_PER_FILE = 30
_PAGE_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*$")

_C_INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]')
_PY_IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))")
_JS_IMPORT = re.compile(r"""(?:from\s+|require\(\s*|import\s+)['"]([^'"]+)['"]""")
_C_FUNCTION = re.compile(r"^(?!\s)(?!(?:if|for|while|switch|return|else|typedef|do|case)\b)[A-Za-z_][\w\s\*]*?\b([A-Za-z_]\w*)\s*\([^;]*$")
_C_ENTRY_MACRO = re.compile(r"^\s*(module_init|module_exit|module_\w+_driver|late_initcall|device_initcall|subsys_initcall)\s*\(\s*(\w+)")
_PY_DEF = re.compile(r"^(?:async\s+)?(?:def|class)\s+(\w+)")
_JS_DEF = re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class)\s+(\w+)")
_GO_DEF = re.compile(r"^func\s+(?:\([^)]*\)\s*)?(\w+)")
_RS_DEF = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)")
_MD_HEADING = re.compile(r"^(#{1,2})\s+(.+?)\s*$")


class PlanError(Exception):
    """模型交回的分工不合格。訊息寫明哪裡不對。"""


def is_code(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() in CODE_EXTENSIONS or PurePosixPath(name).name in ("Makefile", "Kconfig", "CMakeLists.txt")


def suggest_bundle(names: list[str]) -> tuple[bool, str]:
    """要不要預先選「整包一起看」。names 是會入庫的來源檔名。回傳（建議, 給使用者看的原因）。"""
    code = [name for name in names if is_code(name)]
    if len(code) >= SUGGEST_MIN_CODE_FILES and len(code) >= len(names) * SUGGEST_CODE_RATIO:
        return True, f"這批有 {len(code)} 個程式碼檔，已先幫你選這一項"
    return False, ""


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _scan(name: str, lines: list[str]) -> tuple[list[str], list[str], list[str]]:
    """一個檔案 →（引用到的名稱, 定義的名稱或章節, 可能的進入點）。都是靠樣式比對的粗略結果，給模型當線索用。"""
    extension = PurePosixPath(name).suffix.lower()
    refs: list[str] = []
    names: list[str] = []
    entries: list[str] = []
    for line in lines:
        if extension in _C_FAMILY:
            if match := _C_INCLUDE.match(line):
                refs.append(match[1])
            elif match := _C_ENTRY_MACRO.match(line):
                entries.append(f"{match[1]}({match[2]})")
            elif (match := _C_FUNCTION.match(line)) and not line.rstrip().endswith(";"):
                names.append(match[1])
                if match[1] == "main" or match[1].endswith("_probe"):
                    entries.append(match[1])
        elif extension == ".py":
            if match := _PY_IMPORT.match(line):
                refs.append((match[1] or match[2]).split(".")[-1])
            elif match := _PY_DEF.match(line):
                names.append(match[1])
            elif line.startswith("if __name__"):
                entries.append("__main__")
        elif extension in _SCRIPT:
            refs.extend(PurePosixPath(found).name for found in _JS_IMPORT.findall(line) if found.startswith("."))
            if match := _JS_DEF.match(line):
                names.append(match[1])
        elif extension == ".go":
            if match := _GO_DEF.match(line):
                names.append(match[1])
                if match[1] == "main":
                    entries.append("main")
        elif extension == ".rs":
            if match := _RS_DEF.match(line):
                names.append(match[1])
                if match[1] == "main":
                    entries.append("main")
        elif extension in _MARKDOWN:
            if (match := _MD_HEADING.match(line)) and len(names) < _MAX_HEADINGS_PER_FILE:
                names.append(match[2])
    return refs, names, entries


def build_map(raw_dir: Path, sources: list[str]) -> str:
    """產生套件地圖（Markdown）。sources 是相對於 raw_dir 的路徑。"""
    by_base: dict[str, list[str]] = {}
    for name in sources:
        by_base.setdefault(PurePosixPath(name).name, []).append(name)
        by_base.setdefault(PurePosixPath(name).stem, []).append(name)
    rows, edges, defined, entries = [], [], [], []
    for name in sources:
        lines = _read_lines(raw_dir / name)
        refs, names, found_entries = _scan(name, lines)
        rows.append(f"| raw/{name} | {len(lines)} |")
        targets: list[str] = []
        for ref in refs:
            for target in by_base.get(PurePosixPath(ref).name, []) or by_base.get(ref, []):
                if target != name and target not in targets:
                    targets.append(target)
        if PurePosixPath(name).suffix.lower() in _MARKDOWN | {".txt"}:
            # 文件沒有 include：改看內文有沒有提到同一批其他檔案的檔名。
            text = "\n".join(lines)
            targets.extend(other for other in sources if other != name and other not in targets and PurePosixPath(other).name in text)
        if targets:
            edges.append(f"- raw/{name} 引用：{'、'.join(f'raw/{target}' for target in targets)}")
        if names:
            shown = names[:_MAX_NAMES_PER_FILE]
            more = f"…（另有 {len(names) - len(shown)} 個）" if len(names) > len(shown) else ""
            defined.append(f"- raw/{name}：{'、'.join(shown)}{more}")
        entries.extend(f"- raw/{name}：{entry}" for entry in found_entries)
    return "\n".join([
        "# 套件地圖",
        "",
        "這份地圖由 Deska 自動產生，列出這一批一起加入的檔案之間的關係。內容靠樣式比對取得，可能有遺漏。",
        "",
        "## 1. 檔案清單",
        "",
        "| 檔案 | 行數 |",
        "| --- | --- |",
        *rows,
        "",
        "## 2. 引用關係",
        "",
        *(edges or ["（沒有偵測到檔案之間的引用）"]),
        "",
        "## 3. 各檔案定義的名稱",
        "",
        *(defined or ["（沒有偵測到）"]),
        "",
        "## 4. 可能的進入點",
        "",
        *(entries or ["（沒有偵測到）"]),
        "",
    ])


def pre_group(raw_dir: Path, sources: list[str]) -> list[list[str]]:
    """固定規則的分組：同資料夾、同主檔名的檔案（例如 i2c.c 與 i2c.h）一定同組；同資料夾的小組再併在一起，直到檔案數或行數到上限。"""
    pairs: dict[tuple[str, str], list[str]] = {}
    for name in sorted(sources):
        path = PurePosixPath(name)
        pairs.setdefault((str(path.parent), path.stem), []).append(name)
    sizes = {name: len(_read_lines(raw_dir / name)) for name in sources}
    groups: list[list[str]] = []
    current: list[str] = []
    current_dir = None
    for (folder, _), files in pairs.items():
        fits = (current and folder == current_dir and len(current) + len(files) <= GROUP_MAX_FILES
                and sum(sizes[name] for name in current + files) <= GROUP_MAX_LINES)
        if fits:
            current.extend(files)
        else:
            if current:
                groups.append(current)
            current, current_dir = list(files), folder
    if current:
        groups.append(current)
    return groups


def _strip_raw(value: Any) -> str:
    text = str(value).strip().replace("\\", "/")
    return text[len("raw/"):] if text.startswith("raw/") else text


def validate_plan(plan: Any, sources: list[str]) -> dict[str, Any]:
    """檢查模型交回的分工，回傳整理過的版本（檔名不含 raw/）。不合格丟出 PlanError。"""
    if not isinstance(plan, dict) or not isinstance(plan.get("groups"), list) or not plan["groups"]:
        raise PlanError("分工表沒有任何一組")
    expected = set(sources)
    seen: dict[str, int] = {}
    groups = []
    for number, group in enumerate(plan["groups"], start=1):
        files = [_strip_raw(item) for item in group.get("files", [])] if isinstance(group, dict) else []
        if not files:
            raise PlanError(f"第 {number} 組沒有檔案")
        for name in files:
            if name not in expected:
                raise PlanError(f"第 {number} 組的 raw/{name} 不在這一批檔案裡")
            if name in seen:
                raise PlanError(f"raw/{name} 同時出現在第 {seen[name]} 組與第 {number} 組，每個檔案只能在一組")
            seen[name] = number
        groups.append({"name": str(group.get("name") or f"第 {number} 組").strip(), "files": files, "focus": str(group.get("focus") or "").strip()})
    missing = sorted(expected - set(seen))
    if missing:
        raise PlanError(f"這些檔案沒有被分到任何一組：{'、'.join(f'raw/{name}' for name in missing)}")
    shared = []
    for item in plan.get("shared") or []:
        page, owner = str(item.get("page", "")).strip(), item.get("group")
        if not _PAGE_ID.match(page):
            raise PlanError(f"共用主題「{item.get('topic', '')}」的頁面代號「{page}」不合格，要寫成 分類/名稱（小寫英數與連字號）")
        if not isinstance(owner, int) or not 1 <= owner <= len(groups):
            raise PlanError(f"共用主題「{item.get('topic', '')}」的負責組別要是 1 到 {len(groups)} 的整數")
        shared.append({"topic": str(item.get("topic", "")).strip(), "page": page, "group": owner})
    flows = [{"title": str(item.get("title", "")).strip(), "start": str(item.get("start", "")).strip(), "hint": str(item.get("hint", "")).strip()}
             for item in plan.get("flows") or [] if str(item.get("title", "")).strip()]
    if len(flows) > MAX_FLOWS:
        raise PlanError(f"流程走查最多 {MAX_FLOWS} 條，目前有 {len(flows)} 條")
    return {"groups": groups, "shared": shared, "flows": flows}
