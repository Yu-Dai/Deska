"""「加入我的知識庫」的背景流程：轉檔 → 在獨立的 git worktree 入庫 → 等使用者確認後合併。

整個流程不碰知識庫的主工作區（問答正在讀的那一份），直到使用者按下合併。
合併只做快轉（fast-forward）；主工作區在這段期間被別的方式改過時不會硬合，改請使用者決定。

每一份來源先由一段對話寫入頁面，再由另外的對話一頁一頁對照原文檢查。排順序、派工，以及不需要模型判斷的步驟（見 briefs.py）由這裡的程式負責。

同一筆工作裡的來源會同時進行（數量由設定決定）：
- 每一份來源（整包時是每一組）有自己的草稿工作區，寫入與檢查都在那裡做，彼此看不到對方。
- 做完一份就「併入」這筆工作的整合工作區：在那裡重新走一次 kb ingest start → 放進頁面 → kb ingest commit。
  索引、搜尋索引、來源紀錄都是 kb 在整合工作區產生的，所以不會有合併衝突。頁面沒有和別人重疊時，併入不需要模型。
- 兩份來源改到同一頁時，由模型把兩個版本合成一頁。
- 全部併入後做一次總檢查：找重複的頁面、補上彼此的連結。

整包一起看的來源（例如程式碼）在最前面多一步「規劃」：程式先產生套件地圖，模型讀地圖寫概觀頁並排出分工，之後各組照分工同時進行。

整合工作區裡一份來源一筆 commit，所以工作被停止或 Deska 被關掉之後，已併入的來源都還在，可以從剩下的接著做。
"""
from __future__ import annotations

import collections
import contextlib
import json
import logging
import os
import queue
import secrets
import hashlib
import re
import shutil
import subprocess
import threading
import time
import urllib.error
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from . import briefs, converter, kbmanager, packmap, paths, removal, sourcelist
from .client import AgentClient, ApiError
from .service import AgentService, ServiceError, build_ingest_env
from .settings import Settings

log = logging.getLogger("deska")

STATE_QUEUED = "queued"
STATE_CONVERTING = "converting"
STATE_WORKING = "working"
STATE_STOPPED = "stopped"    # 使用者按了停止，或 Deska 關閉時還在進行。可以繼續或放棄
STATE_READY = "ready"        # 入庫完成，等使用者決定要不要合併
STATE_FAILED = "failed"      # 沒有任何一份來源成功。可以重試或放棄
STATE_MERGED = "merged"
STATE_DISCARDED = "discarded"
STATE_UNCHANGED = "unchanged"  # 再加入同一批檔案，但內容都和知識庫裡現有的一樣：沒有東西要整理，直接結束
ACTIVE_STATES = (STATE_QUEUED, STATE_CONVERTING, STATE_WORKING)
FINAL_STATES = (STATE_MERGED, STATE_DISCARDED, STATE_UNCHANGED)
MAX_PARALLEL_LIMIT = 5
# 一筆工作裡同時進行幾份來源（設定可調 1 到 5），以及所有工作加起來同時最多幾份。
PER_KB_DEFAULT = 3
TOTAL_WORKER_LIMIT = 8
# 總檢查一次看幾頁：一段對話讀太多頁，品質會下降。
REVIEW_BATCH_PAGES = 30
PLAN_PEEK_FILES = 6
KIND_SOURCE = "source"
KIND_MAP = "map"        # 整包的套件地圖（規劃時處理，產出概觀頁）
KIND_FLOW = "flow"      # 整包的流程走查
KIND_REVIEW = "review"  # 總檢查
KIND_REMOVE = "remove"  # 把一份來源從知識庫移除
KIND_MERGE = "merge"    # 把共享位置的變更合併進來
MERGE_NAME = "合併共享位置的變更"
STOP_BY_USER = "你按了停止"
STOP_BY_SHUTDOWN = "Deska 上次關閉時這筆工作還在進行"
GIT_TIMEOUT_SECONDS = 120
KB_TIMEOUT_SECONDS = 300
REPORT_CHARS = 1200
# 模型回應到一半中斷（網路或閘道的問題）時，接續同一段對話再試幾次。接續不會重做已經完成的步驟。
# commit 沒通過時，另外開幾次全新的短對話修正（每次只有錯誤訊息與問題頁面）。
FIX_ROUNDS = 2
_COMMIT_CALL = re.compile(r"\bingest\s+commit\b")
ERROR_RESUMES = 2
# 重試前先等幾秒（第 1 次、第 2 次）：端點忙碌或限流時，馬上再送通常還是失敗。
RESUME_DELAYS = (2.0, 8.0)
RETRY_NOTE_CHARS = 200
# 模型目前在做什麼（給介面顯示）。
MODEL_WAITING, MODEL_THINKING, MODEL_WRITING, MODEL_CALLING, MODEL_TOOL, MODEL_RETRY = "waiting", "thinking", "writing", "calling", "tool", "retry"
_DELTA_STATES = {"reasoning.delta": MODEL_THINKING, "text.delta": MODEL_WRITING, "toolcall.delta": MODEL_CALLING}
THINKING_TAIL_CHARS = 160
PROGRESS_NOTIFY_SECONDS = 1.0
SLOW_NOTIFY_SECONDS = 0.5
SESSION_KEEP_DAYS = 7
TROUBLE_CHARS = 700
_INGEST_STATE_FILE = ".kb/ingest-state.json"
_PROVENANCE_FILE = ".kb/provenance.json"
# 來源之前處理過時，和知識庫裡現有的版本比對的結果。
CHANGE_UPDATED = "updated"
# kb ingest start 說「內容沒有變」時輸出裡會有這句（llm-wiki 的 src/core/ingest.js）。
_KB_SAME_MARK = "內容沒有變"
# kb ingest commit 說一頁都沒寫時的訊息（llm-wiki 的 src/core/ingest.js finalize）。
_NO_PAGE_MARK = "wiki/ 沒有任何變更"
_CREATE_NO_WINDOW = 0x08000000

FINISH_REASONS = {
    "done": "模型說做完了，但沒有完成 commit（已經交回去修正過，仍然沒有通過）",
    "max_steps": "模型用完了步數還沒做完",
    "timeout": "超過時間上限",
    "token_budget": "用量達到上限",
    "error": "模型端發生錯誤",
    "raw_rejected": "頁面寫好了，但 raw/ 裡有知識庫不接受的檔案，kb ingest commit 沒有通過。這不是改頁面能解決的，所以沒有交給模型修正",
    "commit_rejected": f"頁面寫好了，但沒有通過 kb ingest commit 的檢查（另開對話修正了 {FIX_ROUNDS} 次，仍然沒有通過）",
    "early_commit": "接力整理時，模型還沒讀完全部內容就執行了 kb ingest commit",
}


@dataclass
class SourceResult:
    name: str
    ok: bool = False
    pages_added: list[str] = field(default_factory=list)
    pages_modified: list[str] = field(default_factory=list)
    author_report: str = ""
    checker_report: str = ""
    error: str = ""
    kind: str = KIND_SOURCE
    # 併入時和別的來源寫到同一頁、由模型合成一頁的頁面。
    merged: list[str] = field(default_factory=list)
    # 這份來源之前處理過、這次內容有更新時是 CHANGE_UPDATED：只改受影響的頁面，不是重新寫一遍。
    change: str = ""
    pages_deleted: list[str] = field(default_factory=list)   # 移除來源時刪掉的頁面
    # 沒成功，但模型寫到一半的頁面有留一份：可以「手動處理」，自己改完再檢查提交。
    rescue: bool = False


@dataclass
class Job:
    id: str
    kb_name: str
    kb_title: str
    kb_root: str
    inputs: list[str]
    mode: str
    vision_parallel: int = converter.VISION_PARALLEL_DEFAULT   # 精準轉檔時同時請模型看幾張圖
    # 正在手動處理的那一份來源：name、error（檢查擋下的原因）、folder（要改的檔案在哪裡）、pages、start。空的代表沒有。
    rescue: dict[str, Any] = field(default_factory=dict)
    state: str = STATE_QUEUED
    step: str = "排隊中"
    # 讓使用者看得出來還在動：目前這一步從什麼時候開始、模型最近做了什麼。
    step_started_at: float = 0.0
    activity: str = ""
    messages: list[str] = field(default_factory=list)
    sources: list[SourceResult] = field(default_factory=list)
    branch: str = ""
    worktree: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    # 還沒處理的來源（放進 raw/ 之後的相對路徑）。一份來源一筆 commit，所以中斷後從這裡接著做就好。
    pending: list[str] = field(default_factory=list)
    prepared: bool = False       # 檔案是否已經檢查並轉檔完成
    stop_reason: str = ""        # 為什麼停下來（給使用者看）
    queue_note: str = ""         # 排隊中的說明，例如前面還有幾個
    bundle: bool = False         # 整包一起看（先規劃再分組進行）
    # 整包的規劃結果：map（套件地圖的檔名）、overview（概觀頁代號）、groups、shared、flows。
    plan: dict[str, Any] = field(default_factory=dict)
    # 目前同時在進行的每一項（給介面顯示）：label、phase、source、activity、started_at。
    workers: list[dict[str, Any]] = field(default_factory=list)
    reviewed: bool = False       # 總檢查做過了
    # 給介面顯示：目前在哪個階段（放在進度前面），以及還沒開始的那些在等什麼。
    stage_note: str = ""
    wait_note: str = ""
    failed_inputs: list[str] = field(default_factory=list)   # 這次轉檔沒成功的檔名
    origins: dict[str, str] = field(default_factory=dict)    # 來源名稱 → 原始檔的完整路徑
    # 使用者選了「取代舊版」的檔案：原始檔的完整路徑 → 知識庫裡要被取代的來源名稱
    replace_inputs: dict[str, str] = field(default_factory=dict)
    replaces: dict[str, str] = field(default_factory=dict)   # 轉檔後才知道的對照：新的來源名稱 → 被取代的來源名稱
    # 再加入之前加入過的檔案：和知識庫裡現有的版本比對的結果（每一份各自比，和它是哪一次加入的無關）。
    redo: bool = False           # 使用者勾了「沒有變的也重新整理」
    compared: bool = False       # 比對做過了
    updated: list[str] = field(default_factory=list)   # 之前處理過、這次內容有更新
    skipped: list[str] = field(default_factory=list)   # 之前處理過、內容沒有變，這次跳過
    missing: list[str] = field(default_factory=list)   # 知識庫裡有、但這次的資料夾裡已經不存在
    # 這次送來的資料夾本來就只有其中幾份（從筆記本加入）：資料夾裡沒有的不算「不見了」。
    partial: bool = False
    compare_note: str = ""       # 給畫面顯示的一句話
    # 這筆工作是把一份來源從知識庫移除（來源在 raw/ 裡的相對路徑），不是加入檔案。
    remove: str = ""
    auto_merge: bool = False     # 移除只動到程式能確定的部分（沒有交給模型改頁面）：完成後直接合併，不再問一次

    # 這筆工作是把共享位置的變更合併進來（本機與共享位置各自有新變更時）。
    merge: bool = False
    # 合併的概況：mine、theirs（兩邊各幾筆變更）、adopted（直接採用共享位置的檔案數）、mineRef、theirsRef（兩邊的版本）、done。
    merge_info: dict[str, Any] = field(default_factory=dict)
    # 兩邊都動過的每個項目：path、id、kind、mine、theirs、theirsBy、theirsDate、how（merged、mine、theirs）、note（怎麼處理的）。
    merge_items: list[dict[str, Any]] = field(default_factory=list)
    merge_redo: dict[str, str] = field(default_factory=dict)   # 使用者要求重新合併的那一頁：page、prompt

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _only_raw_errors(output: str) -> bool:
    """kb ingest commit 的錯誤是不是全都指向 raw/ 裡的檔案（格式、編碼）。模型只能改頁面，這種它修不了。"""
    errors = [line.strip() for line in output.splitlines() if line.strip().startswith("[錯誤]")]
    return bool(errors) and all(line.startswith("[錯誤] raw/") for line in errors)


_RESCUE_FIRST = "有一份來源正在手動處理。請先按「再檢查並提交」或「先不處理」"


class IngestError(Exception):
    """這次入庫做不下去。訊息已經寫成可以給使用者看的文字。"""


def _run(command: list[str], cwd: str | None = None, timeout: int = GIT_TIMEOUT_SECONDS) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603 - 固定的程式（git、內附的 node），參數以清單傳遞
            command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return 1, f"指令沒有在 {timeout} 秒內完成：{' '.join(command[:3])}"
    except OSError as err:
        return 1, f"無法執行 {command[0]}：{err}"
    return done.returncode, "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())


def git(root: str, *args: str) -> tuple[int, str]:
    return _run(["git", "-c", "core.quotepath=false", "-C", root, *args])


def kb(root: str, *args: str) -> tuple[int, str]:
    node = paths.node_exe()
    if not node:
        return 1, "找不到 Node.js"
    return _run([node, str(paths.kb_cli_script()), "--kb", root, *args], timeout=KB_TIMEOUT_SECONDS)


def writable_check(root: str) -> str:
    """這個知識庫能不能入庫。可以回傳空字串，不行回傳原因。"""
    path = Path(root)
    if not (path / "kb.json").exists():
        return "找不到 kb.json"
    if not (path / ".git").exists():
        return "不是 git 儲存庫（知識庫要用 kb init 建立）"
    if (path / _INGEST_STATE_FILE).exists():
        return "這個知識庫有一份來源正在別處處理中（例如 Kilo Code）。請先完成或放棄（kb ingest abort）"
    code, name = git(root, "config", "user.name")
    code2, email = git(root, "config", "user.email")
    if code != 0 or code2 != 0 or not name.strip() or not email.strip():
        return "git 還沒設定 user.name 與 user.email，無法建立 commit。請在終端機執行 git config --global user.name 與 user.email"
    return ""


def targets() -> list[dict[str, Any]]:
    """可以選的知識庫清單。純掛載的共享知識庫是唯讀的，列出來但不能選。"""
    found, error = kbmanager.list_knowledge_bases()
    if error:
        raise IngestError(error)
    result = []
    for item in found:
        link = kbmanager.link_state(item.target) if item.kind == "local" and not item.problem else None
        if item.kind != "local":
            reason = "共享知識庫是唯讀的。要加入內容，請先到設定頁的「知識庫」，在這個知識庫按鎖的圖示取得可編輯的複本"
        elif item.problem:
            reason = item.problem
        elif link and link["key"] == "locked":
            reason = "這個共享知識庫要有維護金鑰才能加入內容。請到設定頁的「知識庫」，在這個知識庫按鎖的圖示輸入金鑰"
        else:
            reason = writable_check(item.target)
        result.append({"name": item.name, "title": item.title or item.name, "target": item.target, "kind": item.kind,
                       "enabled": item.enabled, "writable": reason == "", "reason": reason})
    return result


