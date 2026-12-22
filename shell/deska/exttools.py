"""外部工具：使用者自己加入的 MCP 伺服器（例如公司的 Jira 查詢）。問答時除了知識庫，模型還可以用它們。

只支援網址型的伺服器。清單存在資料夾的 external-tools.json；標頭（含金鑰）加密後才寫入，也不會交給介面。
各家工具的設定寫法不一樣（外層叫 mcpServers、servers 或 mcp，類型叫 streamableHttp、http 或 remote），
所以提供「貼上設定」：整段貼進來，由這裡認出寫法、轉成 Deska 自己的一種格式。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from . import paths, secretstore

_FILE = "external-tools.json"
_ID_PATTERN = re.compile(r"^[a-z0-9-]{1,24}$")
_RESERVED_IDS = ("wiki",)
_MAX_ID_CHARS = 24
TYPE_HTTP = "http"
TYPE_SSE = "sse"
# 各家設定檔對「網址型」的叫法。
_HTTP_TYPES = ("", "http", "streamablehttp", "streamable-http", "streamable_http", "remote", "url")
_CONTAINER_KEYS = ("mcpServers", "servers", "mcp", "mcp_servers", "context_servers")
_URL_KEYS = ("url", "serverUrl", "httpUrl", "endpoint")
_PLACEHOLDER = re.compile(r"<[^<>]+>|\$\{[^{}]+\}|YOUR_[A-Z_]+|xxx+", re.IGNORECASE)
_AUTH_HEADER = "Authorization"
_BEARER = "Bearer "
PROBE_TIMEOUT_SECONDS = 30
_CREATE_NO_WINDOW = 0x08000000


class ExternalToolError(Exception):
    """訊息已經寫成可以直接給使用者看的文字。"""


@dataclass
class ExternalTool:
    id: str
    title: str
    url: str
    type: str = TYPE_HTTP
    # 連線時帶的標頭，金鑰在這裡（Authorization）。
    headers: dict[str, str] = field(default_factory=dict)
    # 給模型看的一句話：這個工具用來查什麼。選填。
    purpose: str = ""
    enabled: bool = True

    def public(self) -> dict[str, Any]:
        """給介面用：不含標頭的值，只說有沒有金鑰、另外帶了哪些標頭。"""
        return {"id": self.id, "title": self.title, "url": self.url, "type": self.type, "purpose": self.purpose, "enabled": self.enabled,
                "tokenSet": bool(self.headers.get(_AUTH_HEADER)),
                "otherHeaders": sorted(name for name in self.headers if name != _AUTH_HEADER)}

    def for_agent(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "url": self.url, "type": self.type, "headers": self.headers, "purpose": self.purpose}


# ---- 儲存 ----

def load() -> list[ExternalTool]:
    try:
        raw = json.loads((paths.data_dir() / _FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    tools: list[ExternalTool] = []
    for item in raw.get("tools", []) if isinstance(raw, dict) else []:
        if not isinstance(item, dict) or not _ID_PATTERN.match(str(item.get("id", ""))):
            continue
        try:
            headers = json.loads(secretstore.unprotect(str(item.get("headers_protected", ""))) or "{}")
        except ValueError:
            headers = {}
        tools.append(ExternalTool(
            id=item["id"], title=str(item.get("title") or item["id"]), url=str(item.get("url", "")),
            type=TYPE_SSE if item.get("type") == TYPE_SSE else TYPE_HTTP,
            headers={str(name): str(value) for name, value in headers.items()} if isinstance(headers, dict) else {},
            purpose=str(item.get("purpose", "")), enabled=item.get("enabled") is not False,
        ))
    return tools


def save(tools: list[ExternalTool]) -> None:
    data = {"tools": [{"id": tool.id, "title": tool.title, "url": tool.url, "type": tool.type, "purpose": tool.purpose, "enabled": tool.enabled,
                       "headers_protected": secretstore.protect(json.dumps(tool.headers, ensure_ascii=False)) if tool.headers else ""}
                      for tool in tools]}
    target = paths.data_dir() / _FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)


def env_value(tools: list[ExternalTool]) -> str:
    """交給問答服務的清單（環境變數 DESKA_EXTERNAL_TOOLS）：只有開著的。含金鑰，所以只放在子行程的環境裡。"""
    return json.dumps([tool.for_agent() for tool in tools if tool.enabled], ensure_ascii=False)


# ---- 整理使用者填的值 ----

def make_id(wanted: str, taken: list[str]) -> str:
    """工具名稱會變成「代號__工具」交給模型，所以代號只能是英數字與連字號。名稱是中文時用 tool-1、tool-2。"""
    base = re.sub(r"[^a-z0-9]+", "-", wanted.strip().lower()).strip("-")[:_MAX_ID_CHARS].strip("-")
    if not base or base in _RESERVED_IDS:
        base = "tool"
    candidate, number = (base if base != "tool" else "tool-1"), 1
    while candidate in taken or candidate in _RESERVED_IDS:
        number += 1
        stem = base[:_MAX_ID_CHARS - len(str(number)) - 1].strip("-")
        candidate = f"{stem}-{number}"
    return candidate


def _authorization(token: str) -> str:
    """金鑰欄位只填 Token 時補上 Bearer；已經寫了「Bearer xxx」或「Basic xxx」這種兩段式的照原樣。"""
    token = token.strip()
    if not token:
        return ""
    return token if re.match(r"^[A-Za-z][\w-]*\s+\S", token) else _BEARER + token


def check_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ExternalToolError("網址要以 http:// 或 https:// 開頭")
    return url.strip()


def apply(tools: list[ExternalTool], entry: dict[str, Any]) -> tuple[list[ExternalTool], ExternalTool]:
    """新增或修改一個外部工具，回傳（新的清單, 那一個工具）。entry 沒有 id 就是新增。金鑰留空代表沿用原本的。"""
    current = next((tool for tool in tools if tool.id == entry.get("id")), None) if entry.get("id") else None
    if entry.get("id") and current is None:
        raise ExternalToolError("找不到這個外部工具，可能已經被移除")
    title = str(entry.get("title") or "").strip()
    if not title:
        raise ExternalToolError("請填名稱")
    url = check_url(str(entry.get("url") or ""))
    headers = dict(current.headers) if current else {}
    # 貼上設定帶進來的其他標頭（例如 X-API-Key）。只在新增時收。
    if current is None and isinstance(entry.get("headers"), dict):
        headers.update({str(name): str(value) for name, value in entry["headers"].items() if str(value).strip()})
    token = str(entry.get("token") or "")
    if entry.get("clearToken") is True:
        headers.pop(_AUTH_HEADER, None)
    elif token.strip():
        if _PLACEHOLDER.fullmatch(token.strip()):
            raise ExternalToolError("金鑰還是範例裡的佔位文字，請換成你自己的 Token")
        headers[_AUTH_HEADER] = _authorization(token)
    tool = ExternalTool(
        id=current.id if current else make_id(str(entry.get("suggestedId") or title), [item.id for item in tools]),
        title=title, url=url, type=TYPE_SSE if entry.get("type") == TYPE_SSE else TYPE_HTTP, headers=headers,
        purpose=str(entry.get("purpose") or "").strip(), enabled=current.enabled if current else True,
    )
    return ([tool if item.id == tool.id else item for item in tools] if current else [*tools, tool]), tool


# ---- 貼上設定 ----

def _servers_in(data: Any) -> dict[str, Any]:
    """從一段設定裡找出「名稱 → 伺服器設定」。認得外層的幾種叫法，也認得只貼了裡面那一層的。"""
    if not isinstance(data, dict):
        return {}
    for key in _CONTAINER_KEYS:
        if isinstance(data.get(key), dict):
            return data[key]
    if any(key in data for key in (*_URL_KEYS, "command")):
        return {"": data}     # 只貼了一個伺服器的內容，沒有名稱
    return {name: value for name, value in data.items() if isinstance(value, dict) and any(key in value for key in (*_URL_KEYS, "command"))}


def _load_json(text: str) -> Any:
    text = text.strip()
    # 從文件複製時常常只選到中間一段：`"jira": { … }`，補上外面的大括號再試。結尾多一個逗號也算。
    for candidate in (text, "{" + text.rstrip(",") + "}"):
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    raise ExternalToolError("看不懂這段設定。請貼上完整的 JSON（從第一個 { 到最後一個 }）")


def parse_pasted(text: str) -> list[dict[str, Any]]:
    """把貼上的設定轉成可以帶進表格的草稿（還沒儲存）。每個草稿：suggestedId、title、url、type、token、headers、notes。"""
    if not text.strip():
        raise ExternalToolError("請先貼上設定")
    servers = _servers_in(_load_json(text))
    if not servers:
        raise ExternalToolError("這段設定裡找不到 MCP 伺服器。要有 url 欄位，外層通常叫 mcpServers 或 servers")
    drafts: list[dict[str, Any]] = []
    skipped: list[str] = []
    for name, server in servers.items():
        if not isinstance(server, dict):
            continue
        url = next((str(server[key]) for key in _URL_KEYS if isinstance(server.get(key), str) and server[key].strip()), "")
        if not url:
            if "command" in server:
                skipped.append(name or "（沒有名稱）")
            continue
        kind = str(server.get("type") or server.get("transport") or "").strip().lower()
        notes: list[str] = []
        if kind not in _HTTP_TYPES and kind != TYPE_SSE:
            notes.append(f"類型寫的是「{server.get('type')}」，Deska 不認得，先當成一般的網址型")
        raw_headers = server.get("headers") if isinstance(server.get("headers"), dict) else {}
        headers = {str(key): str(value) for key, value in raw_headers.items()}
        auth_name = next((key for key in headers if key.lower() == _AUTH_HEADER.lower()), None)
        token = headers.pop(auth_name) if auth_name else ""
        if token and _PLACEHOLDER.search(token):
            token = ""
            notes.append("金鑰還是範例裡的佔位文字，請填上你自己的 Token")
        for key in [key for key, value in headers.items() if _PLACEHOLDER.search(value)]:
            headers.pop(key)
            notes.append(f"標頭 {key} 的值還是佔位文字，已略過")
        if server.get("enabled") is False or server.get("disabled") is True:
            notes.append("原本的設定是停用的；加入 Deska 後會是開著的")
        drafts.append({"suggestedId": name, "title": name or urlsplit(url).netloc, "url": url,
                       "type": TYPE_SSE if kind == TYPE_SSE else TYPE_HTTP,
                       "token": token[len(_BEARER):] if token.startswith(_BEARER) else token, "headers": headers, "notes": notes})
    if not drafts:
        if skipped:
            raise ExternalToolError(f"這段設定裡的伺服器（{'、'.join(skipped)}）是要在電腦上執行程式的那一種，Deska 目前只支援網址型的")
        raise ExternalToolError("這段設定裡找不到有網址的 MCP 伺服器")
    if skipped:
        drafts[0]["notes"].append(f"另外有 {len(skipped)} 個伺服器（{'、'.join(skipped)}）是要在電腦上執行程式的那一種，Deska 目前不支援，已略過")
    return drafts


# ---- 測試連線 ----

def _friendly(message: str) -> str:
    """把連線程式的錯誤訊息換成看得懂的說法，原文附在後面方便回報。"""
    text = message.lower()
    hints = (
        (("http 401", "http 403", "unauthorized", "forbidden"), "伺服器拒絕了這把金鑰。請確認 Token 有沒有貼完整、有沒有過期"),
        (("http 404",), "網址不對：伺服器上沒有這個位置。請確認網址有沒有少了最後一段（常見的是 /mcp）"),
        (("enotfound", "eai_again"), "找不到這台主機。請確認網址有沒有打錯，以及這台電腦連不連得到公司內部網路"),
        (("econnrefused",), "主機有回應，但這個連接埠沒有在服務。請確認網址與連接埠"),
        (("self-signed", "self signed", "unable_to_verify", "unable to verify", "cert_", "certificate"), "這個網站的憑證這台電腦不信任（公司內部網站常見）。請 IT 確認這台電腦有安裝公司的根憑證"),
        (("沒有回應", "timeout", "etimedout"), "伺服器一直沒有回應。請確認網址，或稍後再試"),
        (("http 5",), "伺服器自己出錯了。請稍後再試，或請維護這個服務的人看一下"),
    )
    for marks, hint in hints:
        if any(mark in text for mark in marks):
            return f"{hint}。（{message}）"
    return f"連不上：{message}"


def probe(tool: ExternalTool) -> dict[str, Any]:
    """實際連一次，列出這個伺服器提供的工具。用的是問答服務同一個連線程式，這裡連得上，實際使用時就連得上。"""
    node = paths.node_exe()
    script = paths.agent_dir() / "tools" / "mcpprobe.ts"
    if not node or not script.exists():
        return {"ok": False, "message": "找不到用來測試連線的程式（Node.js 或 Agent 服務不完整）", "tools": []}
    request = json.dumps({"url": tool.url, "type": tool.type, "headers": tool.headers})
    try:
        done = subprocess.run(  # noqa: S603 - 執行的是內附的 node 與固定的腳本
            [node, *paths.node_flags(), str(script)], input=request, cwd=str(paths.agent_dir()), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=PROBE_TIMEOUT_SECONDS,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": _friendly("等太久沒有回應"), "tools": []}
    except OSError as err:
        return {"ok": False, "message": f"測試連線的程式跑不起來：{err}", "tools": []}
    line = next((item for item in reversed(done.stdout.splitlines()) if item.strip().startswith("{")), "")
    try:
        result = json.loads(line)
    except ValueError:
        return {"ok": False, "message": f"測試連線的程式沒有回報結果：{(done.stderr or done.stdout).strip()[-400:]}", "tools": []}
    if not result.get("ok"):
        return {"ok": False, "message": _friendly(str(result.get("message") or "")), "tools": []}
    tools = [{"name": str(item.get("name", "")), "description": str(item.get("description", ""))} for item in result.get("tools", [])]
    if not tools:
        return {"ok": False, "message": "連上了，但這個伺服器沒有提供任何工具", "tools": []}
    return {"ok": True, "message": f"連線成功，提供 {len(tools)} 個工具", "tools": tools}
