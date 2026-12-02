"""「加入我的知識庫」的背景流程：轉檔 → 在獨立的 git worktree 入庫 → 等使用者確認後合併。

整個流程不碰知識庫的主工作區（問答正在讀的那一份），直到使用者按下合併。
合併只做快轉（fast-forward）；主工作區在這段期間被別的方式改過時不會硬合，改請使用者決定。

分工照 wiki-maintain skill：派工者是這裡的程式（只排順序、派工、收回報），
作者與檢查者各是入庫服務上一段全新的對話。一次只處理一份來源、一個入庫工作。
"""
from __future__ import annotations

import json
import logging
import os
import queue
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import converter, kbmanager, paths
from .client import AgentClient, ApiError
from .service import AgentService, ServiceError, build_ingest_env
from .settings import Settings

log = logging.getLogger("deska")

STATE_QUEUED = "queued"
STATE_CONVERTING = "converting"
STATE_WORKING = "working"
STATE_READY = "ready"        # 入庫完成，等使用者決定要不要合併
STATE_MERGED = "merged"
STATE_DISCARDED = "discarded"
STATE_FAILED = "failed"
FINAL_STATES = (STATE_MERGED, STATE_DISCARDED, STATE_FAILED)
GIT_TIMEOUT_SECONDS = 120
KB_TIMEOUT_SECONDS = 300
REPORT_CHARS = 1200
_INGEST_STATE_FILE = ".kb/ingest-state.json"
_CREATE_NO_WINDOW = 0x08000000

AUTHOR_TASK = (
    "你是作者。請用 wiki-maintain skill 的「處理一份來源的步驟」處理這一份來源：`{source}`。\n"
    "只處理這一份，做到 kb ingest commit 顯示「ingest 完成」。不要處理其他來源，不要再派工。\n"
    "kb ingest start 的第一行會顯示來源「共 N 行」。超過 5000 行時，先不要寫頁面：執行 kb ingest abort，回報「來源太長」。\n"
    "kb ingest commit 連續 3 次沒通過時，執行 kb ingest abort，回報失敗與最後一次的錯誤訊息。\n"
    "完成後只回報這幾項：來源檔、新增的頁面代號、修改的頁面代號、成功或失敗、沒解決的問題。"
)
CHECKER_TASK = (
    "你是檢查者。作者剛處理完來源 `{source}`，新增或修改了這些頁面：{pages}。\n"
    "請用 wiki-maintain skill 的「檢查者的步驟」檢查這些頁面。不要處理其他來源，不要再派工。\n"
    "完成後只回報這幾項：檢查了哪些頁面、修正了什麼（哪一頁、哪一句、為什麼）、新增了哪些檢索測試、沒解決的問題。"
)


@dataclass
class SourceResult:
    name: str
    ok: bool = False
    pages_added: list[str] = field(default_factory=list)
    pages_modified: list[str] = field(default_factory=list)
    author_report: str = ""
    checker_report: str = ""
    error: str = ""


@dataclass
class Job:
    id: str
    kb_name: str
    kb_title: str
    kb_root: str
    inputs: list[str]
    mode: str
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

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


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
        if item.kind != "local":
            reason = "共享知識庫是唯讀的。要加入內容，請先到設定頁的「知識庫」，在這個知識庫按「取得可編輯的複本」"
        elif item.problem:
            reason = item.problem
        else:
            reason = writable_check(item.target)
        result.append({"name": item.name, "title": item.title or item.name, "target": item.target, "kind": item.kind,
                       "enabled": item.enabled, "writable": reason == "", "reason": reason})
    return result


