"""確保同時只有一個 Deska 在執行。之後啟動的行程把要做的事交給已經在跑的那一個，然後結束。

做法：第一個行程鎖住使用者資料夾裡的一個檔案，並在 127.0.0.1 開一個只給本機用的小通訊埠，
把埠號與隨機密碼寫在旁邊。之後啟動的行程拿不到鎖，就讀埠號連過去送一行指令。

一次選多個檔案按右鍵時，Windows 會幾乎同時啟動好幾個行程。拿不到鎖的行程會等第一個行程準備好再送，
所以不會同時跑出好幾個 Deska。
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import threading
import time
from typing import Any, Callable

from . import paths

_CONNECT_TIMEOUT_SECONDS = 1.5
_HANDOFF_WAIT_SECONDS = 20
_RETRY_SECONDS = 0.25
_MAX_MESSAGE_BYTES = 256 * 1024
_lock_handle: Any = None
PING = "ping"  # 只確認對方活著，不做任何事


def _info_file():
    return paths.data_dir() / "instance.json"


def acquire() -> bool:
    """嘗試成為主要的那一個。成功回傳 True（鎖會保持到行程結束）。"""
    global _lock_handle  # noqa: PLW0603 - 鎖要活到行程結束
    handle = open(paths.data_dir() / "instance.lock", "a+b")  # noqa: SIM115
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _lock_handle = handle
    return True


def _send(command: dict) -> bool:
    try:
        info = json.loads(_info_file().read_text(encoding="utf-8"))
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=_CONNECT_TIMEOUT_SECONDS) as connection:
            connection.sendall(json.dumps({"secret": info["secret"], **command}).encode("utf-8") + b"\n")
            return connection.recv(16).startswith(b"ok")
    except (OSError, ValueError, KeyError):
        return False


def running_install_dir(wait_seconds: float = _HANDOFF_WAIT_SECONDS) -> str | None:
    """已經在執行的那一個 Deska 是從哪個資料夾啟動的。等它準備好再回答；等不到回傳 None。

    用途：使用者從另一個資料夾啟動（例如解壓了新版但舊版還在背景執行）時，要讓他知道，
    不能默默把工作交給舊的那一份。"""
    deadline = time.monotonic() + wait_seconds
    while True:
        if _send({"action": PING}):
            try:
                return str(json.loads(_info_file().read_text(encoding="utf-8")).get("installDir") or "") or None
            except (OSError, ValueError, AttributeError):
                return None
        if time.monotonic() >= deadline:
            return None
        time.sleep(_RETRY_SECONDS)


def hand_off(command: dict, wait_seconds: float = _HANDOFF_WAIT_SECONDS) -> bool:
    """把指令交給已在執行的 Deska。它可能還在啟動，所以會重試一段時間。"""
    deadline = time.monotonic() + wait_seconds
    while True:
        if _send(command):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_RETRY_SECONDS)


def listen(on_command: Callable[[dict], None]) -> None:
    """主要的那一個呼叫：開始接收之後啟動的行程送來的指令。"""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    secret = secrets.token_hex(16)
    _info_file().write_text(json.dumps({"port": server.getsockname()[1], "secret": secret, "installDir": str(paths.install_dir())}), encoding="utf-8")

    def serve() -> None:
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            with connection:
                try:
                    connection.settimeout(_CONNECT_TIMEOUT_SECONDS)
                    message = json.loads(connection.makefile("rb").readline(_MAX_MESSAGE_BYTES).decode("utf-8"))
                    if message.pop("secret", None) != secret:
                        continue
                    connection.sendall(b"ok\n")
                    if message.get("action") != PING:
                        on_command(message)
                except (OSError, ValueError):
                    continue

    threading.Thread(target=serve, name="deska-single-instance", daemon=True).start()
