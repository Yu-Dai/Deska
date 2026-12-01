"""知識庫掛載的管理。全部透過 llm-wiki 的 kb 指令完成，這裡不自己改設定檔的內容。"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass

from . import paths

COMMAND_TIMEOUT_SECONDS = 120
_CREATE_NO_WINDOW = 0x08000000
_ENTRY = re.compile(r"^- (?P<name>.+?)  (?P<kind>本機|共享|無效)  (?P<rest>.+)$")
_DETAIL = re.compile(r"^(?P<target>.+?)  （(?P<title>.*)，機密等級 (?P<level>\w+)）$")
_SECTION_ENABLED = "已掛載"
_SECTION_DISABLED = "已停用"
_UNKNOWN_NAME = "（代號不明）"
_PROBLEM_PREFIX = "[有問題] "


@dataclass
class KnowledgeBase:
    name: str
    kind: str  # "local" 本機資料夾；"shared" 共享儲存庫
    target: str
    title: str
    confidentiality: str
    enabled: bool
    problem: str
    note: str

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class KbResult:
    ok: bool
    message: str


def ensure_config() -> None:
    """kb 指定 --config 時不會自動建立設定檔，所以由這裡建立空的。"""
    config = paths.wiki_config_file()
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"max_confidentiality": "internal", "knowledge_bases": []}, indent=2) + "\n", encoding="utf-8")


def _run(*args: str) -> KbResult:
    node = paths.node_exe()
    script = paths.kb_cli_script()
    if not node or not script.exists():
        return KbResult(False, f"找不到知識庫工具（llm-wiki）。預期位置：{script}")
    ensure_config()
    try:
        done = subprocess.run(  # noqa: S603 - 內附的 node 與固定的腳本，參數以清單傳遞，不經過 shell
            [node, str(script), "--config", str(paths.wiki_config_file()), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return KbResult(False, "知識庫工具沒有在時限內完成。共享資料夾可能連不上，請確認網路後再試")
    output = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
    return KbResult(done.returncode == 0, output)


def parse_mount_list(text: str) -> list[KnowledgeBase]:
    """解析 kb mount list 的輸出。認不得的行直接略過，不會讓清單整個失敗。"""
    found: list[KnowledgeBase] = []
    enabled = True
    for line in text.splitlines():
        if line.startswith(_SECTION_ENABLED):
            enabled = True
        elif line.startswith(_SECTION_DISABLED):
            enabled = False
        elif line.startswith("- "):
            entry = _ENTRY.match(line)
            if not entry:
                continue
            detail = _DETAIL.match(entry["rest"])
            name = entry["name"]
            found.append(KnowledgeBase(
                name="" if name == _UNKNOWN_NAME else name,
                kind="shared" if entry["kind"] == "共享" else "local",
                target=(detail["target"] if detail else entry["rest"]).strip(),
                title=detail["title"] if detail else "",
                confidentiality=detail["level"] if detail else "",
                enabled=enabled, problem="", note="",
            ))
        elif line.startswith("    ") and found:
            extra = line.strip()
            if extra.startswith(_PROBLEM_PREFIX):
                found[-1].problem = extra[len(_PROBLEM_PREFIX):]
            else:
                found[-1].note = extra
    return found


def list_knowledge_bases() -> tuple[list[KnowledgeBase], str]:
    """回傳（清單, 錯誤訊息）。成功時錯誤訊息是空字串。"""
    result = _run("mount", "list")
    if not result.ok:
        return [], result.message
    return parse_mount_list(result.message), ""


def mounted_summary() -> str:
    """已掛載知識庫的清單，一行一個。啟動 Agent 服務時放進系統提示，模型就不用每個問題都先查一次有哪些知識庫。"""
    found, error = list_knowledge_bases()
    if error:
        return ""
    return "\n".join(f"- {kb.name}：{kb.title}" for kb in found if kb.enabled and kb.name and not kb.problem)


def add(path: str, trust: bool = False) -> KbResult:
    target = path.strip().strip('"')
    if not target:
        return KbResult(False, "請填入知識庫資料夾，或共享資料夾上 .git 結尾的路徑")
    return _run("mount", "add", target, *(["--trust"] if trust else []))


def set_enabled(target: str, enabled: bool) -> KbResult:
    return _run("mount", "enable" if enabled else "disable", target)


def remove(target: str) -> KbResult:
    return _run("mount", "remove", target)
