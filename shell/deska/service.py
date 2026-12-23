"""背景的 Agent 服務（AgentCreator 骨幹，Node 行程）：啟動、取得網址、停止。"""
from __future__ import annotations

import collections
import os
import re
import secrets
import subprocess
import threading
from typing import Callable

from . import catalog, exttools, paths, skills
from .settings import Settings

STARTUP_TIMEOUT_SECONDS = 40
STOP_TIMEOUT_SECONDS = 5
LOG_TAIL_LINES = 40
_URL_LINE = re.compile(r"HTTP server 已啟動：(http://127\.0\.0\.1:\d+)")
_MCP_WARNING = re.compile(r"MCP server (\S+) 連線失敗：(.+)")
_CREATE_NO_WINDOW = 0x08000000


class ServiceError(Exception):
    """服務起不來。訊息已經寫成可以直接給使用者看的文字。"""


def build_env(settings: Settings, token: str, with_catalog: bool = True) -> dict[str, str]:
    """把設定頁的值轉成骨幹認得的環境變數。金鑰只存在於子行程的環境，不寫進任何檔案。"""
    model = settings.model
    env = dict(os.environ)
    env.update({
        "AGENT_API_FORMAT": model.api_format,
        "AGENT_BASE_URL": model.base_url,
        "AGENT_MODEL": model.model,
        "AGENT_API_KEY": model.api_key,
        "AGENT_API_KEY_HEADER": model.api_key_header,
        "AGENT_SERVER_TOKEN": token,
        "DESKA_CONTEXT_LENGTH": str(model.context_length or ""),
        "DESKA_MAX_OUTPUT_TOKENS": str(model.max_output_tokens or ""),
        "DESKA_CUSTOM_PROMPT": model.custom_prompt,
        "DESKA_SEND_IMAGES": "1" if model.supports_images else "0",
        "DESKA_MAX_TURN_MINUTES": str(model.max_turn_minutes or ""),
        "DESKA_MAX_STEPS": str(model.max_steps or ""),
        "DESKA_MODEL_TIMEOUT_SECONDS": str(model.request_timeout_seconds or ""),
        "DESKA_REASONING_EFFORT": model.reasoning_effort.strip().lower(),
        "DESKA_SUBAGENTS": "1" if model.use_subagents else "0",
        "DESKA_SESSIONS_DIR": str(paths.sessions_dir()),
        "LLM_WIKI_CONFIG": str(paths.wiki_config_file()),
        # 服務只連本機與公司內的模型閘道；避免 Node 把 127.0.0.1 也送進系統代理。
        "NO_PROXY": ",".join(filter(None, [os.environ.get("NO_PROXY", ""), "127.0.0.1,localhost"])),
    })
    if with_catalog:
        env["DESKA_KB_CATALOG_FILE"] = str(catalog.write(model.context_length))
    if paths.wiki_mcp_script().exists():
        env["DESKA_WIKI_MCP"] = str(paths.wiki_mcp_script())
        env["DESKA_WIKI_CONFIG"] = str(paths.wiki_config_file())
    else:
        env.pop("DESKA_WIKI_MCP", None)
    # 使用者加入的外部工具（MCP 伺服器）。含金鑰，和模型的金鑰一樣只放在子行程的環境裡。
    env["DESKA_EXTERNAL_TOOLS"] = exttools.env_value(exttools.load())
    # skill：要掃描的資料夾（使用者自己的、隨附的）與停用的名稱。
    env.update(skills.env_values())
    return env


def build_ingest_env(settings: Settings, token: str, workspace: str) -> dict[str, str]:
    """入庫服務的環境變數：同一組模型設定，加上這一次入庫的工作區。"""
    # 入庫服務不需要目錄，也不能去更新「問答服務目前用的目錄」的紀錄。
    settings = settings.for_organizing()
    env = build_env(settings, token, with_catalog=False)
    for name in ("DESKA_WIKI_MCP", "DESKA_WIKI_CONFIG", "DESKA_CUSTOM_PROMPT", "DESKA_EXTERNAL_TOOLS", "DESKA_SKILLS_DIRS", "DESKA_SKILLS_OFF"):
        env.pop(name, None)
    env.update({
        "DESKA_INGEST_WORKSPACE": workspace,
        "DESKA_KB_CLI": str(paths.kb_cli_script()),
        "DESKA_SESSIONS_DIR": str(paths.ingest_dir() / "sessions"),
    })
    return env