class IngestManager:
    def __init__(self, get_settings: Callable[[], Settings], on_change: Callable[[Job], None]) -> None:
        # 入庫一律用「整理用的模型」（沒有另外設定時就是對話用的那一個）。
        self._get_settings = lambda: get_settings().for_organizing()
        self._on_change = on_change
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._threads: dict[str, threading.Thread] = {}
        self._services: dict[str, list[AgentService]] = {}
        # 每筆工作一把鎖：整合工作區一次只能做一件事（併入、規劃、總檢查），建立與移除草稿工作區也排在這裡。
        self._locks: dict[str, threading.RLock] = {}
        self._main: dict[str, _Seat] = {}
        self._slots = threading.BoundedSemaphore(TOTAL_WORKER_LIMIT)
        self._last_trouble: dict[str, str] = {}
        # 每個座位上，模型最後一步是怎麼結束的（結束原因、輸出多少）。模型沒做完時用來說明原因。
        self._last_step: dict[str, dict[str, Any]] = {}
        self._commit_failure: dict[str, str] = {}  # 座位 → 模型自己執行 kb ingest commit 沒通過時的訊息
        # 工作還在進行時按了「重試」的來源：有空位的那一項做完手上的就接著做它，不用等整筆工作結束。
        self._requeued: dict[str, collections.deque[str]] = {}
        self._retry_counter = 0
        self._last_session: dict[str, tuple[str, int]] = {}
        self._dirty: set[str] = set()
        self._converting: dict[str, converter.Control] = {}   # 正在轉檔的工作：停止時要能中斷正在等模型的那一張圖
        self._ticker_stop = threading.Event()
        threading.Thread(target=self._progress_ticker, name="deska-ingest-progress", daemon=True).start()
        self._stop_requests: set[str] = set()
        self._stopping = False
        self._load()
        self._clean_orphans()

    # ---- 查詢 ----

    def job_state(self, job_id: str) -> str | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.state if job else None

    def jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [job.as_dict() for job in sorted(self._jobs.values(), key=lambda j: j.created_at)]

    def page_preview(self, job_id: str, page: str) -> dict[str, Any] | None:
        """這筆工作整理出來的某一頁現在放在哪裡，讓使用者合併前先看內容。
        等確認合併時頁面只存在這筆工作的工作區；合併之後在知識庫裡。其他狀態沒有可以看的成品，回傳 None。"""
        job = self._get(job_id)
        parts = [part for part in str(page).replace("\\", "/").split("/") if part]
        if job is None or not parts or any(part in (".", "..") for part in parts):
            return None
        root = job.worktree if job.state == STATE_READY else job.kb_root if job.state == STATE_MERGED else ""
        if not root:
            return None
        file = Path(root, "wiki", *parts[:-1], parts[-1] + ".md")
        if not file.is_file():
            return None
        return {"file": file, "kb": job.kb_name, "title": job.kb_title, "merged": job.state == STATE_MERGED}

    def _count(self, *states: str) -> int:
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.state in states)

    def active_count(self) -> int:
        return self._count(*ACTIVE_STATES)

    def ready_count(self) -> int:
        return self._count(STATE_READY)

    def attention_count(self) -> int:
        """需要使用者決定的工作：等確認合併、被停止、沒有完成。"""
        return self._count(STATE_READY, STATE_STOPPED, STATE_FAILED)

    def max_parallel(self) -> int:
        wanted = self._get_settings().model.max_parallel_ingest or MAX_PARALLEL_LIMIT
        return max(1, min(MAX_PARALLEL_LIMIT, wanted))

    def per_kb(self) -> int:
        """一筆工作裡同時進行幾份來源。"""
        wanted = self._get_settings().model.parallel_per_kb or PER_KB_DEFAULT
        return max(1, min(MAX_PARALLEL_LIMIT, wanted))

    # ---- 使用者的動作 ----

    def submit(self, inputs: list[str], kb_target: str, mode: str, bundle: bool = False, redo: bool = False, partial: bool = False,
               vision_parallel: int | None = None, replaces: dict[str, str] | None = None) -> Job:
        choice = next((item for item in targets() if item["target"] == kb_target), None)
        if choice is None:
            raise IngestError("找不到這個知識庫，請重新選擇")
        if not choice["writable"]:
            raise IngestError(f"不能加入「{choice['title']}」：{choice['reason']}")
        self._no_pending_merge(kb_target)
        if not self._get_settings().model.is_configured:
            raise IngestError("還沒設定模型。請先到設定頁填入模型 URL 與模型名稱")
        if mode == converter.MODE_PRECISE:
            ready, reason = converter.precise_ready(self._get_settings().model)
            if not ready:
                raise IngestError(f"精準方式目前不能用：{reason}")
        job = Job(id=time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2), kb_name=choice["name"], kb_title=choice["title"],
                  kb_root=kb_target, inputs=[str(item) for item in inputs], mode=mode, bundle=bool(bundle), redo=bool(redo),
                  partial=bool(partial), replace_inputs={str(path): str(old) for path, old in (replaces or {}).items()},
                  vision_parallel=converter.clamp_parallel(vision_parallel if vision_parallel is not None else self._get_settings().model.vision_parallel))
        with self._lock:
            self._jobs[job.id] = job
        self._changed(job)
        self._pump()
        return job

    def submit_removal(self, kb_target: str, name: str) -> Job:
        """把一份來源從知識庫移除。name 是來源在 raw/ 裡的相對路徑。"""
        choice = next((item for item in targets() if item["target"] == kb_target), None)
        if choice is None:
            raise IngestError("找不到這個知識庫，請重新選擇")
        if not choice["writable"]:
            raise IngestError(f"不能修改「{choice['title']}」：{choice['reason']}")
        self._no_pending_merge(kb_target)
        name = str(name).replace("\\", "/").strip().removeprefix("raw/")
        if not name or not removal.known(kb_target, f"raw/{name}"):
            raise IngestError(f"知識庫裡沒有這份來源：{name}")
        with self._lock:
            if any(job.remove == name and job.kb_root == kb_target and job.state not in FINAL_STATES for job in self._jobs.values()):
                raise IngestError(f"{name} 已經有一筆移除的工作，請到整理進度查看")
        job = Job(id=time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2), kb_name=choice["name"], kb_title=choice["title"],
                  kb_root=kb_target, inputs=[], mode="", remove=name)
        with self._lock:
            self._jobs[job.id] = job
        self._changed(job)
        self._pump()
        return job

    def _no_pending_merge(self, kb_target: str) -> None:
        """合併共享的變更還沒確認時，先不收新的工作：新的工作會接在它後面，確認畫面就沒辦法逐項調整了。"""
        with self._lock:
            if any(job.merge and job.kb_root == kb_target and job.state not in FINAL_STATES for job in self._jobs.values()):
                raise IngestError("這個知識庫有一筆「合併共享位置的變更」還沒完成。請先到整理進度確認合併或放棄，再回來操作")
            if any(job.rescue and job.kb_root == kb_target for job in self._jobs.values()):
                raise IngestError("這個知識庫有一份來源正在手動處理。請先到整理進度按「再檢查並提交」或「先不處理」，再回來操作")

    def submit_merge(self, kb_target: str) -> Job:
        """本機與共享位置各自有新的變更：開一筆工作把兩邊接起來。"""
        choice = next((item for item in targets() if item["target"] == kb_target), None)
        if choice is None:
            raise IngestError("找不到這個知識庫，請重新選擇")
        if not choice["writable"]:
            raise IngestError(f"不能修改「{choice['title']}」：{choice['reason']}")
        with self._lock:
            if any(job.kb_root == kb_target and job.state not in FINAL_STATES for job in self._jobs.values()):
                raise IngestError("這個知識庫有整理中或等待確認的工作。請先到整理進度完成合併或放棄，再回來更新")
        job = Job(id=time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2), kb_name=choice["name"], kb_title=choice["title"],
                  kb_root=kb_target, inputs=[], mode="", merge=True)
        with self._lock:
            self._jobs[job.id] = job
        self._changed(job)
        self._pump()
        return job

    def _merge_item(self, job_id: str, name: str) -> tuple[Job, dict[str, Any]]:
        job = self._get(job_id)
        if job is None or not job.merge or job.state != STATE_READY:
            raise IngestError("這筆合併目前不能調整（要在等你確認的時候）")
        item = next((entry for entry in job.merge_items if name in (entry.get("id"), entry["path"])), None)
        if item is None:
            raise IngestError(f"這次合併沒有這個項目：{name}")
        return job, item

    def merge_versions(self, job_id: str, name: str) -> dict[str, Any]:
        """確認畫面展開一個項目時看的三份內容：合併後的、本機的、共享位置的。那個版本沒有這個檔案時是 None。"""
        job, item = self._merge_item(job_id, name)
        show = lambda ref: (lambda code, text: text if code == 0 else None)(*git(job.worktree, "show", f"{ref}:{item['path']}"))  # noqa: E731
        return {"merged": show("HEAD"), "mine": show(job.merge_info["mineRef"]), "theirs": show(job.merge_info["theirsRef"]),
                "file": str(Path(job.worktree) / item["path"])}

    def merge_pick(self, job_id: str, name: str, side: str) -> None:
        """這個項目整個改用其中一邊的版本。"""
        job, item = self._merge_item(job_id, name)
        if side not in ("mine", "theirs"):
            raise IngestError("要指定用本機的還是共享位置的版本")
        ref = job.merge_info["mineRef" if side == "mine" else "theirsRef"]
        target = Path(job.worktree) / item["path"]
        if git(job.worktree, "cat-file", "-e", f"{ref}:{item['path']}")[0] == 0:
            code, output = git(job.worktree, "checkout", ref, "--", item["path"])
            if code != 0:
                raise IngestError(f"取不出那個版本：{output[-300:]}")
        else:
            target.unlink(missing_ok=True)
        label = "本機" if side == "mine" else "共享位置"
        self._merge_recommit(job, item, f"合併調整：{item.get('id') or item['path']} 改用{label}的版本")
        item["how"], item["note"] = side, f"你選擇整個採用{label}的版本。"
        self._changed(job)

    def merge_recheck(self, job_id: str, name: str) -> None:
        """使用者自己改了這個檔案：檢查並記下來。"""
        job, item = self._merge_item(job_id, name)
        self._merge_recommit(job, item, f"合併調整：手動修改 {item.get('id') or item['path']}")
        item["how"], item["note"] = "merged", "你手動修改過。"
        self._changed(job)

    def _merge_recommit(self, job: Job, item: dict[str, Any], message: str) -> None:
        """合併完成後又調整了一個項目：檢查並在合併的 commit 後面再加一筆。沒過就還原成調整前的樣子。"""
        root = job.worktree
        if git(root, "status", "--porcelain")[1].strip() == "":
            raise IngestError("內容和目前的一樣，沒有需要更新的")
        if item["path"].startswith("wiki/"):
            code, output = kb(root, "commit", message)
        else:
            # 來源檔與圖片不是頁面：kb commit 只收頁面的修改，這裡直接記一筆。
            git(root, "add", "-A", "--", item["path"])
            code, output = git(root, "commit", "-q", "-m", message)
        if code != 0:
            git(root, "reset", "-q", "--hard", "HEAD")
            git(root, "clean", "-fdq", "wiki", "assets", "raw")
            raise IngestError(f"檢查沒有通過，已經還原成調整前的樣子：\n{output[-TROUBLE_CHARS * 2:]}")

    def merge_again(self, job_id: str, name: str, prompt: str) -> None:
        """請模型照使用者的指示把這一頁重新合併一次。"""
        job, item = self._merge_item(job_id, name)
        if item["kind"] != "page" or "deleted" in (item["mine"], item["theirs"]):
            raise IngestError("這個項目沒有兩份內容可以合併，請選擇用哪一邊的版本，或手動修改")
        if not self._get_settings().model.is_configured:
            raise IngestError("還沒設定模型。請先到設定頁填入模型 URL 與模型名稱")
        with self._lock:
            job.merge_redo = {"page": item["id"], "prompt": str(prompt or "").strip()}
            job.state, job.step, job.error, job.stop_reason = STATE_QUEUED, "排隊中", "", ""
        self._changed(job)
        self._pump()

    def stop(self, job_id: str) -> tuple[bool, str]:
        """停止一筆排隊中或進行中的工作。正在處理的那一份放棄，已完成的保留。"""
        job = self._get(job_id)
        if job is None or job.state not in ACTIVE_STATES:
            return False, "這筆工作目前不在進行中"
        with self._lock:
            running = job_id in self._threads
            if not running:
                job.state, job.stop_reason, job.step, job.queue_note = STATE_STOPPED, STOP_BY_USER, "已停止", ""
            else:
                self._stop_requests.add(job_id)
                job.step = "正在停止"
        # 還在轉檔：正在等模型看的圖全部立刻中斷；正在用程式抽取內容的那一個檔案做完就停。
        control = self._converting.get(job_id)
        if control is not None:
            control.stop()
        # 直接結束這筆工作的所有入庫服務，正在等模型的那一步會立刻中斷。
        for service in list(self._services.get(job_id, [])):
            service.stop()
        self._changed(job)
        self._pump()
        return True, "已停止。已完成的來源會保留，可以之後繼續或放棄。"

    def resume(self, job_id: str) -> tuple[bool, str]:
        """繼續被停止的工作，或重試失敗的來源。"""
        job = self._get(job_id)
        if job is None or job.state not in (STATE_STOPPED, STATE_FAILED, STATE_READY):
            return False, "這筆工作目前不能繼續"
        if job.rescue:
            return False, _RESCUE_FIRST
        with self._lock:
            unfinished = [item for item in job.sources if not item.ok]
            if job.state == STATE_READY and not unfinished:
                return False, "這筆工作沒有需要重試的項目"
            # 規劃、流程走查、總檢查沒完成的不用放回待處理：流程裡看到它們還沒完成就會重做。
            failed = [item.name for item in unfinished if item.kind == KIND_SOURCE]
            # 失敗的來源放回待處理，成功的保留。
            job.sources = [item for item in job.sources if item.ok]
            job.pending = failed + [name for name in job.pending if name not in failed]
            if not job.prepared or not (paths.ingest_dir() / "work" / job.id / "raw").exists():
                job.prepared, job.pending = False, []
            # 會有新的頁面併入，總檢查要重做一次。
            job.reviewed = False
            job.state, job.error, job.stop_reason, job.step = STATE_QUEUED, "", "", "排隊中"
        self._changed(job)
        self._pump()
        return True, "已排入佇列。"

    def retry_source(self, job_id: str, name: str) -> tuple[bool, str]:
        """只重試一份沒成功的來源。工作還在進行時排回佇列，有空位就開始；已經結束的話只重跑這一份。"""
        job = self._get(job_id)
        if job is None or job.state not in (STATE_WORKING, STATE_READY, STATE_FAILED, STATE_STOPPED):
            return False, "這筆工作目前不能重試"
        if job.rescue:
            return False, _RESCUE_FIRST
        with self._lock:
            failed = next((item for item in job.sources if item.kind == KIND_SOURCE and not item.ok and item.name == name), None)
            if failed is None:
                return False, "這一份目前不需要重試"
            running = job.id in self._threads
            job.sources.remove(failed)
            if name not in job.pending:
                job.pending.append(name)
            job.reviewed = False
            if running:
                self._requeued.setdefault(job.id, collections.deque()).append(name)
            else:
                if not job.prepared or not (paths.ingest_dir() / "work" / job.id / "raw").exists():
                    # 轉檔結果已經不在：重新轉檔，沒完成的會一起重做。
                    job.prepared, job.pending = False, []
                job.state, job.error, job.stop_reason, job.step = STATE_QUEUED, "", "", "排隊中"
        self._changed(job)
        if running:
            return True, f"已排入：{name} 會在有空位時重新整理。"
        self._pump()
        return True, "已排入佇列。"

    # ---- 手動處理沒成功的來源 ----
    # 模型修了幾次都沒通過檢查時，頁面其實已經寫得差不多，常常只差一兩個地方。
    # 這裡讓使用者接手：把模型寫到一半的頁面放回工作區，用自己的編輯器改，再跑同一個檢查（kb ingest commit）。
    # 一定要通過檢查才算完成，沒有跳過檢查的路：沒過檢查的頁面進了知識庫，之後每次入庫都會被同一個問題擋住。

    def _rescue_store(self, job: Job, name: str) -> Path:
        return paths.ingest_dir() / "work" / job.id / "rescue" / hashlib.sha1(name.encode("utf-8")).hexdigest()[:16]

    def _keep_for_rescue(self, job: Job, result: SourceResult, root: str) -> None:
        """把工作區裡還沒 commit 的頁面變動留一份（新增、修改的檔案內容，以及刪掉了哪些）。"""
        store = self._rescue_store(job, result.name)
        shutil.rmtree(store, ignore_errors=True)
        _, listing = git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--", "wiki")
        kept, deleted = [], []
        for entry in listing.split("\0"):
            path = entry[3:]
            if len(entry) < 4 or not path.startswith("wiki/"):
                continue
            file = Path(root) / path
            if file.is_file():
                (store / "files" / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, store / "files" / path)
                kept.append(path)
            else:
                deleted.append(path)
        result.rescue = bool(kept or deleted)
        if result.rescue:
            (store / "meta.json").write_text(json.dumps({"name": result.name, "files": kept, "deleted": deleted}, ensure_ascii=False), encoding="utf-8")

    def _failed_source(self, job: Job, name: str) -> SourceResult | None:
        return next((item for item in job.sources if item.kind == KIND_SOURCE and not item.ok and item.name == name), None)

    def rescue_start(self, job_id: str, name: str) -> tuple[bool, str]:
        """開始手動處理一份沒成功的來源：把留下來的頁面放回這筆工作的工作區，等使用者改。"""
        job = self._get(job_id)
        if job is None or job.state not in (STATE_READY, STATE_FAILED, STATE_STOPPED):
            return False, "這筆工作還在進行。請等它結束，或先按停止"
        with self._lock:
            if job.id in self._threads:
                return False, "這筆工作還在進行。請等它結束，或先按停止"
            if job.rescue:
                return False, f"已經在手動處理 {job.rescue.get('name', '')}，請先完成或按「先不處理」"
            if any(other.id != job.id and other.kb_root == job.kb_root and other.state in ACTIVE_STATES for other in self._jobs.values()):
                return False, "這個知識庫有別的工作正在進行，請等它結束再手動處理"
            failed = self._failed_source(job, name)
        store = self._rescue_store(job, name)
        try:
            meta = json.loads((store / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None
        if failed is None or not failed.rescue or meta is None:
            return False, "這一份沒有留下可以手動處理的頁面，請按「重試這一份」"
        if not (paths.ingest_dir() / "work" / job.id / "raw" / name).exists():
            return False, "轉檔的結果已經不在了，請按「重試這一份」重新開始"
        if job.worktree and Path(job.worktree).exists():
            self._reset_worktree(job)
        else:
            try:
                self._new_worktree(job)
            except IngestError as err:
                return False, str(err)
        self._fill_raw(job, job.worktree)
        self._place_update(job, job.worktree, name)
        start = self._head(job.worktree)
        code, output = kb(job.worktree, "ingest", "start", f"raw/{name}", *self._full(job, name))
        if code != 0:
            self._restore(job.worktree)
            return False, f"沒辦法開始處理這份來源：\n{output[-TROUBLE_CHARS:]}"
        root = Path(job.worktree)
        for path in meta.get("files", []):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(store / "files" / path, root / path)
        for path in meta.get("deleted", []):
            (root / path).unlink(missing_ok=True)
        job.rescue = {"name": name, "error": failed.error, "folder": str(root / "wiki"), "pages": sorted(meta.get("files", [])), "start": start}
        self._changed(job)
        return True, "模型寫的頁面已經放好。用你的編輯器改完存檔後，按「再檢查並提交」。"

    def rescue_commit(self, job_id: str) -> tuple[bool, str]:
        """手動改完：跑和模型一樣的檢查。通過就算這份來源完成；沒過就把新的原因顯示出來，可以再改。"""
        job = self._get(job_id)
        if job is None or not job.rescue:
            return False, "目前沒有正在手動處理的來源"
        name, root = job.rescue["name"], job.worktree
        failed = self._failed_source(job, name)
        if failed is None or not self._in_progress(root):
            job.rescue = {}
            self._changed(job)
            return False, "這份來源的處理狀態已經不在了，請按「重試這一份」"
        # 更新來源時，kb 要求「需要檢查的頁面」每一頁不是修改就是聲明不用改。沒動到的，就是使用者看過後決定不改的。
        try:
            review = list(json.loads((Path(root) / _INGEST_STATE_FILE).read_text(encoding="utf-8")).get("update", {}).get("review", {}))
        except (OSError, ValueError):
            review = []
        _, listing = git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--", "wiki")
        touched = {entry[3:] for entry in listing.split("\0") if len(entry) > 3}
        keep = [page for page in review if f"wiki/{page}.md" not in touched]
        if keep:
            kb(root, "ingest", "keep", *keep)
        code, output = kb(root, "ingest", "commit")
        if code != 0 or self._in_progress(root):
            job.rescue["error"] = output[-TROUBLE_CHARS:]
            job.rescue["pages"] = sorted(path for path in touched if (Path(root) / path).is_file())
            self._changed(job)
            return False, "檢查還沒有通過，新的原因列在下面。改完存檔後再按一次。"
        failed.ok, failed.error, failed.rescue = True, "", False
        failed.author_report = "\n\n".join(filter(None, [failed.author_report, "**手動處理**\n\n模型沒有通過檢查，由使用者修改後提交。"]))
        failed.pages_added, failed.pages_modified = self._changed_pages(root, job.rescue.get("start", ""), self._head(root))
        shutil.rmtree(self._rescue_store(job, name), ignore_errors=True)
        job.rescue = {}
        real = [item for item in job.sources if item.kind == KIND_SOURCE]
        left = sum(1 for item in real if not item.ok)
        if job.state in (STATE_FAILED, STATE_READY):
            summary = f"完成 {len(real) - left} 份" + (f"，{left} 份沒有成功" if left else "")
            job.state, job.error, job.step = STATE_READY, "", f"{summary}，等你確認是否合併"
        self._changed(job)
        return True, f"檢查通過，{name} 已經完成。" + ("確認後按「合併到知識庫」才會生效。" if job.state == STATE_READY else "")

    def rescue_cancel(self, job_id: str) -> tuple[bool, str]:
        """先不處理：改到一半的頁面留著，下次按「手動處理」從這裡接著改。"""
        job = self._get(job_id)
        if job is None or not job.rescue:
            return False, "目前沒有正在手動處理的來源"
        failed = self._failed_source(job, job.rescue["name"])
        if job.worktree and Path(job.worktree).exists():
            if failed is not None and self._in_progress(job.worktree):
                self._keep_for_rescue(job, failed, job.worktree)
            self._reset_worktree(job)
            if job.state == STATE_FAILED:
                self._remove_worktree(job)   # 和「沒有完成」平常的樣子一致：沒有成果的工作不留工作區
        job.rescue = {}
        self._changed(job)
        return True, "已先放著。你改到一半的頁面有留著，之後按「手動處理」可以接著改。"

    def merge(self, job_id: str) -> tuple[bool, str]:
        job = self._get(job_id)
        mergeable = job is not None and (job.state == STATE_READY or (job.state == STATE_STOPPED and any(item.ok for item in job.sources)))
        if job is None or not mergeable:
            return False, "這筆工作目前沒有可以合併的內容"
        if job.rescue:
            return False, _RESCUE_FIRST
        root = job.kb_root
        if (Path(root) / _INGEST_STATE_FILE).exists():
            return False, "知識庫的主工作區有一份來源正在處理中，請先完成或放棄（kb ingest abort）再合併"
        if job.worktree and (Path(job.worktree) / _INGEST_STATE_FILE).exists():
            self._reset_worktree(job)
        if job.replaces and job.worktree and Path(job.worktree).exists():
            try:
                self._undo_unfinished_renames(job)
            except IngestError as err:
                return False, str(err)
        code, output = git(root, "merge", "--ff-only", job.branch)
        if code != 0:
            return False, ("無法自動合併：入庫期間，知識庫的主工作區有了其他變更（或有未 commit 的修改）。"
                           f"可以先處理那些變更再按一次合併，或放棄這次入庫後重新加入。git 的訊息：{output[-300:]}")
        left = len(job.pending) + sum(1 for item in job.sources if not item.ok and item.kind == KIND_SOURCE)
        merged = {item.name for item in job.sources if item.ok and item.kind == KIND_SOURCE}
        sourcelist.remember_origins(root, {name: path for name, path in job.origins.items() if name in merged})
        sourcelist.forget_origins(root, [item.name for item in job.sources if item.ok and item.kind == KIND_REMOVE]
                                  + [old for new, old in job.replaces.items() if new in merged])
        self._remove_files(job)
        job.state, job.step = STATE_MERGED, "已合併到知識庫"
        self._changed(job)
        self._pump()
        job.auto_merge = False
        note = f"還有 {left} 份沒有整理完成，需要的話請重新加入。" if left else ""
        if job.merge:
            return True, f"已把共享位置的變更合併進「{job.kb_title}」。知識庫會自動重新載入，進行中的問答不受影響。"
        return True, f"已合併到「{job.kb_title}」。知識庫會自動重新載入，進行中的問答不受影響。{note}"

    def discard(self, job_id: str) -> tuple[bool, str]:
        job = self._get(job_id)
        if job is None or job.state not in (STATE_READY, STATE_FAILED, STATE_STOPPED):
            return False, "這筆工作目前不能放棄（進行中的請先按停止）"
        self._remove_files(job)
        job.rescue = {}
        job.state, job.step = STATE_DISCARDED, "已放棄，知識庫沒有變動"
        self._changed(job)
        self._pump()
        return True, f"已放棄這次{'合併' if job.merge else '移除' if job.remove else '入庫'}，知識庫沒有變動。"

    def dismiss(self, job_id: str) -> None:
        """把已經結束的工作從清單拿掉。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.state in FINAL_STATES:
                del self._jobs[job_id]
        self._save()

    def stop_all(self) -> None:
        """Deska 結束時呼叫。進行中的工作下次啟動時會以「已停止」出現。"""
        self._stopping = True
        self._ticker_stop.set()
        for control in list(self._converting.values()):
            control.stop()
        for services in list(self._services.values()):
            for service in list(services):
                service.stop()

    # ---- 排程 ----

    def _pump(self) -> None:
        """看看有沒有排隊中的工作可以開始。規則：同一個知識庫一次一筆；同時進行的總數不超過設定。"""
        if self._stopping:
            return
        started: list[Job] = []
        with self._lock:
            limit = self.max_parallel()
            queued = sorted((job for job in self._jobs.values() if job.state == STATE_QUEUED and job.id not in self._threads), key=lambda j: j.created_at)
            waiting = 0
            for job in queued:
                running_roots = {self._jobs[job_id].kb_root for job_id in self._threads if job_id in self._jobs}
                # 同一個知識庫若有被停止或失敗、還沒處理的工作，要等使用者先決定（繼續、合併或放棄），
                # 否則兩筆工作各自從同一個起點分出去，之後沒辦法都用快轉合併。
                unresolved = any(other.id != job.id and other.kb_root == job.kb_root and other.state in (STATE_STOPPED, STATE_FAILED)
                                 and other.created_at < job.created_at for other in self._jobs.values())
                if unresolved:
                    note = "等這個知識庫的前一筆工作處理完（繼續、合併或放棄）"
                elif job.kb_root in running_roots:
                    note = "等這個知識庫的前一筆工作整理完"
                elif len(self._threads) >= limit:
                    waiting += 1
                    note = f"同時整理的數量已達上限（{limit}），前面還有 {waiting - 1} 個在排隊" if waiting > 1 else f"同時整理的數量已達上限（{limit}），下一個就輪到"
                else:
                    note = ""
                    thread = threading.Thread(target=self._run_job, args=(job,), name=f"deska-ingest-{job.id}", daemon=True)
                    self._threads[job.id] = thread
                    started.append(job)
                if job.queue_note != note:
                    job.queue_note = note
                    if note:
                        job.step = "排隊中"
        for job in started:
            self._threads[job.id].start()
        self._save()

    def _run_job(self, job: Job) -> None:
        try:
            self._process(job)
        except _Stopped:
            self._settle_stopped(job)
        except IngestError as err:
            self._fail(job, str(err))
        except Exception as err:  # noqa: BLE001 - 任何未預期的錯誤都要變成這個工作的失敗，不能讓背景執行緒無聲無息地結束
            log.exception("入庫失敗")
            self._fail(job, f"發生未預期的錯誤：{err!r}")
        finally:
            self._main.pop(job.id, None)
            for service in self._services.pop(job.id, []):
                service.stop()
            self._locks.pop(job.id, None)
            self._requeued.pop(job.id, None)
            with self._lock:
                job.workers, job.stage_note, job.wait_note = [], "", ""
                self._threads.pop(job.id, None)
                self._stop_requests.discard(job.id)
            self._changed(job)
            self._pump()

    # ---- 內部 ----

    def _get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _changed(self, job: Job) -> None:
        self._save()
        try:
            self._on_change(job)
        except Exception:  # noqa: BLE001 - 介面更新失敗不能中斷入庫
            log.exception("on_change 失敗")

    def _state_file(self) -> Path:
        return paths.ingest_dir() / "jobs.json"

    def _save(self) -> None:
        """保存所有還沒結束的工作：Deska 被關掉或當掉後重新啟動，還能繼續、合併或放棄。"""
        # 好幾筆工作同時進行時會同時來存檔，整段要鎖住，否則兩邊會搶同一個暫存檔。
        with self._lock:
            keep = [job.as_dict() for job in self._jobs.values() if job.state not in FINAL_STATES]
            try:
                target = self._state_file()
                temp = target.with_suffix(".tmp")
                temp.write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(target)
            except OSError:
                log.warning("無法寫入入庫狀態檔", exc_info=True)

    def _load(self) -> None:
        try:
            saved = json.loads(self._state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = {item.name for item in __import__("dataclasses").fields(Job)}
        for raw in saved if isinstance(saved, list) else []:
            try:
                raw = {key: value for key, value in raw.items() if key in known}
                raw["sources"] = [SourceResult(**item) for item in raw.get("sources", [])]
                raw["workers"], raw["stage_note"], raw["wait_note"] = [], "", ""
                job = Job(**raw)
            except TypeError:
                continue
            if job.state in ACTIVE_STATES:
                # 上次關閉時還在進行：不自動繼續，等使用者決定。原因可能是模型端有問題，自動重來只會再撞一次。
                job.state, job.stop_reason, job.step, job.activity, job.queue_note = STATE_STOPPED, STOP_BY_SHUTDOWN, "已停止", "", ""
            if job.state == STATE_READY and not Path(job.worktree).exists():
                continue
            if job.rescue and not (job.worktree and Path(job.worktree).exists()):
                job.rescue = {}
            self._jobs[job.id] = job

    def _clean_orphans(self) -> None:
        """清掉沒有對應工作的暫存區（例如程式當掉留下的）：轉檔結果、worktree 與它在知識庫裡的分支。"""
        with self._lock:
            kept_worktrees = {job.worktree for job in self._jobs.values() if job.worktree}
            kept_work = {job.id for job in self._jobs.values()}
        base = paths.ingest_dir() / "wt"
        for folder in base.iterdir() if base.is_dir() else []:
            if str(folder) in kept_worktrees:
                continue
            try:
                # worktree 裡的 .git 是一個檔案，內容指回知識庫：gitdir: <知識庫>/.git/worktrees/<名稱>
                pointer = (folder / ".git").read_text(encoding="utf-8").strip().removeprefix("gitdir:").strip()
                root = str(Path(pointer).parents[2])
                git(root, "worktree", "remove", "--force", str(folder))
                git(root, "branch", "-D", f"deska/ingest-{folder.name}")
            except (OSError, IndexError):
                pass
            shutil.rmtree(folder, ignore_errors=True)
        work = paths.ingest_dir() / "work"
        for folder in work.iterdir() if work.is_dir() else []:
            if folder.name not in kept_work:
                shutil.rmtree(folder, ignore_errors=True)
        self._clean_old_sessions()

    def _clean_old_sessions(self) -> None:
        """入庫服務每寫一份、每檢查一頁都會留一份對話紀錄（含送給模型的全文）。它們只用來查問題，
        做完就不會再讀；不清的話每入庫一次就多幾十份，永遠只增不減。留最近幾天的，其餘刪掉。"""
        sessions = paths.ingest_dir() / "sessions"
        limit = time.time() - SESSION_KEEP_DAYS * 86400
        removed = 0
        for folder in sessions.iterdir() if sessions.is_dir() else []:
            try:
                if folder.is_dir() and folder.stat().st_mtime < limit:
                    shutil.rmtree(folder, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        if removed:
            log.info("ingest: 清掉 %d 份超過 %d 天的入庫對話紀錄", removed, SESSION_KEEP_DAYS)

    def _fail(self, job: Job, message: str) -> None:
        """做不下去。轉檔結果留著，重試時不用重轉。"""
        job.activity = ""
        if any(item.ok for item in job.sources) and job.worktree and Path(job.worktree).exists():
            # 已經有併入的成果（例如接在同一個知識庫前一筆等待合併的工作後面）：工作區留著，讓使用者決定繼續、合併或放棄。
            self._reset_worktree(job)
            job.state, job.step, job.stop_reason = STATE_STOPPED, "已停止", message
            return
        # 沒有任何成果：worktree 清掉（裡面沒有值得保留的 commit）。
        # 先清掉再改狀態：介面一看到「沒有完成」，工作區就已經不在了。
        self._remove_worktree(job)
        job.state, job.error, job.step = STATE_FAILED, message, "沒有完成"

    def _settle_stopped(self, job: Job) -> None:
        with self._lock:
            by_user = job.id in self._stop_requests
        if job.worktree and Path(job.worktree).exists():
            self._reset_worktree(job)
        job.state, job.step, job.activity = STATE_STOPPED, "已停止", ""
        job.stop_reason = STOP_BY_USER if by_user else STOP_BY_SHUTDOWN

    def _check_stop(self, job: Job) -> None:
        with self._lock:
            requested = job.id in self._stop_requests
        if requested or self._stopping:
            raise _Stopped()

    def _convert_pictures(self, job: Job, rows: list[dict[str, Any]]) -> None:
        # 同上：正在請模型看的每一張圖。只記下來，不在這裡通知介面。
        job.workers = rows
        self._dirty.add(job.id)

    def _convert_activity(self, job: Job, text: str) -> None:
        # 讀取模型輸出的迴圈呼叫的：只記下來，由每秒一次的那條執行緒通知介面。
        job.activity = text
        self._dirty.add(job.id)

    def _progress(self, job: Job, step: str, state: str | None = None) -> None:
        job.step = step
        job.step_started_at = time.time()
        job.activity = ""
        job.queue_note = ""
        if state:
            job.state = state
        self._changed(job)

    def _reset_worktree(self, job: Job) -> None:
        """把整合工作區還原到最後一筆 commit，連還沒用到的來源檔也清掉。"""
        self._restore(job.worktree)
        git(job.worktree, "clean", "-fdq", "raw")

    def _restore(self, root: str) -> None:
        """把一個工作區還原到最後一筆 commit：放棄做到一半的那一份，已經 commit 的不受影響。"""
        kb(root, "ingest", "abort")
        # raw 與 assets 也還原：更新來源做到一半時，raw/ 裡是它的新版、assets/ 裡可能有換過的圖。
        for folder in ("wiki", "raw", "assets"):
            if (Path(root) / folder).exists():
                git(root, "checkout", "--", folder)
        git(root, "clean", "-fdq", "wiki", "assets")
        (Path(root) / _INGEST_STATE_FILE).unlink(missing_ok=True)

    def _remove_worktree(self, job: Job) -> None:
        if job.worktree:
            git(job.kb_root, "worktree", "remove", "--force", job.worktree)
            shutil.rmtree(job.worktree, ignore_errors=True)
            git(job.kb_root, "worktree", "prune")
        if job.branch:
            git(job.kb_root, "branch", "-D", job.branch)
        job.worktree, job.branch = "", ""

    def _remove_files(self, job: Job) -> None:
        self._remove_worktree(job)
        shutil.rmtree(paths.ingest_dir() / "work" / job.id, ignore_errors=True)

    # ---- 一筆入庫工作 ----

    def _process(self, job: Job) -> None:
        if job.remove:
            self._process_removal(job)
            return
        if job.merge:
            self._process_merge(job)
            return
        settings = self._get_settings()
        work_dir = paths.ingest_dir() / "work" / job.id

        if not job.prepared:
            self._progress(job, "檢查檔案並轉檔", STATE_CONVERTING)
            control = converter.Control(progress=lambda step: self._progress(job, step, STATE_CONVERTING),
                                        activity=lambda text: self._convert_activity(job, text),
                                        pictures=lambda rows: self._convert_pictures(job, rows))
            with self._lock:
                self._converting[job.id] = control
            try:
                prepared = converter.prepare(converter.scan(job.inputs), work_dir, job.mode, settings.model, control, job.vision_parallel)
            except converter.ConversionStopped:
                raise _Stopped() from None
            finally:
                with self._lock:
                    self._converting.pop(job.id, None)
                job.workers = []
            job.messages = prepared.messages
            finished = {item.name for item in job.sources if item.ok}
            job.pending = [name for name in prepared.sources if name not in finished]
            job.prepared, job.compared = True, False
            job.failed_inputs = list(prepared.failed)
            job.origins.update(prepared.origins)
            job.replaces = {name: job.replace_inputs[path] for name, path in prepared.origins.items() if path in job.replace_inputs}
            if not job.pending and not finished:
                job.prepared = False
                raise IngestError("沒有可以加入的檔案。" + ("原因見下方訊息。" if prepared.messages else ""))
        self._check_stop(job)

        self._progress(job, "準備獨立的工作區", STATE_WORKING)
        problem = writable_check(job.kb_root)
        if problem:
            raise IngestError(problem)
        self._prepare_worktree(job)
        if not job.compared:
            self._compare(job)
            self._settle_bundle(job, work_dir)
            job.compared = True
            self._changed(job)
        if not job.pending and not any(item.ok for item in job.sources):
            # 每一份都和知識庫裡現有的一樣：沒有東西要整理，也就沒有東西要合併。工作區與轉檔結果一起清掉。
            self._remove_files(job)
            self._progress(job, "這些檔案之前都加入過，內容沒有變，知識庫不需要更新", STATE_UNCHANGED)
            return
        self._fill_raw(job, job.worktree)

        self._locks[job.id] = threading.RLock()

        if job.bundle and not job.plan.get("groups"):
            self._plan(job)
        first = True
        while True:
            self._draft_all(job)
            if job.bundle and first:
                self._walk_flows(job)
            self._final_review(job)
            first = False
            # 走查或總檢查期間又有來源被按了重試：再做一輪，總檢查也重做。
            with self._lock:
                if not job.pending:
                    break
            job.reviewed = False

        # 沒被任何文件引用的圖片、失敗來源留下的檔案，都不該留在工作區。
        git(job.worktree, "clean", "-fdq", "raw")
        real = [item for item in job.sources if item.kind == KIND_SOURCE]
        succeeded = [item for item in real if item.ok]
        if not succeeded:
            # 每一份的原因已經列在各自的項目底下，這裡不重複整段貼出來。
            raise IngestError("沒有任何一份來源整理成功。原因列在下面每一份的說明裡，處理後可以按「重試」。")
        code, lint = kb(job.worktree, "lint")
        if code != 0:
            job.messages.append("[提醒] 知識庫檢查（kb lint）有項目需要注意：\n" + lint[-REPORT_CHARS:])
        failed = len(real) - len(succeeded)
        summary = f"完成 {len(succeeded)} 份" + (f"，{failed} 份沒有成功" if failed else "")
        self._progress(job, f"{summary}，等你確認是否合併", STATE_READY)

    # ---- 把一份來源從知識庫移除 ----

    def _process_removal(self, job: Job) -> None:
        """只引用這份來源的頁面由程式刪除；還引用其他來源的頁面交給模型拿掉出自它的內容；
        連到被刪頁面的連結由程式拿掉；最後由 kb source remove 檢查、刪來源檔、清紀錄並 commit（一筆）。"""
        source = f"raw/{job.remove}"
        self._progress(job, "準備獨立的工作區", STATE_WORKING)
        problem = writable_check(job.kb_root)
        if problem:
            raise IngestError(problem)
        with self._lock:
            job.sources = [item for item in job.sources if not (item.kind == KIND_REMOVE and item.name == job.remove)]
            # 這個知識庫已經有等待合併的內容：移除會接在它後面，合併時一起進去，所以不能自己直接合併。
            chained = bool(job.sources) or any(other.id != job.id and other.state == STATE_READY and other.kb_root == job.kb_root
                                               for other in self._jobs.values())
        job.auto_merge = False
        self._prepare_worktree(job)
        root = job.worktree
        if not removal.known(root, source):
            raise IngestError(f"知識庫裡沒有這份來源：{job.remove}")
        self._locks[job.id] = threading.RLock()
        result = SourceResult(name=job.remove, kind=KIND_REMOVE)
        before = self._head(root)
        sole, shared = removal.citing(root, source)
        if shared and not self._get_settings().model.is_configured:
            raise IngestError(f"有 {len(shared)} 頁還引用了其他來源，要由模型拿掉出自這份來源的內容，但還沒設定模型。請先到設定頁填入模型 URL 與模型名稱")
        self._progress(job, f"移除中：刪除 {len(sole)} 頁、修改 {len(shared)} 頁")
        titles = {page: removal.page_title(root, page) for page in shared}
        reports, problem, used_model = [], "", False

        for number, page in enumerate(shared, start=1):
            for _attempt in range(2):
                self._check_stop(job)
                task = briefs.remove_task(kb, root, page, source, removal.page_refs(root, page, source), self._budget())
                if task is None:
                    break
                used_model = True
                with self._main_work(job, label=f"修改頁面 {number}/{len(shared)}", phase="修改中") as seat:
                    seat.worker["source"] = page
                    reason, report = self._converse(job, seat, task)
                    trouble = self._last_trouble.pop(seat.key, "")
                self._check_stop(job)
                if reason != "done":
                    problem = f"修改 {page} 時沒有完成：{FINISH_REASONS.get(reason, reason)}" + (f"\n{trouble}" if trouble else "")
                    break
                if report.strip():
                    reports.append(f"**{page}**\n\n{report.strip()}")
                if not removal.page_refs(root, page, source):
                    break
            else:
                problem = f"模型改了兩次，{page} 還在引用這份來源"
            if problem:
                break

        output = ""
        if not problem:
            gone = removal.delete_pages(root, sole)
            gone.update({page: titles[page] for page in shared if page not in removal.existing_pages(root)})
            removal.unlink(root, gone)
            code, output = kb(root, "source", "remove", source)
            for attempt in range(1, FIX_ROUNDS + 1):
                if code == 0:
                    break
                log.info("ingest: 移除 %s 的檢查沒通過，交給模型修正第 %d 次（最多 %d 次）", source, attempt, FIX_ROUNDS)
                used_model = True
                with self._main_work(job, label="修正", phase=f"修正中（第 {attempt}/{FIX_ROUNDS} 次）") as seat:
                    reason, report = self._converse(job, seat, briefs.remove_fix_task(root, source, output[-8000:], self._budget()))
                    self._last_trouble.pop(seat.key, None)
                self._check_stop(job)
                if report.strip():
                    reports.append(f"**修正第 {attempt} 次**\n\n{report.strip()}")
                if reason != "done":
                    problem = f"修正時沒有完成：{FINISH_REASONS.get(reason, reason)}"
                    break
                code, output = kb(root, "source", "remove", source)
            if code != 0 and not problem:
                problem = f"最後的檢查沒有通過（已經交給模型修正 {FIX_ROUNDS} 次）"
            if problem and output:
                problem += f"\n{output[-TROUBLE_CHARS * 2:]}"

        result.author_report = "\n\n".join(reports)
        if problem:
            # 沒有完成：把工作區還原成移除前的樣子，知識庫不受影響。
            self._restore(root)
            git(root, "checkout", "--", ".kb")
            result.error = problem
            with self._lock:
                job.sources.append(result)
            if any(item.ok for item in job.sources):
                self._progress(job, f"沒有移除 {job.remove}（原因見下方）。之前整理好的內容還在，等你確認是否合併", STATE_READY)
                return
            raise IngestError(f"沒有移除 {job.remove}。原因列在下面，可以按「重試」。")

        after = self._head(root)
        _, result.pages_modified = self._changed_pages(root, before, after)
        _, deleted = git(root, "diff", "--name-only", "--no-renames", "--diff-filter=D", before, after, "--", "wiki")
        result.pages_deleted = [line[len("wiki/"):-len(".md")] for line in deleted.splitlines() if line.endswith(".md")]
        result.ok = True
        with self._lock:
            job.sources.append(result)
        job.auto_merge = not chained and not used_model
        summary = f"刪除 {len(result.pages_deleted)} 頁、修改 {len(result.pages_modified)} 頁"
        self._progress(job, f"已整理好移除 {job.remove}（{summary}），" + ("正在合併" if job.auto_merge else "等你確認是否合併"), STATE_READY)

    # ---- 合併共享位置的變更 ----

    def _merge_versions_of(self, job: Job, path: str) -> dict[str, str | None]:
        info = job.merge_info
        read = lambda ref: (lambda code, text: text if code == 0 else None)(*git(job.worktree, "show", f"{ref}:{path}"))  # noqa: E731
        return {"base": read(info["baseRef"]), "mine": read(info["mineRef"]), "theirs": read(info["theirsRef"])}

    def _merge_page(self, job: Job, item: dict[str, Any], label: str, instruction: str = "") -> tuple[bool, str]:
        """請模型把兩邊都改過的一頁合併成一頁。回傳（有沒有寫出合併後的頁面, 模型的說明或沒完成的原因）。"""
        root, page = job.worktree, item["id"]
        target = Path(root) / item["path"]
        before = target.read_text(encoding="utf-8") if target.exists() else ""
        task = briefs.merge_task(page, self._merge_versions_of(job, item["path"]), self._budget(), instruction)
        with self._main_work(job, label=label, phase="合併中") as seat:
            seat.worker["source"] = page
            reason, report = self._converse(job, seat, task)
            trouble = self._last_trouble.pop(seat.key, "")
        self._check_stop(job)
        if reason != "done":
            return False, f"沒有完成：{FINISH_REASONS.get(reason, reason)}" + (f"\n{trouble}" if trouble else "")
        after = target.read_text(encoding="utf-8") if target.exists() else ""
        if not after or (after == before and not instruction):
            return False, "模型沒有寫出合併後的頁面"
        return True, report.strip()

    def _process_merge(self, job: Job) -> None:
        """只有一邊改過的頁面由 kb 直接採用；兩邊都改過的頁面交給模型合成一頁；一邊刪除、或不是頁面的檔案先保留本機的版本。
        最後由 kb merge commit 檢查、重新產生索引與對應表並 commit。完成後停在等你確認，確認前可以逐項調整。"""
        if job.merge_info.get("done"):
            if job.merge_redo:
                self._merge_redo(job)
            else:
                self._progress(job, "合併好了，等你確認", STATE_READY)
            return
        self._progress(job, "準備獨立的工作區", STATE_WORKING)
        problem = writable_check(job.kb_root)
        if problem:
            raise IngestError(problem)
        if job.worktree and Path(job.worktree).exists():
            # 重試：上一次合併到一半，先放棄再從頭來。
            kb(job.worktree, "merge", "abort")
        job.sources, job.merge_items = [], []
        self._prepare_worktree(job)
        root = job.worktree
        self._locks[job.id] = threading.RLock()
        mine_ref = self._head(root)
        self._progress(job, "和共享位置比對")
        code, output = kb(root, "merge", "start")
        if code != 0:
            raise IngestError(output[-TROUBLE_CHARS * 2:])
        code, raw = kb(root, "merge", "status", "--json")
        try:
            status = json.loads(raw.splitlines()[-1]) if code == 0 else {}
        except (ValueError, IndexError):
            status = {}
        if not status.get("active"):
            # 沒有需要合併的（共享位置沒有新變更，或本機沒有自己的變更）：把 kb 的說明交給使用者。
            raise IngestError(output.strip()[-TROUBLE_CHARS:])
        theirs_ref = git(root, "rev-parse", "MERGE_HEAD")[1].strip()
        job.merge_info = {"mine": status["mineCount"], "theirs": status["theirsCount"], "adopted": len(status["adopted"]),
                          "adoptedPages": [path[len("wiki/"):-len(".md")] for path in status["adopted"] if path.startswith("wiki/") and path.endswith(".md")],
                          "baseRef": status["base"], "mineRef": mine_ref, "theirsRef": theirs_ref, "done": False}
        job.merge_items = [{"path": c["path"], "id": c.get("id"), "kind": c["kind"], "mine": c["mine"], "theirs": c["theirs"],
                            "theirsBy": c.get("theirsBy", ""), "theirsDate": c.get("theirsDate", ""), "how": "", "note": ""}
                           for c in status["conflicts"]]
        both = [item for item in job.merge_items if item["kind"] == "page" and "deleted" not in (item["mine"], item["theirs"])]
        if both and not self._get_settings().model.is_configured:
            kb(root, "merge", "abort")
            raise IngestError(f"有 {len(both)} 頁兩邊都改過，要由模型合併，但還沒設定模型。請先到設定頁填入模型 URL 與模型名稱")

        result = SourceResult(name=MERGE_NAME, kind=KIND_MERGE)
        problem = ""
        try:
            for number, item in enumerate(both, start=1):
                self._check_stop(job)
                self._progress(job, f"合併兩邊都改過的頁面 {number}/{len(both)}")
                written, note = self._merge_page(job, item, f"合併頁面 {number}/{len(both)}")
                if not written:
                    problem = f"合併 {item['id']} 時{note}"
                    break
                code, output = kb(root, "merge", "resolve", item["id"])
                if code != 0:
                    problem = f"合併 {item['id']} 之後檢查沒有通過：\n{output[-TROUBLE_CHARS:]}"
                    break
                item["how"], item["note"] = "merged", note
            for item in job.merge_items:
                if problem or item["how"]:
                    continue
                # 一邊刪除一邊修改、或不是頁面的檔案：不猜，先留著有內容的版本，確認時可以改選另一邊。
                side = "theirs" if item["mine"] == "deleted" else "mine"
                code, output = kb(root, "merge", "take", item["path"], side)
                if code != 0:
                    problem = output[-TROUBLE_CHARS:]
                    break
                kept = "本機" if side == "mine" else "共享位置"
                item["how"] = side
                item["note"] = (f"其中一邊刪除了它，先保留{kept}還有內容的版本。" if "deleted" in (item["mine"], item["theirs"])
                                else f"這不是頁面，沒辦法合併內容，先保留{kept}的版本。")

            output = ""
            if not problem:
                self._progress(job, "檢查並重新產生索引")
                code, output = kb(root, "merge", "commit")
                for attempt in range(1, FIX_ROUNDS + 1):
                    if code == 0:
                        break
                    log.info("ingest: 合併的檢查沒通過，交給模型修正第 %d 次（最多 %d 次）", attempt, FIX_ROUNDS)
                    with self._main_work(job, label="修正", phase=f"修正中（第 {attempt}/{FIX_ROUNDS} 次）") as seat:
                        reason, report = self._converse(job, seat, briefs.merge_fix_task(root, output[-8000:], self._budget()))
                        self._last_trouble.pop(seat.key, None)
                    self._check_stop(job)
                    if report.strip():
                        result.checker_report += f"**修正第 {attempt} 次**\n\n{report.strip()}\n\n"
                    if reason != "done":
                        problem = f"修正時沒有完成：{FINISH_REASONS.get(reason, reason)}"
                        break
                    code, output = kb(root, "merge", "commit")
                if code != 0 and not problem:
                    problem = f"最後的檢查沒有通過（已經交給模型修正 {FIX_ROUNDS} 次）"
                if problem and output:
                    problem += f"\n{output[-TROUBLE_CHARS * 2:]}"
        except _Stopped:
            kb(root, "merge", "abort")
            raise
        if problem:
            kb(root, "merge", "abort")
            raise IngestError(f"沒有合併成功，知識庫沒有變動。{problem}\n可以按「重試」。")

        job.merge_info["done"] = True
        result.ok = True
        result.pages_modified = [item["id"] for item in job.merge_items if item["how"] == "merged"]
        with self._lock:
            job.sources = [result]
        self._progress(job, "合併好了，等你確認", STATE_READY)

    def _merge_redo(self, job: Job) -> None:
        """使用者要求把其中一頁重新合併：照他的指示再合一次，檢查通過就在合併後面加一筆；沒成功就維持原本的結果。"""
        request, job.merge_redo = job.merge_redo, {}
        item = next((entry for entry in job.merge_items if entry.get("id") == request.get("page")), None)
        if item is None:
            self._progress(job, "合併好了，等你確認", STATE_READY)
            return
        root = job.worktree
        self._locks[job.id] = threading.RLock()
        self._progress(job, f"重新合併 {item['id']}", STATE_WORKING)
        try:
            written, note = self._merge_page(job, item, f"重新合併 {item['id']}", request.get("prompt") or "請重新合併一次。")
            if written and git(root, "status", "--porcelain")[1].strip() == "":
                written, note = False, "模型寫出來的內容和目前的一樣"
            if written:
                code, output = kb(root, "commit", f"重新合併 {item['id']}")
                if code != 0:
                    written, note = False, f"檢查沒有通過：\n{output[-TROUBLE_CHARS:]}"
        except _Stopped:
            written, note = False, "已停止"
        if written:
            item["how"], item["note"] = "merged", note
            step = f"已重新合併 {item['id']}，等你確認"
        else:
            git(root, "reset", "-q", "--hard", "HEAD")
            git(root, "clean", "-fdq", "wiki", "assets")
            item["redoError"] = note
            step = f"重新合併 {item['id']} 沒有成功，維持原本的結果。等你確認"
        if written:
            item.pop("redoError", None)
        self._progress(job, step, STATE_READY)

    # ---- 再加入：和知識庫裡現有的版本比對 ----

    def _compare(self, job: Job) -> None:
        """待處理的來源裡，哪些之前處理過、這次有沒有變。沒有變的跳過（不叫模型）；有變的記下來，之後走 kb 的更新流程。

        比對靠「同一個檔名、同一個位置」：知識庫的來源紀錄（.kb/provenance.json）記著每份來源最近一次處理時的內容，每一份各自比對，和它是哪一次加入的無關。
        kb 在處理時會把圖片搬到 assets/ 並改寫來源裡的圖片路徑，所以有圖片的來源不能直接比內容，
        要讓 kb ingest start 做完同樣的改寫再由它判斷；判斷完就放棄，工作區還原成比對前的樣子。
        """
        root, work_raw = job.worktree, paths.ingest_dir() / "work" / job.id / "raw"
        self._rename_replaced(job)
        try:
            known = json.loads((Path(root) / _PROVENANCE_FILE).read_text(encoding="utf-8")).get("sources", {})
        except (OSError, ValueError):
            known = {}
        with self._lock:
            names = list(job.pending)
        seen = [name for name in names if f"raw/{name}" in known]
        updated, same = [], []
        if seen:
            self._progress(job, f"和知識庫裡現有的內容比對（{len(seen)} 份之前加入過）")
            shutil.copytree(work_raw, Path(root) / "raw", dirs_exist_ok=True)
            try:
                for number, name in enumerate(seen, start=1):
                    self._check_stop(job)
                    job.activity = f"第 {number}/{len(seen)} 份"
                    if "sha256:" + hashlib.sha256((work_raw / name).read_bytes()).hexdigest() == known[f"raw/{name}"].get("hash"):
                        same.append(name)
                        continue
                    code, output = kb(root, "ingest", "start", f"raw/{name}")
                    kb(root, "ingest", "abort")
                    # 開始不了的（例如引用的圖片太大）當成有更新：照一般流程處理，原因會列在那一份底下。
                    (same if code == 0 and _KB_SAME_MARK in output else updated).append(name)
            finally:
                self._reset_worktree(job)
        fresh = len(names) - len(seen)
        job.updated = updated
        job.skipped = [] if job.redo else same
        with self._lock:
            job.pending = [name for name in job.pending if name not in job.skipped]
        job.missing = [] if job.partial else self._missing(job, known, work_raw)
        parts = []
        if same:
            parts.append(f"{len(same)} 份沒有變，{'照你的選擇重新整理' if job.redo else '跳過'}")
        if updated:
            parts.append(f"{len(updated)} 份有更新，{'照你的選擇整份重新整理' if job.redo else '只改受影響的頁面'}")
        if fresh and (same or updated):
            parts.append(f"{fresh} 份是新的")
        job.compare_note = "和知識庫裡現有的內容比對：" + "；".join(parts) + "。" if parts else ""
        if parts:
            log.info("ingest: [%s] %s", job.id, job.compare_note)

    def _known_sources(self, root: str) -> dict[str, Any]:
        try:
            return json.loads((Path(root) / _PROVENANCE_FILE).read_text(encoding="utf-8")).get("sources", {})
        except (OSError, ValueError):
            return {}

    def _rename_replaced(self, job: Job) -> None:
        """使用者選了「取代舊版」的檔案：先把知識庫裡的舊來源改成新檔名。

        改名之後，新版的內容對 kb 來說就是「同一份來源有更新」，走更新流程：只處理有變動的部分，舊內容被新版取代。
        改名是整合工作區裡的一筆 commit，放棄這次入庫就跟著不見；這份來源最後沒成功的話，合併前會改回來（見 _undo_unfinished_renames）。
        """
        known = self._known_sources(job.worktree)
        for new, old in job.replaces.items():
            if f"raw/{new}" in known or f"raw/{old}" not in known:
                continue  # 已經改過（繼續或重試），或舊的那份已經不在
            code, output = kb(job.worktree, "source", "rename", f"raw/{old}", f"raw/{new}")
            if code != 0:
                # 不退回成「當成另一份」：那樣舊版會悄悄留下來，和使用者選的不一樣。
                raise IngestError(f"沒辦法把「{old}」換成新版「{new}」：{output.strip()[-400:]}")
            job.messages.append(f"[提醒] 「{new}」當成「{old}」的新版：只整理有變動的部分，舊版的內容由新版取代。")
            log.info("ingest: [%s] 來源改名 %s -> %s", job.id, old, new)

    def _undo_unfinished_renames(self, job: Job) -> None:
        """合併前：要取代舊版、但這次沒整理成功的來源，把檔名改回舊的。不然知識庫裡會是新檔名配舊內容。"""
        done = {item.name for item in job.sources if item.ok}
        known = self._known_sources(job.worktree)
        for new, old in job.replaces.items():
            if new in done or f"raw/{new}" not in known:
                continue
            code, output = kb(job.worktree, "source", "rename", f"raw/{new}", f"raw/{old}")
            if code != 0:
                raise IngestError(f"「{new}」沒有整理成功，要把來源改回「{old}」時失敗：{output.strip()[-400:]}")

    def _missing(self, job: Job, known: dict[str, Any], work_raw: Path) -> list[str]:
        """這次加入的資料夾裡，知識庫有、這次已經不在的來源。只提醒，不動知識庫裡的頁面。"""
        present = {path.relative_to(work_raw).as_posix() for path in work_raw.rglob("*") if path.is_file()}
        # 這次轉檔失敗的檔案不算「不見了」。
        failed = {Path(name).stem for name in job.failed_inputs}
        gone = []
        for folder in (Path(item) for item in job.inputs):
            if not folder.is_dir():
                continue
            prefix = f"raw/{folder.name}/"
            gone += [key[len("raw/"):] for key in known
                     if key.startswith(prefix) and key[len("raw/"):] not in present and Path(key).stem not in failed]
        return sorted(set(gone))

    def _settle_bundle(self, job: Job, work_dir: Path) -> None:
        """比對完才知道這次真正要整理幾份：決定要不要照整包的方式做，以及概觀頁是新寫還是沿用。"""
        if not job.bundle or job.plan.get("groups"):
            return
        with self._lock:
            pending = list(job.pending)
        if not pending:
            return
        overview = self._earlier_overview(job) if job.skipped or job.updated else ""
        if overview:
            # 這一包之前整理過：概觀頁沿用，不重新規劃，也不重走流程。有變的與新的檔案照固定規則分組，各組拿概觀頁當背景。
            groups = [{"name": f"第 {number} 組", "files": files, "focus": ""}
                      for number, files in enumerate(packmap.pre_group(work_dir / "raw", pending), start=1)]
            job.plan.update(overview=overview, groups=groups, shared=[], flows=[], reused=True)
            job.messages.append(f"[提醒] 這一包之前整理過：沿用概觀頁 {overview}，這次只整理有更新與新增的檔案，不重新規劃。")
            return
        if len(pending) < 2:
            job.bundle = False
            job.messages.append("[提醒] 只有一份來源，不需要當成整包，照一般方式整理。")
            return
        # 套件地圖存成一份來源：概觀頁引用它，來源追溯才不會斷。檔名帶工作代號，同一個知識庫加入第二包時不會撞名。
        map_name = job.plan.setdefault("map", f"package-map-{job.id}.md")
        (work_dir / "raw" / map_name).write_text(packmap.build_map(work_dir / "raw", pending), encoding="utf-8", newline="\n")

    def _earlier_overview(self, job: Job) -> str:
        """這一包上次整理時寫的概觀頁。從知識庫裡的套件地圖找：列出最多這次檔案的那一份，它的頁面就是概觀頁。"""
        root = Path(job.worktree)
        names = set(job.skipped) | set(job.updated)
        best, best_hits = None, 0
        for path in sorted((root / "raw").glob("package-map-*.md")):
            text = _read(path) or ""
            hits = sum(1 for name in names if name in text)
            if hits > best_hits:
                best, best_hits = path, hits
        if best is None:
            return ""
        try:
            entry = json.loads((root / _PROVENANCE_FILE).read_text(encoding="utf-8"))["sources"].get(f"raw/{best.name}", {})
        except (OSError, ValueError, KeyError):
            return ""
        created = [page for record in entry.get("ingests", []) for page in record.get("created", [])]
        return next((page for page in created + entry.get("pages", []) if (root / "wiki" / f"{page}.md").exists()), "")

    @staticmethod
    def _full(job: Job, name: str) -> list[str]:
        """使用者勾了「沒有變的也重新整理」，而這份來源和上次不一樣（例如這次改用精準轉檔，多了圖片的描述）：
        不走「只改有變動的部分」，整份重新處理。回傳要加在 kb ingest start 後面的參數。"""
        return ["--full"] if job.redo and name in job.updated else []

    def _place_update(self, job: Job, root: str, name: str) -> None:
        """有更新的來源：開始處理它之前，才把新版放進這個工作區。

        其他時候 raw/ 裡留的是上次 commit 的版本：kb 不允許「不是正在處理的那一份」來源被修改，新版提早放進去會擋住別份來源的 commit。
        """
        if name in job.updated:
            shutil.copyfile(paths.ingest_dir() / "work" / job.id / "raw" / name, Path(root) / "raw" / name)

    def _fill_raw(self, job: Job, root: str) -> None:
        """把準備好的來源檔放進一個工作區的 raw/。"""
        raw_dir = Path(root) / "raw"
        raw_dir.mkdir(exist_ok=True)
        # 每次都整份放進去：重試或繼續時，上次清掉的檔案（失敗的來源、還沒用到的圖片）會補回來。
        # 較早版本準備的工作裡可能還有知識庫不收的圖片格式，重試前在這裡補轉。
        converter.usable_images(paths.ingest_dir() / "work" / job.id / "raw")
        shutil.copytree(paths.ingest_dir() / "work" / job.id / "raw", raw_dir, dirs_exist_ok=True)
        # 已經整理完的來源檔要維持 commit 時的樣子：kb 在整理時會改寫裡面的圖片路徑，
        # 被上一行用原始版本蓋掉的話，kb 會認為「已處理的來源被修改」而拒絕之後的 commit，重試就永遠不會成功。
        # 內容有更新的來源也先維持舊版，輪到它時才換成新版（見 _place_update）。
        git(root, "checkout", "--", "raw")

    def _prepare_worktree(self, job: Job) -> None:
        """準備這筆工作的整合工作區。繼續或重試時沿用原本的；同一個知識庫若已有等待合併的入庫，就接在它後面一次合併。"""
        if job.worktree and Path(job.worktree).exists():
            self._reset_worktree(job)
            return
        with self._lock:
            earlier = next((other for other in self._jobs.values()
                            if other.id != job.id and other.state == STATE_READY and other.kb_root == job.kb_root), None)
            if earlier is not None:
                job.worktree, job.branch = earlier.worktree, earlier.branch
                for item in earlier.sources:
                    item.rescue = False   # 留下來的頁面跟著前一筆的暫存區一起清掉了
                job.sources = list(earlier.sources) + job.sources
                job.messages = earlier.messages + job.messages
                job.origins = {**earlier.origins, **job.origins}
                shutil.rmtree(paths.ingest_dir() / "work" / earlier.id, ignore_errors=True)
                del self._jobs[earlier.id]
                return
        if not job.merge:
            self._sync_before_work(job)
        self._new_worktree(job)

    def _new_worktree(self, job: Job) -> None:
        job.branch = f"deska/ingest-{job.id}"
        job.worktree = str(paths.ingest_dir() / "wt" / job.id)
        Path(job.worktree).parent.mkdir(parents=True, exist_ok=True)
        git(job.kb_root, "worktree", "prune")
        git(job.kb_root, "branch", "-D", job.branch)
        code, output = git(job.kb_root, "worktree", "add", "-b", job.branch, job.worktree)
        if code != 0:
            job.worktree, job.branch = "", ""
            raise IngestError(f"無法建立獨立的工作區：{output[-300:]}")

    def _sync_before_work(self, job: Job) -> None:
        """連著共享位置的知識庫：開始前先看共享位置有沒有別人推送的新變更，有就先取得，免得兩邊各做各的。
        連不上共享位置時照常開始（離線也要能入庫）。"""
        if kbmanager.link_state(job.kb_root) is None:
            return
        seen = kbmanager.check_remote(job.kb_root)
        if seen is None or not seen["reachable"]:
            return
        if seen["key"] == "locked":
            raise IngestError("這個共享知識庫要有維護金鑰才能加入內容。請到設定頁的「知識庫」，在這個知識庫按鎖的圖示輸入金鑰")
        if seen["behind"] == 0:
            return
        if seen["ahead"] > 0:
            raise IngestError(f"本機與共享位置各自有新的變更（本機 {seen['ahead']} 筆、共享位置 {seen['behind']} 筆），要先合併才能繼續。"
                              "請到設定頁的「知識庫」，在這個知識庫按「更新」")
        self._progress(job, f"先取得共享位置的 {seen['behind']} 筆新變更")
        pulled = kbmanager.pull(job.kb_root)
        if not pulled.ok:
            raise IngestError(f"共享位置有 {seen['behind']} 筆新變更，但沒有取得成功：{pulled.message[-300:]}")
        job.messages.append(f"開始前先取得了共享位置的 {seen['behind']} 筆新變更。")

    def _head(self, root: str) -> str:
        return git(root, "rev-parse", "HEAD")[1].strip()

    def _in_progress(self, root: str) -> bool:
        return (Path(root) / _INGEST_STATE_FILE).exists()

    def _overall(self, job: Job) -> None:
        with self._lock:
            done = sum(1 for item in job.sources if item.kind == KIND_SOURCE)
            total = done + len(job.pending)
        job.step = f"{job.stage_note or '寫入與檢查中'}：已處理 {done}/{total} 份"
        self._changed(job)

    # ---- 工作區與入庫服務 ----

    def _open_seat(self, job: Job, root: str, worker: dict[str, Any], extra_env: dict[str, str] | None = None) -> "_Seat":
        settings = self._get_settings()
        token = secrets.token_hex(24)
        service = AgentService(on_log=lambda line: log.info("ingest: %s", line), config="ingest.config.ts")
        with self._lock:
            self._services.setdefault(job.id, []).append(service)
        env = build_ingest_env(settings, token, root)
        env.update(extra_env or {})
        try:
            service.start(settings, env)
        except ServiceError as err:
            self._check_stop(job)
            raise IngestError(f"入庫服務沒有啟動成功：{err}") from err
        self._check_stop(job)
        assert service.url is not None
        return _Seat(key=secrets.token_hex(4), root=root, service=service, client=AgentClient(service.url, token), worker=worker)

    def _close_seat(self, job: Job, seat: "_Seat") -> None:
        seat.service.stop()
        with self._lock:
            services = self._services.get(job.id, [])
            if seat.service in services:
                services.remove(seat.service)

    @contextlib.contextmanager
    def _main_work(self, job: Job, worker: dict[str, Any] | None = None, label: str = "", phase: str = "") -> Iterator["_Seat"]:
        """在整合工作區上做一件需要模型的事。一次只能有一件；worker 是介面上要顯示進度的那一列，沒給就新增一列。"""
        own = worker is None
        row = {"label": label, "phase": phase, "source": "", "activity": "", "started_at": time.time()} if worker is None else worker
        with self._locks[job.id]:
            if own:
                with self._lock:
                    job.workers.append(row)
                self._changed(job)
            try:
                seat = self._main.get(job.id)
                if seat is None:
                    work_dir = paths.ingest_dir() / "work" / job.id
                    env = {"DESKA_ALLOW_DELETE": "1"}
                    if job.bundle:
                        env.update({"DESKA_PLAN_FILE": str(work_dir / "plan.json"), "DESKA_PLAN_SOURCES": str(work_dir / "plan-sources.json")})
                    seat = self._main[job.id] = self._open_seat(job, job.worktree, row, env)
                seat.worker = row
                yield seat
            finally:
                if own:
                    with self._lock:
                        job.workers[:] = [item for item in job.workers if item is not row]

    def _phase(self, job: Job, worker: dict[str, Any], phase: str, source: str = "") -> None:
        worker.update({"phase": phase, "source": source, "activity": "", "started_at": time.time(), "model_state": "", "model_note": "", "model_tail": ""})
        self._changed(job)

    # ---- 同時進行的草稿 ----

    def _units(self, job: Job) -> list["_Unit"]:
        """把待處理的來源排成一項一項可以同時進行的工作。一般情況一份來源一項；整包時一組一項，組內依序。"""
        with self._lock:
            pending = list(job.pending)
        if not job.bundle:
            return [_Unit(index, name, [name]) for index, name in enumerate(pending)]
        plan = job.plan
        owners = {item["group"] for item in plan.get("shared", [])}
        reused = briefs.REUSED_NOTE if plan.get("reused") else ""
        units = []
        for number, group in enumerate(plan["groups"], start=1):
            files = [name for name in group["files"] if name in pending]
            if not files:
                continue
            lines = [f"- {item['topic']}｜頁面 {item['page']}｜{'由你這一組寫' if item['group'] == number else '由別組寫'}" for item in plan.get("shared", [])]
            note = briefs.BUNDLE_NOTE.format(overview=plan.get("overview", ""), group=group["name"], focus=group["focus"] or "（沒有特別指定）",
                                             shared=briefs.SHARED_NOTE.format(lines="\n".join(lines)) if lines else "") + reused + self._bundle_context(job, files)
            # 負責共用主題的組先做：其他組開始時那些頁面已經在了，可以直接連過去。
            wave = 0 if number in owners or not owners else 1
            units.append(_Unit(number, group["name"], files, note, wave))
        # 規劃之後才出現的檔案（重新轉檔後多出來的）不在分工表裡：自成一組排在最後，不能漏掉。
        planned = {name for group in plan["groups"] for name in group["files"]}
        extra = [name for name in pending if name not in planned]
        if extra:
            note = briefs.BUNDLE_NOTE.format(overview=plan.get("overview", ""), group="其他檔案", focus="（沒有特別指定）", shared="") + self._bundle_context(job, extra)
            units.append(_Unit(len(plan["groups"]) + 1, "其他檔案", extra, note, 1))
        return units

    def _overview_text(self, job: Job) -> str:
        overview = job.plan.get("overview", "")
        text = _read(Path(job.worktree) / "wiki" / f"{overview}.md") if overview else ""
        return f"\n\n== 概觀頁 wiki/{overview}.md ==\n{text.strip()}" if text else ""

    def _bundle_context(self, job: Job, own: list[str]) -> str:
        """整包時附給每一組的背景：概觀頁，加上規劃前各組交回的摘要裡「別的檔案」的部分。模型不用再花一步去讀。"""
        others = [f"【{'、'.join(item['files'])}】\n{item['text']}" for item in job.plan.get("summaries", [])
                  if item.get("text") and not set(item["files"]) <= set(own)]
        return self._overview_text(job) + ("\n\n== 其他檔案的摘要 ==\n" + "\n\n".join(others) if others else "")

    def _budget(self) -> int:
        model = self._get_settings().model
        return briefs.budget_chars(model.context_length, model.max_output_tokens)

    def _draft_all(self, job: Job) -> None:
        with self._lock:
            # 這一輪照待處理清單排工作，之前排進來的重試已經包含在裡面。
            self._requeued[job.id] = collections.deque()
        units = self._units(job)
        if not units:
            return
        waves = sorted({unit.wave for unit in units})
        for wave in waves:
            todo = collections.deque(unit for unit in units if unit.wave == wave)
            if len(waves) > 1:
                # 分兩段時說清楚：先做負責共用主題的組，其餘的等它們的頁面併入後才同時開始。
                later = [unit for unit in units if unit.wave > wave]
                if later:
                    job.stage_note = f"先處理共用主題（{'、'.join(unit.label for unit in todo)}）"
                    job.wait_note = (f"其餘 {len(later)} 組（共 {sum(len(unit.sources) for unit in later)} 份）要引用共用主題的頁面，"
                                     "等上面這幾組完成後會同時開始。")
                else:
                    job.stage_note, job.wait_note = f"共用主題已完成，其餘 {len(todo)} 組同時進行", ""
            self._overall(job)
            stopped = threading.Event()
            threads = [threading.Thread(target=self._draft_worker, args=(job, todo, stopped), name=f"deska-draft-{job.id}-{index}", daemon=True)
                       for index in range(min(self.per_kb(), len(todo)))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            if stopped.is_set():
                raise _Stopped()
            self._check_stop(job)
        job.stage_note, job.wait_note = "", ""

    def _draft_worker(self, job: Job, todo: "collections.deque[_Unit]", stopped: threading.Event) -> None:
        while not stopped.is_set():
            try:
                unit = todo.popleft()
            except IndexError:
                unit = self._requeued_unit(job)
                if unit is None:
                    return
            try:
                self._draft_unit(job, unit)
            except _Stopped:
                stopped.set()
                return
            except Exception as err:  # noqa: BLE001 - 一項出錯只算這一項失敗，其他的照常進行
                if not isinstance(err, IngestError):
                    log.exception("草稿工作失敗")
                message = str(err) if isinstance(err, IngestError) else f"發生未預期的錯誤：{err!r}"
                with self._lock:
                    for name in [name for name in unit.sources if name in job.pending]:
                        job.pending.remove(name)
                        job.sources.append(SourceResult(name=name, error=message))
                self._overall(job)

    def _requeued_unit(self, job: Job) -> "_Unit | None":
        """進行中被按了重試的來源：排成一項單獨的工作。整包時照它原本那一組的說明做。"""
        with self._lock:
            queue = self._requeued.get(job.id)
            name = queue.popleft() if queue else None
            if name is None or name not in job.pending:
                return None
            self._retry_counter += 1
            index = 1000 + self._retry_counter
        note = next((unit.note for unit in self._units(job) if name in unit.sources), "") if job.bundle else ""
        return _Unit(index, name, [name], note)

    def _draft_unit(self, job: Job, unit: "_Unit") -> None:
        # 所有工作加起來同時進行的數量有上限，避免把模型端塞滿。
        while not self._slots.acquire(timeout=0.5):
            self._check_stop(job)
        worker = {"label": unit.label, "phase": "準備中", "source": "", "activity": "", "started_at": time.time()}
        with self._lock:
            job.workers.append(worker)
        root, seat = "", None
        try:
            self._changed(job)
            self._check_stop(job)
            root = self._add_draft(job, unit.index)
            seat = self._open_seat(job, root, worker)
            for name in unit.sources:
                self._check_stop(job)
                result = SourceResult(name=name)
                before, after = self._one_source(job, seat, result, unit.note)
                if result.ok:
                    self._merge_in(job, seat, result, before, after)
                # 這一份有了結果（成功或失敗）才從待處理拿掉；中途被停止的話它還在待處理裡。
                with self._lock:
                    if name in job.pending:
                        job.pending.remove(name)
                    job.sources.append(result)
                self._overall(job)
        finally:
            if seat is not None:
                self._close_seat(job, seat)
            if root:
                self._drop_draft(job, root)
            with self._lock:
                job.workers[:] = [item for item in job.workers if item is not worker]
            self._slots.release()

    def _add_draft(self, job: Job, index: int) -> str:
        """從整合工作區目前的進度分出一個草稿工作區。較晚開始的草稿看得到已經併入的頁面。"""
        name = f"{job.id}-d{index}"
        root = str(paths.ingest_dir() / "wt" / name)
        with self._locks[job.id]:
            self._drop_draft(job, root)
            code, output = git(job.kb_root, "worktree", "add", "-b", f"deska/ingest-{name}", root, self._head(job.worktree))
            if code != 0:
                raise IngestError(f"無法建立草稿工作區：{output[-300:]}")
        self._fill_raw(job, root)
        return root

    def _drop_draft(self, job: Job, root: str) -> None:
        with self._locks[job.id]:
            git(job.kb_root, "worktree", "remove", "--force", root)
            shutil.rmtree(root, ignore_errors=True)
            git(job.kb_root, "worktree", "prune")
            git(job.kb_root, "branch", "-D", f"deska/ingest-{Path(root).name}")

    def _one_source(self, job: Job, seat: "_Seat", result: SourceResult, note: str = "") -> tuple[str, str]:
        """在草稿工作區處理一份來源：寫入頁面，再一頁一頁對照原文檢查。回傳（開始前, 完成後）的 commit。"""
        source = f"raw/{result.name}"
        before = self._head(seat.root)

        if result.name in job.updated and not job.redo:
            result.change = CHANGE_UPDATED
        self._phase(job, seat.worker, "更新中" if result.change else "寫入中", result.name)
        self._place_update(job, seat.root, result.name)
        try:
            # 開始處理來源、讀完每一段、讀 SCHEMA.md 都不需要模型判斷：程式先做好，模型第一步就能開始寫。
            started = briefs.start_source(kb, seat.root, source, self._budget(), full=bool(self._full(job, result.name)))
        except briefs.BriefError as err:
            self._restore(seat.root)
            result.error = str(err)
            return before, before
        if len(started.chunks) > 1:
            reason, result.author_report = self._relay(job, seat, result, source, started, note)
        else:
            reason, result.author_report = self._converse(job, seat, briefs.author_task(source, started, briefs.schema_text(seat.root), note), halt_on_commit_failure=True)
        trouble = self._last_trouble.pop(seat.key, "")
        self._check_stop(job)
        if reason == "early_commit":
            # 後面幾段還沒整理就被 commit 了：這份來源不完整，整份退回（草稿工作區只有這一項在用）。
            self._restore(seat.root)
            git(seat.root, "reset", "-q", "--hard", before)
            result.error = FINISH_REASONS[reason] + "。可以按重試。"
            return before, before
        # commit 沒有通過時的訊息。來源有兩種：模型自己執行 commit 沒過（程式當場把那段對話停下來，不讓它在長對話裡修）；
        # 或模型說做完了卻沒 commit，程式替它執行一次。
        output, ending, cut = "", "kb ingest commit 沒有通過", False
        if reason == "commit_failed":
            reason, output = "done", self._commit_failure.pop(seat.key, "")
        elif reason == "done" and self._in_progress(seat.root):
            code, output = kb(seat.root, "ingest", "commit")
            output = output if code != 0 else ""
            cut, ending = self._ending(seat)
        if output and self._in_progress(seat.root):
            trouble = f"執行 kb ingest commit\n{output[-TROUBLE_CHARS:]}"
            if cut or _NO_PAGE_MARK in output:
                # 還沒寫出頁面：輸出被截斷，或只用文字回覆。這不是頁面要修，交回同一段對話，明講該怎麼做。
                log.info("ingest: [%s] 沒有寫出頁面（%s），交回同一段對話一次", seat.worker.get("label", ""), ending)
                self._phase(job, seat.worker, "修正中", result.name)
                reason, report = self._converse(job, seat, briefs.TRUNCATED_TASK if cut else briefs.NO_PAGE_TASK, follow_up=True, halt_on_commit_failure=True)
                result.author_report = report or result.author_report
                self._check_stop(job)
                output = ""
                if reason == "commit_failed":
                    reason, output = "done", self._commit_failure.pop(seat.key, "")
                elif reason == "done" and self._in_progress(seat.root):
                    code, output = kb(seat.root, "ingest", "commit")
                    output = output if code != 0 else ""
                    again_cut, again = self._ending(seat)
                    if output and (again_cut or _NO_PAGE_MARK in output):
                        advice = "。可以到設定頁把模型的「最大輸出長度」調高，或把思考程度調低，再按重試" if cut or again_cut else ""
                        trouble, output = f"{again}{advice}\n{self._last_trouble.pop(seat.key, '') or trouble}", ""
                elif reason != "done":
                    trouble = self._last_trouble.pop(seat.key, "") or trouble
            # 頁面寫好了但檢查沒過：每次開一段全新的短對話修，只附錯誤訊息與問題頁面。
            raw_blocked = bool(output) and reason == "done" and _only_raw_errors(output)
            if raw_blocked:
                log.info("ingest: [%s] kb ingest commit 沒通過，原因都在 raw/ 的檔案，模型改不了，不交給模型修正", seat.worker.get("label", ""))
                trouble = f"執行 kb ingest commit\n{output[-TROUBLE_CHARS:]}"
            for attempt in range(1, FIX_ROUNDS + 1):
                if raw_blocked or not output or reason != "done" or not self._in_progress(seat.root):
                    break
                log.info("ingest: [%s] kb ingest commit 沒通過，另開對話修正第 %d 次（最多 %d 次）", seat.worker.get("label", ""), attempt, FIX_ROUNDS)
                self._phase(job, seat.worker, f"修正中（第 {attempt}/{FIX_ROUNDS} 次）", result.name)
                trouble = f"執行 kb ingest commit\n{output[-TROUBLE_CHARS:]}"
                task = briefs.fix_task(kb, seat.root, source, output[-8000:], self._budget(), self._written_pages(seat.root))
                reason, report = self._converse(job, seat, task, halt_on_commit_failure=True)
                result.author_report = "\n\n".join(filter(None, [result.author_report, f"**修正第 {attempt} 次**\n\n{report.strip()}" if report.strip() else ""]))
                self._last_trouble.pop(seat.key, None)
                self._check_stop(job)
                if reason == "commit_failed":
                    reason, output = "done", self._commit_failure.pop(seat.key, "")
                elif reason == "done" and self._in_progress(seat.root):
                    code, output = kb(seat.root, "ingest", "commit")
                    output = output if code != 0 else ""
                else:
                    output = ""
                if output:
                    trouble = f"執行 kb ingest commit\n{output[-TROUBLE_CHARS:]}"
            if output and reason == "done":
                reason = "raw_rejected" if raw_blocked else "commit_rejected"
        after = self._head(seat.root)
        if self._in_progress(seat.root) or after == before:
            # 沒寫完：把草稿還原成乾淨的狀態，這份來源算失敗，同一組的其他來源照常進行。
            # 還原之前先把寫到一半的頁面留一份，之後可以手動處理。
            if self._in_progress(seat.root):
                self._keep_for_rescue(job, result, seat.root)
            self._restore(seat.root)
            # 附上最後一次沒成功的指令與它的訊息：重試之前先看這裡，原因沒變的話重試的結果也不會變。
            result.error = FINISH_REASONS.get(reason, f"模型沒有做完（{reason}）") + (f"。最後一次沒成功的動作：\n{trouble}" if trouble else "")
            return before, before
        result.ok = True
        added, modified = self._changed_pages(seat.root, before, after)

        if added or modified:
            result.checker_report = self._check_pages(job, seat, source, added + modified, result.name)
        return before, self._head(seat.root)

    def _relay(self, job: Job, seat: "_Seat", result: SourceResult, source: str, started: "briefs.Started", note: str) -> tuple[str, str]:
        """一段對話裝不下的來源：分成幾段對話接力。每段都是全新的對話，只讀自己那幾段原文，加上前面已經寫好的頁面清單。

        仍然是一份來源、最後 commit 一次：摘要頁只有一頁，引用的行數對得上原檔，之後再加入時也照常比對。
        中間任何一段沒做完，整份算失敗（存檔點是一份來源）。
        """
        total, reports, reason = len(started.chunks), [], "done"
        schema = briefs.schema_text(seat.root)
        for index in range(1, total + 1):
            self._check_stop(job)
            self._phase(job, seat.worker, f"寫入中（接力第 {index}/{total} 段）", result.name)
            task = briefs.relay_task(source, started, index, schema, note, self._written_pages(seat.root))
            reason, report = self._converse(job, seat, task, halt_on_commit_failure=index == total)
            reports.append(f"**接力第 {index}/{total} 段**\n\n{report.strip()}")
            if reason != "done":
                break
            if index < total and not self._in_progress(seat.root):
                reason = "early_commit"
                break
        return reason, "\n\n".join(reports)

    def _written_pages(self, root: str) -> str:
        """這份來源到目前為止新增或修改的頁面（還沒 commit 的）：代號、標題、一句摘要。"""
        _, listing = git(root, "status", "--porcelain", "--untracked-files=all", "--", "wiki")
        lines = []
        for entry in listing.splitlines():
            path = entry[3:].strip().strip('"')
            text = _read(Path(root) / path) if path.endswith(".md") else None
            if text is None:
                continue
            fields = {key: (re.search(rf"^{key}:\s*(.+)$", text, re.M) or [None, ""])[1].strip() for key in ("title", "type", "summary")}
            lines.append(f"- {path[len('wiki/'):-len('.md')]}｜{fields['title']}｜{fields['type']}｜{fields['summary']}")
        return "\n".join(sorted(lines))

    def _ending(self, seat: "_Seat") -> tuple[bool, str]:
        """模型最後一步是怎麼停下來的：（是不是被輸出上限截斷, 給人看的說明）。

        入庫服務只要模型這一步沒有呼叫工具就當成「做完了」，分不出是它自己停的還是輸出被截斷，所以在這裡分辨。
        """
        step = self._last_step.get(seat.key) or {}
        cut = step.get("finish") == "length"
        output = step.get("output")
        sizes = f"思考 {step.get('thinking', 0)} 字、回覆 {step.get('writing', 0)} 字、工具內容 {step.get('calling', 0)} 字"
        used = f"輸出 {output} token，" if output is not None else ""
        if cut:
            return True, f"模型最後一步的輸出被輸出長度上限截斷了（{used}{sizes}）"
        return False, f"模型最後一步沒有呼叫任何工具就停了（結束原因：{step.get('finish') or '不明'}；{used}{sizes}）"

    def _check_pages(self, job: Job, seat: "_Seat", source: str, pages: list[str], shown: str = "") -> str:
        """對照原文檢查剛寫好的頁面。一頁一段全新的對話，頁面與它引用的原文由程式先取好附上，每段對話都很短。回傳檢查的回報。"""
        reports, tested = [], 0
        for number, page in enumerate(pages, start=1):
            self._check_stop(job)
            with_test = tested < briefs.TESTS_PER_SOURCE
            task = briefs.check_task(kb, seat.root, page, source, self._budget(), with_test)
            if task is None:
                continue
            tested += 1 if with_test else 0
            self._phase(job, seat.worker, f"檢查中（第 {number}/{len(pages)} 頁）", shown)
            _, report = self._converse(job, seat, task)
            self._last_trouble.pop(seat.key, None)
            self._check_stop(job)
            if self._in_progress(seat.root):
                kb(seat.root, "ingest", "abort")
            # 檢查時改了頁面卻沒有 commit 的話替它 commit；通不過驗證就放棄那些修改，保留檢查前的版本。
            if git(seat.root, "status", "--porcelain", "--", "wiki")[1].strip():
                code, _ = kb(seat.root, "commit", f"檢查 {page}：依原文修正")
                if code != 0:
                    git(seat.root, "checkout", "--", "wiki")
                    git(seat.root, "clean", "-fdq", "wiki")
                    report += "\n（檢查時的修改沒有通過驗證，已還原成檢查前的版本）"
            reports.append(f"**{page}**\n\n{report.strip()}")
        return "\n\n".join(reports)

    def _changed_pages(self, root: str, before: str, after: str) -> tuple[list[str], list[str]]:
        _, output = git(root, "diff", "--name-status", "--no-renames", before, after, "--", "wiki")
        added, modified = [], []
        for line in output.splitlines():
            status, _, path = line.partition("\t")
            if not path.endswith(".md") or status.startswith("D"):
                continue
            page = path[len("wiki/"):-len(".md")]
            (added if status.startswith("A") else modified).append(page)
        return added, modified

    # ---- 併入整合工作區 ----

    def _merge_in(self, job: Job, seat: "_Seat", result: SourceResult, before: str, after: str) -> None:
        """把草稿裡這一份來源的成果併進整合工作區：重新走一次 kb ingest start → 放進頁面 → kb ingest commit。

        索引、搜尋索引、來源紀錄都由 kb 在整合工作區產生。頁面沒有和別的來源重疊時不需要模型；
        重疊（整合工作區裡那一頁已經被別的來源改過）時，由模型把兩個版本合成一頁。
        """
        source = f"raw/{result.name}"
        draft, main = Path(seat.root), Path(job.worktree)
        with self._locks[job.id]:
            self._phase(job, seat.worker, "併入中", result.name)
            _, listing = git(seat.root, "diff", "--name-status", "--no-renames", before, after, "--", "wiki")
            clean: list[tuple[str, str | None]] = []
            overlaps: list[tuple[str, str]] = []
            for line in listing.splitlines():
                status, _, path = line.partition("\t")
                if not path:
                    continue
                post = _read(draft / path)
                pre = None if status.startswith("A") else _show(seat.root, before, path)
                current = _read(main / path)
                if _same(current, post):
                    continue
                if _same(current, pre) or post is None:
                    clean.append((path, post))
                else:
                    overlaps.append((path, post))

            start = self._head(job.worktree)
            self._place_update(job, job.worktree, result.name)
            code, output = kb(job.worktree, "ingest", "start", source, *self._full(job, result.name))
            if code != 0:
                self._restore(job.worktree)
                result.ok, result.error = False, f"寫入與檢查都完成了，但併入時無法開始：\n{output[-TROUBLE_CHARS:]}"
                return
            for path, post in clean:
                target = main / path
                if post is None:
                    target.unlink(missing_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(post, encoding="utf-8", newline="\n")
            # 更新來源時，kb 要求「需要檢查的頁面」每一頁不是修改就是聲明不用改。草稿裡已經逐頁處理過：
            # 這裡沒有跟著變動的頁面，就是草稿看過後決定不改的，照樣聲明。
            try:
                review = list(json.loads((main / _INGEST_STATE_FILE).read_text(encoding="utf-8")).get("update", {}).get("review", {}))
            except (OSError, ValueError):
                review = []
            touched = {path for path, _ in clean} | {path for path, _ in overlaps}
            keep = [page for page in review if f"wiki/{page}.md" not in touched]
            if keep:
                kb(job.worktree, "ingest", "keep", *keep)

            task = ""
            if overlaps:
                drafts = "\n\n".join(f"=== 草稿的 {path} ===\n{post}" for path, post in overlaps)
                task = f"{briefs.MERGE_TASK.format(source=source)}\n\n要合併的頁面：{'、'.join(path for path, _ in overlaps)}\n\n{drafts}"
            else:
                code, output = kb(job.worktree, "ingest", "commit")
                if code != 0:
                    task = f"{briefs.FIX_TASK.format(source=source)}\n\n== kb ingest commit 的訊息 ==\n{output[-REPORT_CHARS * 3:]}"
            reason, report, trouble = "done", "", ""
            if task:
                with self._main_work(job, worker=seat.worker) as main_seat:
                    reason, report = self._converse(job, main_seat, task)
                    trouble = self._last_trouble.pop(main_seat.key, "")
                self._check_stop(job)
            if self._in_progress(job.worktree) or self._head(job.worktree) == start:
                if self._in_progress(job.worktree):
                    self._keep_for_rescue(job, result, job.worktree)
                self._restore(job.worktree)
                detail = trouble or report[-TROUBLE_CHARS:] or output[-TROUBLE_CHARS:]
                result.ok = False
                result.error = f"寫入與檢查都完成了，但併入時沒有通過（{FINISH_REASONS.get(reason, reason)}）：\n{detail}"
                return
            result.merged = [path[len("wiki/"):-len(".md")] for path, _ in overlaps]
            result.pages_added, result.pages_modified = self._changed_pages(job.worktree, start, self._head(job.worktree))
            self._carry_tests(job, seat.root, before, after)

    def _carry_tests(self, job: Job, draft: str, before: str, after: str) -> None:
        """檢查時在草稿加的檢索測試，在整合工作區重新加一次。加不進去（排名在整合後變了）就記下來，不影響這份來源。"""
        def tests(commit: str) -> list[dict[str, Any]]:
            try:
                return json.loads(_show(draft, commit, ".kb/query-tests.json") or "{}").get("tests", [])
            except ValueError:
                return []
        old = [json.dumps(item, sort_keys=True) for item in tests(before)]
        for test in tests(after):
            if json.dumps(test, sort_keys=True) in old:
                continue
            terms, expect = ",".join(test.get("terms", [])), (test.get("expect") or [""])[0]
            code, output = kb(job.worktree, "test", "add", "--terms", terms, "--expect", expect, "--rank", str(test.get("max_rank", 3)))
            if code != 0:
                job.messages.append(f"[提醒] 檢索測試「{terms} → {expect}」沒有加入：併入後這一頁的排名不符合要求。\n{output[-300:]}")

    # ---- 整包：規劃、流程走查 ----

    def _plan(self, job: Job) -> None:
        """整包的第一步：模型讀套件地圖、寫概觀頁、交出分工表。分工表不合格就報錯停下來，不會改用別的分法。"""
        job.wait_note = f"規劃完成後開始整理 {len(job.pending)} 份。"
        work_dir = paths.ingest_dir() / "work" / job.id
        map_name = job.plan["map"]
        with self._lock:
            sources = [name for name in job.pending if name != map_name]
        plan_file = work_dir / "plan.json"
        plan_file.unlink(missing_ok=True)
        (work_dir / "plan-sources.json").write_text(json.dumps([f"raw/{name}" for name in sources], ensure_ascii=False), encoding="utf-8")
        pre_groups = packmap.pre_group(work_dir / "raw", sources)
        # 先分頭讀檔：每一組各開一段對話讀完自己的檔案、交回摘要。規劃的那段對話只看地圖與摘要，不用自己把檔案讀進來。
        summaries = self._summarize_groups(job, work_dir / "raw", pre_groups)
        self._progress(job, "規劃中：寫概觀頁，再排出分工（這一步還不會整理個別檔案）")
        groups = "\n".join(f"第 {number} 組：{'、'.join(f'raw/{name}' for name in files)}" for number, files in enumerate(pre_groups, start=1))
        digest = "\n\n".join(f"【第 {number} 組：{'、'.join(item['files'])}】\n{item['text']}" for number, item in enumerate(summaries, start=1))
        result = SourceResult(name=map_name, kind=KIND_MAP)
        before = self._head(job.worktree)
        with self._main_work(job, label="整包規劃", phase="規劃中") as seat:
            try:
                started = briefs.start_source(kb, job.worktree, f"raw/{map_name}", self._budget())
            except briefs.BriefError as err:
                self._restore(job.worktree)
                raise IngestError(f"規劃沒有完成：{err}") from err
            schema = briefs.schema_text(job.worktree)
            task = "\n\n".join(filter(None, [
                briefs.PLAN_TASK.format(count=len(sources), map=f"raw/{map_name}", peek=PLAN_PEEK_FILES, flows=packmap.MAX_FLOWS, groups=groups),
                f"== 各組檔案的摘要 ==\n{digest}",
                f"== kb ingest start raw/{map_name} 的輸出 ==\n{started.text}",
                f"== SCHEMA.md（這個知識庫的分類方式與用語）==\n{schema}" if schema else "",
            ]))
            reason, result.author_report = self._converse(job, seat, task)
            trouble = self._last_trouble.pop(seat.key, "")
        self._check_stop(job)
        after = self._head(job.worktree)
        problem = ""
        if self._in_progress(job.worktree) or after == before:
            problem = f"概觀頁沒有寫完（{FINISH_REASONS.get(reason, reason)}）" + (f"。最後一次沒成功的動作：\n{trouble}" if trouble else "")
        else:
            try:
                plan = packmap.validate_plan(json.loads(plan_file.read_text(encoding="utf-8")), sources)
            except OSError:
                problem = "模型寫了概觀頁，但沒有交出分工表（沒有呼叫 submit_plan，或交出的分工表一直不合格）" + (f"。最後一次沒成功的動作：\n{trouble}" if trouble else "")
            except (ValueError, packmap.PlanError) as err:
                problem = f"分工表不合格：{err}"
        if problem:
            # 連概觀頁一起退回：重試時從乾淨的狀態重新規劃。
            self._restore(job.worktree)
            git(job.worktree, "reset", "-q", "--hard", before)
            raise IngestError(f"規劃沒有完成：{problem}")
        result.ok = True
        result.pages_added, result.pages_modified = self._changed_pages(job.worktree, before, after)
        overview = (result.pages_added + result.pages_modified)[0]
        with self._lock:
            job.plan.update(plan, overview=overview)
            job.sources.append(result)
            job.wait_note = ""
        self._changed(job)

    def _summarize_groups(self, job: Job, raw_dir: Path, groups: list[list[str]]) -> list[dict[str, Any]]:
        """規劃前分頭讀檔。同時進行，做完的記在 job.plan["summaries"]：中途失敗後重試，已經讀完的組不用重讀。

        任何一組沒有交出摘要就報錯停下來，不會少一組摘要照樣規劃。
        """
        def known() -> dict[tuple[str, ...], dict[str, Any]]:
            return {tuple(item["files"]): item for item in job.plan.get("summaries", []) if item.get("text")}

        todo = collections.deque((number, files) for number, files in enumerate(groups, start=1) if tuple(files) not in known())
        errors: list[str] = []
        stopped = threading.Event()

        def note() -> None:
            job.step = f"規劃中：先分頭讀檔，每一組交回摘要（已讀完 {len(known())}/{len(groups)} 組）"
            self._changed(job)

        def work() -> None:
            while not stopped.is_set():
                try:
                    number, files = todo.popleft()
                except IndexError:
                    return
                try:
                    text = self._summarize(job, raw_dir, number, files)
                except _Stopped:
                    stopped.set()
                    return
                except Exception as err:  # noqa: BLE001 - 記下來，其他組照常讀完，最後一起回報
                    if not isinstance(err, IngestError):
                        log.exception("讀檔摘要失敗")
                    errors.append(str(err) if isinstance(err, IngestError) else f"第 {number} 組發生未預期的錯誤：{err!r}")
                    continue
                with self._lock:
                    done = known()
                    done[tuple(files)] = {"files": files, "text": text}
                    job.plan["summaries"] = [done[tuple(item)] for item in groups if tuple(item) in done]
                note()

        job.step_started_at = time.time()
        note()
        threads = [threading.Thread(target=work, name=f"deska-summary-{job.id}-{index}", daemon=True) for index in range(min(self.per_kb(), len(todo)))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if stopped.is_set():
            raise _Stopped()
        self._check_stop(job)
        # 讀檔的對話不該改到任何檔案；萬一改了，還原成乾淨的狀態再開始規劃。
        self._restore(job.worktree)
        if errors:
            raise IngestError("規劃沒有完成：" + "；".join(errors))
        return [known()[tuple(files)] for files in groups]

    def _summarize(self, job: Job, raw_dir: Path, number: int, files: list[str]) -> str:
        while not self._slots.acquire(timeout=0.5):
            self._check_stop(job)
        worker = {"label": f"第 {number} 組", "phase": "閱讀中", "source": "、".join(files), "activity": "", "started_at": time.time()}
        with self._lock:
            job.workers.append(worker)
        seat = None
        try:
            self._changed(job)
            seat = self._open_seat(job, job.worktree, worker)
            task = briefs.SUMMARY_TASK.format(files="、".join(f"raw/{name}" for name in files)) + "\n\n" + briefs.files_text(raw_dir, files, self._budget())
            reason, report = self._converse(job, seat, task)
            self._last_trouble.pop(seat.key, None)
            self._check_stop(job)
            if reason != "done" or not report.strip():
                why = "模型沒有回覆內容" if reason == "done" else FINISH_REASONS.get(reason, reason)
                raise IngestError(f"第 {number} 組（{'、'.join(files)}）的摘要沒有完成：{why}" + (f"\n{report.strip()}" if report.strip() else ""))
            return report.strip()
        finally:
            if seat is not None:
                self._close_seat(job, seat)
            with self._lock:
                job.workers[:] = [item for item in job.workers if item is not worker]
            self._slots.release()

    def _walk_flows(self, job: Job) -> None:
        """整包的最後：把規劃時列出的流程各走一遍，寫成一頁，再對照原文檢查。走不成的記在清單上，不影響其他來源。"""
        flows = [flow for flow in job.plan.get("flows", []) if not flow.get("done")]
        if not flows or not any(item.ok and item.kind == KIND_SOURCE for item in job.sources):
            return
        self._progress(job, "流程走查中")
        for flow in flows:
            self._check_stop(job)
            result = SourceResult(name=f"流程：{flow['title']}", kind=KIND_FLOW)
            before = self._head(job.worktree)
            task = briefs.FLOW_TASK.format(title=flow["title"], start=flow["start"] or "（沒有指定，從概觀頁判斷）", hint=flow["hint"] or "（沒有）",
                                    overview=job.plan.get("overview", ""))
            with self._main_work(job, label=result.name, phase="寫入中") as seat:
                reason, result.author_report = self._converse(job, seat, task + self._overview_text(job))
                trouble = self._last_trouble.pop(seat.key, "")
                self._check_stop(job)
                after = self._head(job.worktree)
                if after == before:
                    self._restore(job.worktree)
                    result.error = FINISH_REASONS.get(reason, f"模型沒有做完（{reason}）") + (f"。最後一次沒成功的動作：\n{trouble}" if trouble else "")
                else:
                    self._restore(job.worktree)
                    result.ok, flow["done"] = True, True
                    result.pages_added, result.pages_modified = self._changed_pages(job.worktree, before, after)
                    result.checker_report = self._check_pages(job, seat, f"流程「{flow['title']}」", result.pages_added + result.pages_modified)
            with self._lock:
                job.sources.append(result)
            self._changed(job)

    # ---- 總檢查 ----

    def _final_review(self, job: Job) -> None:
        """同時寫的頁面彼此看不到對方：全部併入後找一次重複、補上彼此的連結。只有一份來源時不需要。"""
        with self._lock:
            done = [item for item in job.sources if item.ok and item.kind != KIND_REVIEW]
            pages = sorted({page for item in done for page in item.pages_added + item.pages_modified})
        pages = [page for page in pages if (Path(job.worktree) / "wiki" / f"{page}.md").exists()]
        if job.reviewed or sum(1 for item in done if item.kind == KIND_SOURCE) < 2 or len(pages) < 2:
            return
        self._progress(job, "總檢查中：找重複的頁面、補上連結")
        extra = ""
        if job.bundle and job.plan.get("overview"):
            shared = "；".join(f"{item['topic']} → {item['page']}" for item in job.plan.get("shared", []))
            extra = f"概觀頁 {job.plan['overview']} 要連到每一個模組的主要頁面。" + (f"共用主題只在負責的那一頁完整說明，其他頁連過去：{shared}。" if shared else "")
        result = SourceResult(name="總檢查", kind=KIND_REVIEW, ok=True)
        reports = []
        before = self._head(job.worktree)
        for offset in range(0, len(pages), REVIEW_BATCH_PAGES):
            batch = [page for page in pages[offset:offset + REVIEW_BATCH_PAGES] if (Path(job.worktree) / "wiki" / f"{page}.md").exists()]
            if len(batch) < 2:
                continue
            listing = "\n".join(f"- {page}｜{_title(Path(job.worktree) / 'wiki' / f'{page}.md')}" for page in batch)
            task = briefs.REVIEW_TASK.format(extra=extra, pages=listing)
            with self._main_work(job, label="總檢查", phase="總檢查中") as seat:
                reason, report = self._converse(job, seat, task)
                trouble = self._last_trouble.pop(seat.key, "")
            self._check_stop(job)
            reports.append(report)
            if git(job.worktree, "status", "--porcelain", "--", "wiki")[1].strip():
                code, output = kb(job.worktree, "commit", "總檢查：合併重複的頁面、補上連結")
                if code != 0:
                    self._restore(job.worktree)
                    result.ok, result.error = False, f"總檢查的修改沒有通過驗證，已還原成總檢查前的樣子：\n{output[-TROUBLE_CHARS:]}"
            elif reason != "done":
                result.ok = False
                result.error = FINISH_REASONS.get(reason, reason) + (f"。最後一次沒成功的動作：\n{trouble}" if trouble else "")
        result.checker_report = "\n\n".join(reports)[-REPORT_CHARS * 2:]
        result.pages_added, result.pages_modified = self._changed_pages(job.worktree, before, self._head(job.worktree))
        with self._lock:
            job.reviewed = result.ok
            job.sources = [item for item in job.sources if item.kind != KIND_REVIEW] + [result]
        self._changed(job)

    # ---- 和模型的一段對話 ----

    def _describe(self, call: dict[str, Any]) -> str:
        """把模型的一次工具呼叫寫成一句給人看的話。"""
        arguments = call.get("input") if isinstance(call.get("input"), dict) else {}
        name = call.get("name", "")
        if name == "kb":
            return f"執行 kb {str(arguments.get('args', '')).strip()[:80]}"
        if name in ("write_page", "read_page", "delete_page"):
            return f"{ {'write_page': '寫入頁面', 'read_page': '閱讀', 'delete_page': '刪除頁面'}[name] } {arguments.get('path', '')}"
        return {"list_pages": "列出現有頁面", "submit_plan": "交出分工表"}.get(name, f"使用 {name}")

    def _converse(self, job: Job, seat: "_Seat", task: str, follow_up: bool = False, halt_on_commit_failure: bool = False) -> tuple[str, str]:
        """開一段新的對話交辦任務，等它結束。回傳（結束原因, 最後的回覆）。被要求停止時丟出 _Stopped。
        follow_up 為真時不開新對話，接在這個座位上一段對話後面說：模型還記得剛才做了什麼。
        halt_on_commit_failure 為真時，模型執行 kb ingest commit 沒通過就把這段對話停下來，回傳 "commit_failed"
        （訊息放在 self._commit_failure）：不讓它在這段很長的對話裡反覆修，呼叫端會另開短對話處理。"""
        client, worker = seat.client, seat.worker
        previous = self._last_session.get(seat.key) if follow_up else None
        try:
            if previous:
                session = client.send_message(previous[0], task)
            else:
                session = client.create_session(task)
        except (ApiError, OSError) as err:
            self._check_stop(job)
            return "error", f"無法交辦：{err}"
        last_seq, report, error, steps, resumes = (previous[1] if previous else 0), "", "", 0, 0
        calls_text: dict[Any, str] = {}
        self._last_trouble.pop(seat.key, None)
        worker["activity"] = ""
        # 這一次向模型提問的統計：什麼時候送出、什麼時候收到第一個字、各種內容收到多少字。
        ask = {"at": time.time(), "first": 0.0, "thinking": 0, "writing": 0, "calling": 0}
        running_tools = 0
        halted = False
        self._commit_failure.pop(seat.key, None)
        self._model_state(job, worker, MODEL_WAITING)
        while True:
            self._check_stop(job)
            try:
                for event in client.stream_events(session["id"], after=last_seq):
                    last_seq = event.get("seq", last_seq)
                    kind = event.get("type")
                    if kind in _DELTA_STATES:
                        piece = str(event.get("text", ""))
                        count = int(event.get("chars", 0) or 0) if kind == "toolcall.delta" else len(piece)
                        state = _DELTA_STATES[kind]
                        if not ask["first"]:
                            ask["first"] = time.time()
                        ask[state] += count
                        self._model_progress(job, worker, state, count, piece if kind == "reasoning.delta" else "")
                    elif kind == "assistant.message":
                        if event.get("text"):
                            report = event["text"]
                        calls = event.get("toolCalls") or []
                        for call in calls:
                            calls_text[call.get("id")] = self._describe(call)
                        steps += 1
                        now = time.time()
                        sent = (event.get("usage") or {}).get("inputTokens")
                        log.info("ingest: [%s %s] 第 %d 步：送出 %s token，%.1f 秒後收到第一個字，思考 %d 字、回覆 %d 字、工具內容 %d 字，共 %.1f 秒",
                                 worker.get("label", ""), worker.get("phase", ""), steps, sent if sent is not None else "?",
                                 (ask["first"] or now) - ask["at"], ask["thinking"], ask["writing"], ask["calling"], now - ask["at"])
                        self._last_step[seat.key] = {"finish": str(event.get("finishReason") or ""), "calls": len(calls),
                                                     "output": (event.get("usage") or {}).get("outputTokens"),
                                                     "thinking": ask["thinking"], "writing": ask["writing"], "calling": ask["calling"]}
                        worker["activity"] = f"第 {steps} 步：" + (self._describe(calls[-1]) if calls else "撰寫回報")
                        running_tools = len(calls)
                        if calls:
                            self._model_state(job, worker, MODEL_TOOL, self._describe(calls[0]))
                        else:
                            self._changed(job)
                    elif kind == "tool.started":
                        self._model_state(job, worker, MODEL_TOOL, calls_text.get(event.get("callId"), str(event.get("name", ""))), save=False)
                    elif kind == "tool.result":
                        output = str(event.get("output", ""))
                        failed_kb = "[kb 結束碼" in output and "結束碼 0]" not in output
                        if halt_on_commit_failure and not halted and failed_kb and _COMMIT_CALL.search(calls_text.get(event.get("callId"), "")):
                            halted = True
                            self._commit_failure[seat.key] = output
                            log.info("ingest: [%s] 模型執行 kb ingest commit 沒有通過，停下這段對話，改由短對話修正", worker.get("label", ""))
                            try:
                                client.interrupt(session["id"])
                            except (ApiError, OSError):
                                pass
                        if not event.get("ok", True) or "[錯誤]" in output or "結束碼 0]" not in output and "[kb 結束碼" in output:
                            self._last_trouble[seat.key] = f"{calls_text.get(event.get('callId'), event.get('name', ''))}\n{output[-TROUBLE_CHARS:]}"
                        running_tools -= 1
                        if running_tools <= 0:
                            # 工具都做完了，接下來是把結果交回模型，等它的下一步。
                            ask = {"at": time.time(), "first": 0.0, "thinking": 0, "writing": 0, "calling": 0}
                            self._model_state(job, worker, MODEL_WAITING, save=False)
                    elif kind == "error":
                        error = event.get("message", "")
                    elif kind == "turn.finished":
                        reason = event.get("reason", "done")
                        if halted:
                            self._last_session[seat.key] = (session["id"], last_seq)
                            return "commit_failed", report[-REPORT_CHARS:]
                        if reason == "error" and resumes < ERROR_RESUMES:
                            # 模型沒回應或回應中斷時，只在這裡重試（底層不重試），次數與原因都顯示在畫面上。
                            resumes += 1
                            log.info("ingest: [%s] 模型回應中斷（%s），接續同一段對話重試第 %d 次（最多 %d 次）", worker.get("label", ""), error, resumes, ERROR_RESUMES)
                            self._model_state(job, worker, MODEL_RETRY, f"模型回應中斷，重試第 {resumes} 次（最多 {ERROR_RESUMES} 次）：{error or '沒有說明原因'}"[:RETRY_NOTE_CHARS])
                            self._wait(job, RESUME_DELAYS[min(resumes, len(RESUME_DELAYS)) - 1])
                            try:
                                client.resume(session["id"])
                            except (ApiError, OSError):
                                pass
                            else:
                                ask = {"at": time.time(), "first": 0.0, "thinking": 0, "writing": 0, "calling": 0}
                                continue
                        text = report[-REPORT_CHARS:] + (f"\n（錯誤：{error}）" if reason == "error" and error else "")
                        self._last_session[seat.key] = (session["id"], last_seq)
                        return reason, text
                    self._check_stop(job)
            except (urllib.error.URLError, OSError, ApiError):
                self._check_stop(job)
                if not seat.service.running:
                    return "error", "入庫服務意外結束"
                time.sleep(1)

    def _wait(self, job: Job, seconds: float) -> None:
        """等一下再重試；等的時候仍然可以被停止。"""
        until = time.time() + seconds
        while time.time() < until:
            self._check_stop(job)
            time.sleep(0.2)

    def _model_state(self, job: Job, worker: dict[str, Any], state: str, note: str = "", save: bool = True) -> None:
        """模型目前在做什麼換了一種（等待、思考、回覆、執行工具、重試）：重新計時並通知介面。"""
        now = time.time()
        worker.update({"model_state": state, "model_since": now, "model_chars": 0, "model_last_at": now, "model_tail": "", "model_note": note})
        self._notify(job, save)

    def _model_progress(self, job: Job, worker: dict[str, Any], state: str, chars: int, piece: str) -> None:
        """收到模型的一小段輸出：累計字數，介面最多一秒更新一次。"""
        now = time.time()
        switched = worker.get("model_state") != state
        if switched:
            worker.update({"model_state": state, "model_since": now, "model_chars": 0, "model_tail": "", "model_note": ""})
        worker["model_chars"] = worker.get("model_chars", 0) + chars
        worker["model_last_at"] = now
        if piece:
            worker["model_tail"] = (worker.get("model_tail", "") + piece)[-THINKING_TAIL_CHARS:]
        # 換了一種狀態要馬上讓介面知道。只是字數增加時不在這裡通知：這裡是讀取模型輸出的迴圈，模型每吐幾個字就會進來一次，
        # 通知介面只要慢一點，整段對話就會被拖慢好幾百倍。改成記下「有變動」，由另一條執行緒每秒通知一次。
        if switched:
            self._notify(job, save=False)
        else:
            self._dirty.add(job.id)

    def _notify(self, job: Job, save: bool) -> None:
        self._dirty.discard(job.id)
        if save:
            self._changed(job)
            return
        # 只是模型的狀態在變：通知介面就好，不需要每次都把所有工作寫回磁碟。
        self._tell(job)

    def _tell(self, job: Job) -> None:
        started = time.time()
        try:
            self._on_change(job)
        except Exception:  # noqa: BLE001 - 介面更新失敗不能中斷入庫
            log.exception("on_change 失敗")
        took = time.time() - started
        if took >= SLOW_NOTIFY_SECONDS:
            # 通知介面應該是幾毫秒的事。變慢時記下來：它會直接拖慢入庫。
            log.warning("ingest: 通知介面花了 %.1f 秒（應該遠小於 1 秒）", took)

    def _progress_ticker(self) -> None:
        """每秒把「模型又多輸出了一些」通知介面一次。和讀取模型輸出的迴圈分開，介面再慢也不會拖慢入庫。"""
        while not self._ticker_stop.wait(PROGRESS_NOTIFY_SECONDS):
            for job_id in list(self._dirty):
                self._dirty.discard(job_id)
                job = self._get(job_id)
                if job is not None and job.state in (STATE_WORKING, STATE_CONVERTING):
                    self._tell(job)


@dataclass
class _Seat:
    """一個工作區，加上在它上面跑的入庫服務。worker 是介面上顯示它進度的那一列。"""
    key: str
    root: str
    service: AgentService
    client: AgentClient
    worker: dict[str, Any]


@dataclass
class _Unit:
    """可以和別項同時進行的一項工作：一份來源，或整包裡的一組（組內依序）。"""
    index: int
    label: str
    sources: list[str]
    note: str = ""
    wave: int = 0


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _show(root: str, commit: str, path: str) -> str | None:
    code, output = git(root, "show", f"{commit}:{path}")
    return output if code == 0 else None


def _same(left: str | None, right: str | None) -> bool:
    """兩個版本的頁面是否相同。updated 欄位由 kb 在 commit 當天蓋上，跨日時會不同，不算差異。"""
    if left is None or right is None:
        return left is right
    def clean(text: str) -> str:
        return "\n".join(line.rstrip() for line in text.strip().splitlines() if not line.startswith("updated:"))
    return clean(left) == clean(right)


def _title(path: Path) -> str:
    for line in (_read(path) or "").splitlines()[:12]:
        if line.startswith("title:"):
            return line[len("title:"):].strip()
    return ""


class _Stopped(Exception):
    """這筆工作被要求停止（使用者按了停止，或 Deska 正在結束）。"""