class IngestManager:
    def __init__(self, get_settings: Callable[[], Settings], on_change: Callable[[Job], None]) -> None:
        self._get_settings = get_settings
        self._on_change = on_change
        self._jobs: dict[str, Job] = {}
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._service = AgentService(on_log=lambda line: log.info("ingest: %s", line), config="ingest.config.ts")
        self._stopping = False
        self._load()

    # ---- 對外 ----

    def jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [job.as_dict() for job in sorted(self._jobs.values(), key=lambda j: j.created_at)]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.state in (STATE_QUEUED, STATE_CONVERTING, STATE_WORKING))

    def ready_count(self) -> int:
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.state == STATE_READY)

    def submit(self, inputs: list[str], kb_target: str, mode: str) -> Job:
        choice = next((item for item in targets() if item["target"] == kb_target), None)
        if choice is None:
            raise IngestError("找不到這個知識庫，請重新選擇")
        if not choice["writable"]:
            raise IngestError(f"不能加入「{choice['title']}」：{choice['reason']}")
        if not self._get_settings().model.is_configured:
            raise IngestError("還沒設定模型。請先到設定頁填入模型 URL 與模型名稱")
        if mode == converter.MODE_PRECISE:
            ready, reason = converter.precise_ready(self._get_settings().model)
            if not ready:
                raise IngestError(f"精準方式目前不能用：{reason}")
        job = Job(id=time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2), kb_name=choice["name"], kb_title=choice["title"],
                  kb_root=kb_target, inputs=[str(item) for item in inputs], mode=mode)
        with self._lock:
            self._jobs[job.id] = job
        self._queue.put(job.id)
        self._ensure_worker()
        self._changed(job)
        return job

    def merge(self, job_id: str) -> tuple[bool, str]:
        job = self._get(job_id)
        if job is None or job.state != STATE_READY:
            return False, "這個入庫工作目前不能合併"
        root = job.kb_root
        if (Path(root) / _INGEST_STATE_FILE).exists():
            return False, "知識庫的主工作區有一份來源正在處理中，請先完成或放棄（kb ingest abort）再合併"
        code, output = git(root, "merge", "--ff-only", job.branch)
        if code != 0:
            return False, ("無法自動合併：入庫期間，知識庫的主工作區有了其他變更（或有未 commit 的修改）。"
                           f"可以先處理那些變更再按一次合併，或捨棄這次入庫後重新加入。git 的訊息：{output[-300:]}")
        self._remove_worktree(job, delete_branch=True)
        job.state, job.step = STATE_MERGED, "已合併到知識庫"
        self._changed(job)
        return True, f"已合併到「{job.kb_title}」。知識庫會自動重新載入，進行中的問答不受影響。"

    def discard(self, job_id: str) -> tuple[bool, str]:
        job = self._get(job_id)
        if job is None or job.state not in (STATE_READY, STATE_FAILED):
            return False, "這個入庫工作目前不能捨棄"
        self._remove_worktree(job, delete_branch=True)
        job.state, job.step = STATE_DISCARDED, "已捨棄，知識庫沒有變動"
        self._changed(job)
        return True, "已捨棄這次入庫，知識庫沒有變動。"

    def dismiss(self, job_id: str) -> None:
        """把已經結束的工作從清單拿掉。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.state in FINAL_STATES:
                if job.state == STATE_FAILED:
                    self._remove_worktree(job, delete_branch=True)
                del self._jobs[job_id]
        self._save()

    def stop(self) -> None:
        self._stopping = True
        self._service.stop()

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
        """只保存「等使用者決定」的工作：重新啟動 Deska 後還能合併或捨棄。"""
        with self._lock:
            keep = [job.as_dict() for job in self._jobs.values() if job.state == STATE_READY]
        try:
            self._state_file().write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            log.warning("無法寫入入庫狀態檔", exc_info=True)

    def _load(self) -> None:
        try:
            saved = json.loads(self._state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in saved if isinstance(saved, list) else []:
            try:
                raw["sources"] = [SourceResult(**item) for item in raw.get("sources", [])]
                job = Job(**raw)
            except TypeError:
                continue
            if job.state == STATE_READY and Path(job.worktree).exists():
                self._jobs[job.id] = job

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, name="deska-ingest", daemon=True)
                self._worker.start()

    def _work(self) -> None:
        while not self._stopping:
            try:
                job_id = self._queue.get(timeout=1)
            except queue.Empty:
                return
            job = self._get(job_id)
            if job is None:
                continue
            try:
                self._process(job)
            except IngestError as err:
                self._fail(job, str(err))
            except Exception as err:  # noqa: BLE001 - 任何未預期的錯誤都要變成這個工作的失敗，不能讓背景執行緒結束
                log.exception("入庫失敗")
                self._fail(job, f"發生未預期的錯誤：{err!r}")
            finally:
                self._service.stop()

    def _fail(self, job: Job, message: str) -> None:
        job.state, job.error, job.step = STATE_FAILED, message, "沒有完成"
        self._remove_worktree(job, delete_branch=True)
        self._changed(job)

    def _progress(self, job: Job, step: str, state: str | None = None) -> None:
        job.step = step
        job.step_started_at = time.time()
        job.activity = ""
        if state:
            job.state = state
        self._changed(job)

    def _remove_worktree(self, job: Job, delete_branch: bool) -> None:
        if job.worktree:
            git(job.kb_root, "worktree", "remove", "--force", job.worktree)
            shutil.rmtree(job.worktree, ignore_errors=True)
            git(job.kb_root, "worktree", "prune")
        if delete_branch and job.branch:
            git(job.kb_root, "branch", "-D", job.branch)
        shutil.rmtree(paths.ingest_dir() / "work" / job.id, ignore_errors=True)

    # ---- 一個入庫工作 ----

    def _process(self, job: Job) -> None:
        settings = self._get_settings()

        self._progress(job, "檢查檔案並轉檔", STATE_CONVERTING)
        items = converter.scan(job.inputs)
        prepared = converter.prepare(items, paths.ingest_dir() / "work" / job.id, job.mode, settings.model)
        job.messages = prepared.messages
        if not prepared.sources:
            raise IngestError("沒有可以加入的檔案。" + ("原因見下方訊息。" if prepared.messages else ""))

        self._progress(job, "準備獨立的工作區", STATE_WORKING)
        problem = writable_check(job.kb_root)
        if problem:
            raise IngestError(problem)
        self._prepare_worktree(job)
        raw_dir = Path(job.worktree) / "raw"
        raw_dir.mkdir(exist_ok=True)
        for entry in prepared.folder.iterdir():
            destination = raw_dir / entry.name
            if entry.is_dir():
                shutil.copytree(entry, destination, dirs_exist_ok=True)
            else:
                shutil.copyfile(entry, destination)

        token = secrets.token_hex(24)
        try:
            self._service.start(settings, build_ingest_env(settings, token, job.worktree))
        except ServiceError as err:
            raise IngestError(f"入庫服務沒有啟動成功：{err}") from err
        assert self._service.url is not None
        client = AgentClient(self._service.url, token)

        total = len(prepared.sources)
        for index, name in enumerate(prepared.sources, start=1):
            result = SourceResult(name=name)
            job.sources.append(result)
            self._one_source(job, client, result, f"（{index}/{total}）")
            self._changed(job)

        # 沒被任何文件引用的圖片、失敗來源留下的檔案，都不該留在工作區。
        git(job.worktree, "clean", "-fdq", "raw")
        succeeded = [item for item in job.sources if item.ok]
        if not succeeded:
            raise IngestError("沒有任何一份來源整理成功。" + "；".join(f"{item.name}：{item.error}" for item in job.sources if item.error))
        code, lint = kb(job.worktree, "lint")
        if code != 0:
            job.messages.append("[提醒] 知識庫檢查（kb lint）有項目需要注意：\n" + lint[-REPORT_CHARS:])
        self._progress(job, f"完成 {len(succeeded)} 份，等你確認是否合併", STATE_READY)

    def _prepare_worktree(self, job: Job) -> None:
        """同一個知識庫若已有等待合併的入庫，就接在它後面做（同一個工作區），之後一次合併。"""
        with self._lock:
            earlier = next((other for other in self._jobs.values()
                            if other.id != job.id and other.state == STATE_READY and other.kb_root == job.kb_root), None)
            if earlier is not None:
                job.worktree, job.branch = earlier.worktree, earlier.branch
                job.sources = list(earlier.sources)
                job.messages = earlier.messages + job.messages
                del self._jobs[earlier.id]
                return
        job.branch = f"deska/ingest-{job.id}"
        job.worktree = str(paths.ingest_dir() / "wt" / job.id)
        Path(job.worktree).parent.mkdir(parents=True, exist_ok=True)
        git(job.kb_root, "worktree", "prune")
        code, output = git(job.kb_root, "worktree", "add", "-b", job.branch, job.worktree)
        if code != 0:
            raise IngestError(f"無法建立獨立的工作區：{output[-300:]}")

    def _head(self, job: Job) -> str:
        return git(job.worktree, "rev-parse", "HEAD")[1].strip()

    def _one_source(self, job: Job, client: AgentClient, result: SourceResult, position: str) -> None:
        source = f"raw/{result.name}"
        before = self._head(job)

        self._progress(job, f"整理 {result.name}{position}")
        reason, result.author_report = self._converse(client, AUTHOR_TASK.format(source=source), job)
        in_progress = (Path(job.worktree) / _INGEST_STATE_FILE).exists()
        after = self._head(job)
        if in_progress or after == before:
            # 作者沒做完：把工作區還原成乾淨的狀態，這份來源算失敗，其他來源照常進行。
            kb(job.worktree, "ingest", "abort")
            git(job.worktree, "checkout", "--", "wiki")
            git(job.worktree, "clean", "-fdq", "wiki", "assets")
            (Path(job.worktree) / source).unlink(missing_ok=True)
            result.error = {"done": "模型說做完了，但沒有完成 kb ingest commit"}.get(reason, f"模型沒有做完（{reason}）")
            return
        result.ok = True
        result.pages_added, result.pages_modified = self._changed_pages(job, before, after)

        pages = result.pages_added + result.pages_modified
        if not pages:
            return
        self._progress(job, f"對照原文檢查 {result.name}{position}")
        _, result.checker_report = self._converse(client, CHECKER_TASK.format(source=source, pages="、".join(pages)), job)
        if (Path(job.worktree) / _INGEST_STATE_FILE).exists():
            kb(job.worktree, "ingest", "abort")
        # 檢查者改了頁面卻沒有 commit 時替它 commit；通不過驗證就放棄那些修改，保留作者的版本。
        if git(job.worktree, "status", "--porcelain", "--", "wiki")[1].strip():
            code, _ = kb(job.worktree, "commit", f"檢查 {source}：依原文修正")
            if code != 0:
                git(job.worktree, "checkout", "--", "wiki")
                git(job.worktree, "clean", "-fdq", "wiki")
                result.checker_report += "\n（檢查者的修改沒有通過驗證，已還原成作者的版本）"

    def _changed_pages(self, job: Job, before: str, after: str) -> tuple[list[str], list[str]]:
        _, output = git(job.worktree, "diff", "--name-status", "--no-renames", before, after, "--", "wiki")
        added, modified = [], []
        for line in output.splitlines():
            status, _, path = line.partition("\t")
            if not path.endswith(".md"):
                continue
            page = path[len("wiki/"):-len(".md")]
            (added if status.startswith("A") else modified).append(page)
        return added, modified

    def _describe(self, call: dict[str, Any]) -> str:
        """把模型的一次工具呼叫寫成一句給人看的話。"""
        arguments = call.get("input") if isinstance(call.get("input"), dict) else {}
        name = call.get("name", "")
        if name == "kb":
            return f"執行 kb {str(arguments.get('args', '')).strip()[:80]}"
        if name == "write_page":
            return f"寫入頁面 {arguments.get('path', '')}"
        if name == "read_page":
            return f"閱讀 {arguments.get('path', '')}"
        if name == "load_skill":
            return "載入工作規則"
        return {"list_pages": "列出現有頁面", "read_file": "讀取較長的內容"}.get(name, f"使用 {name}")

    def _converse(self, client: AgentClient, task: str, job: Job | None = None) -> tuple[str, str]:
        """開一段新的對話交辦任務，等它結束。回傳（結束原因, 最後的回覆）。"""
        try:
            session = client.create_session(task)
        except (ApiError, OSError) as err:
            return "error", f"無法交辦：{err}"
        last_seq, report, error, steps = 0, "", "", 0
        if job is not None:
            job.activity = "等待模型回應"
            self._changed(job)
        while not self._stopping:
            try:
                for event in client.stream_events(session["id"], after=last_seq):
                    last_seq = event.get("seq", last_seq)
                    kind = event.get("type")
                    if kind == "assistant.message":
                        if event.get("text"):
                            report = event["text"]
                        calls = event.get("toolCalls") or []
                        if job is not None:
                            steps += 1
                            job.activity = f"第 {steps} 步：" + (self._describe(calls[-1]) if calls else "撰寫回報")
                            self._changed(job)
                    elif kind == "error":
                        error = event.get("message", "")
                    elif kind == "turn.finished":
                        reason = event.get("reason", "done")
                        text = report[-REPORT_CHARS:] + (f"\n（錯誤：{error}）" if reason == "error" and error else "")
                        return reason, text
            except (urllib.error.URLError, OSError, ApiError):
                if not self._service.running:
                    return "error", "入庫服務意外結束"
                time.sleep(1)
        return "interrupted", report[-REPORT_CHARS:]