def new_token() -> str:
    return secrets.token_hex(24)


def build_notes_env(settings: Settings, token: str, notes_dir: str) -> dict[str, str]:
    """筆記助理的環境變數：同一組模型設定，加上筆記資料夾。不帶知識庫、外部工具、skill 與使用者給問答的額外指示。"""
    env = build_env(settings, token, with_catalog=False)
    for name in ("DESKA_WIKI_MCP", "DESKA_WIKI_CONFIG", "DESKA_CUSTOM_PROMPT", "DESKA_EXTERNAL_TOOLS", "DESKA_SKILLS_DIRS", "DESKA_SKILLS_OFF"):
        env.pop(name, None)
    env.update({"DESKA_NOTES_DIR": notes_dir, "DESKA_SESSIONS_DIR": str(paths.note_sessions_dir()), "DESKA_SUBAGENTS": "0"})
    return env


class AgentService:
    def __init__(self, on_log: Callable[[str], None] | None = None, config: str = "agent.config.ts") -> None:
        self._on_log = on_log or (lambda line: None)
        self._config = config
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.RLock()
        self._tail: collections.deque[str] = collections.deque(maxlen=LOG_TAIL_LINES)
        self.url: str | None = None
        self.token: str = ""
        self.warnings: list[str] = []
        # 每次成功啟動加一，讓事件訂閱知道服務換過了、要重新連線。
        self.generation = 0

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None and self.url is not None

    def start(self, settings: Settings, env: dict[str, str] | None = None) -> None:
        """啟動服務。env 沒給時用問答服務的環境變數；有給時必須用和這次相同的 token（見 new_token）。"""
        with self._lock:
            self.stop()
            node = paths.node_exe()
            if not node:
                raise ServiceError("找不到 Node.js。安裝包應該內附 runtime/node；開發環境請安裝 Node 22.18 以上")
            if not settings.model.is_configured:
                raise ServiceError("還沒設定模型。請到設定頁填入模型 URL 與模型名稱")
            cli = paths.agent_dir() / "src" / "cli.ts"
            if not cli.exists():
                raise ServiceError(f"找不到 Agent 服務的程式：{cli}")

            if env is None:
                self.token = secrets.token_hex(24)
                env = build_env(settings, self.token)
            else:
                self.token = env["AGENT_SERVER_TOKEN"]
            self.warnings = []
            self._tail.clear()
            ready = threading.Event()
            found: dict[str, str] = {}
            process = subprocess.Popen(  # noqa: S603 - 執行的是內附的 node 與固定的腳本
                [node, *paths.node_flags(), str(cli), "serve", "--port", "0", "--config", str(paths.agent_dir() / self._config)],
                cwd=str(paths.agent_dir()),
                env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            self._process = process

            def pump() -> None:
                assert process.stdout is not None
                for raw in process.stdout:
                    line = raw.rstrip()
                    if not line:
                        continue
                    self._tail.append(line)
                    self._on_log(line)
                    warning = _MCP_WARNING.search(line)
                    if warning:
                        self.warnings.append(self._describe_failure(warning.group(1), warning.group(2)))
                    match = _URL_LINE.search(line)
                    if match:
                        found["url"] = match.group(1)
                        ready.set()
                ready.set()

            threading.Thread(target=pump, name="deska-service-log", daemon=True).start()
            ready.wait(timeout=STARTUP_TIMEOUT_SECONDS)
            if "url" not in found:
                tail = "\n".join(self._tail) or "（沒有任何輸出）"
                self.stop()
                raise ServiceError(f"Agent 服務沒有啟動成功。最後的輸出：\n{tail}")
            self.url = found["url"]
            self.generation += 1

    @staticmethod
    def _describe_failure(server: str, message: str) -> str:
        """服務回報某個 MCP 伺服器連不上。wiki 是內附的知識庫服務，其餘是使用者加入的外部工具。"""
        if server == "wiki":
            return f"知識庫服務（{server}）連線失敗：{message}"
        title = next((tool.title for tool in exttools.load() if tool.id == server), server)
        return f"外部工具「{title}」連不上，這次啟動沒有掛上它。到設定頁的「外部工具」按測試連線看原因。（{message}）"

    def stop(self) -> None:
        with self._lock:
            process, self._process, self.url = self._process, None, None
            if process is None or process.poll() is not None:
                return
            process.terminate()
            try:
                process.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=STOP_TIMEOUT_SECONDS)
