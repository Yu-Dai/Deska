"""確保同時只有一個 Deska 在執行。第二次啟動時，把要做的事交給已經在跑的那一個。

做法：第一個行程在 127.0.0.1 開一個只給本機用的小通訊埠，把埠號與隨機密碼寫在使用者資料夾。
之後啟動的行程讀到這個檔案就連過去送一行指令然後結束。
"""
from __future__ import annotations

import json
import secrets
import socket
import threading
from typing import Callable

from . import paths

_CONNECT_TIMEOUT_SECONDS = 1.5
_MAX_MESSAGE_BYTES = 64 * 1024


def _lock_file():
    return paths.data_dir() / "instance.json"


def send_to_running(command: dict) -> bool:
    """把指令交給已在執行的 Deska。沒有在執行（或連不上）回傳 False。"""
    try:
        info = json.loads(_lock_file().read_text(encoding="utf-8"))
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=_CONNECT_TIMEOUT_SECONDS) as connection:
            connection.sendall(json.dumps({"secret": info["secret"], **command}).encode("utf-8") + b"\n")
            return connection.recv(16).startswith(b"ok")
    except (OSError, ValueError, KeyError):
        return False


def listen(on_command: Callable[[dict], None]) -> None:
    """成為主要的那一個：開始接收之後啟動的行程送來的指令。"""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    secret = secrets.token_hex(16)
    _lock_file().write_text(json.dumps({"port": server.getsockname()[1], "secret": secret}), encoding="utf-8")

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
                    on_command(message)
                except (OSError, ValueError):
                    continue

    threading.Thread(target=serve, name="deska-single-instance", daemon=True).start()
