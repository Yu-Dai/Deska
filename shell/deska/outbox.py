"""把高頻的畫面更新和「讀取模型輸出」分開。

推送到視窗是同步的：要等視窗的頁面執行完才會回來。模型輸出很快時，一秒會有幾十到上百段；
如果讀取輸出的那條執行緒每一段都等畫面，畫面只要慢一點，整段對話就被拖慢。
這裡改成只把更新放進佇列就回來，由另一條執行緒送出；來不及送的會合併，所以畫面再慢也只是畫面慢，不會拖慢工作。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

log = logging.getLogger("deska.outbox")

BATCH_PAUSE_SECONDS = 0.05
SLOW_SEND_SECONDS = 0.5
MERGED_EVENT_TYPES = ("text.delta", "reasoning.delta")

Send = Callable[[str, str, Any], None]


def _merge_key(event: str, payload: Any) -> tuple | None:
    """相鄰、同一段對話、同一種文字輸出的更新可以接成一筆。回傳 None 表示不能合併。"""
    if event != "session-event" or not isinstance(payload, dict):
        return None
    inner = payload.get("event")
    if not isinstance(inner, dict) or inner.get("type") not in MERGED_EVENT_TYPES or not isinstance(inner.get("text"), str):
        return None
    rest = tuple(sorted((key, repr(value)) for key, value in inner.items() if key != "text"))
    return payload.get("sessionId"), rest


def compact(items: list[tuple[str, str, Any, str]]) -> list[tuple[str, str, Any]]:
    """整理一批待送的更新：帶 replace 的只留最新一筆，相鄰的文字輸出接成一筆。順序不變。"""
    latest = {(window, event, replace): index for index, (window, event, _, replace) in enumerate(items) if replace}
    out: list[tuple[str, str, Any]] = []
    last_key: tuple | None = None
    for index, (window, event, payload, replace) in enumerate(items):
        if replace and latest[(window, event, replace)] != index:
            continue
        key = _merge_key(event, payload)
        key = (window, *key) if key is not None else None
        if key is not None and key == last_key:
            previous = out[-1][2]
            merged = {**previous["event"], "text": previous["event"]["text"] + payload["event"]["text"]}
            out[-1] = (window, event, {**previous, "event": merged})
        else:
            out.append((window, event, payload))
        last_key = key
    return out


class Outbox:
    def __init__(self, send: Send) -> None:
        self._send = send
        self._items: list[tuple[str, str, Any, str]] = []
        self._wake = threading.Condition()
        self._busy = False
        self._stopped = False
        threading.Thread(target=self._run, name="deska-outbox", daemon=True).start()

    def post(self, window: str, event: str, payload: Any, replace: str = "") -> None:
        """排進佇列就回來。replace 有值時，佇列裡同一個視窗、同一種事件、同一個 replace 的舊更新會被這一筆取代。"""
        with self._wake:
            self._items.append((window, event, payload, replace))
            self._wake.notify_all()

    def flush(self, timeout: float = 5.0) -> bool:
        """等到目前排著的都送完。"""
        deadline = time.time() + timeout
        with self._wake:
            while self._items or self._busy:
                left = deadline - time.time()
                if left <= 0:
                    return False
                self._wake.wait(left)
        return True

    def stop(self) -> None:
        with self._wake:
            self._stopped = True
            self._wake.notify_all()

    def _run(self) -> None:
        while True:
            with self._wake:
                while not self._items and not self._stopped:
                    self._wake.wait()
                if self._stopped:
                    return
            # 稍等一下再取：讓緊接著來的幾段一起送，視窗少被叫起來幾次。
            time.sleep(BATCH_PAUSE_SECONDS)
            with self._wake:
                batch, self._items = self._items, []
                self._busy = True
            started = time.time()
            for window, event, payload in compact(batch):
                try:
                    self._send(window, event, payload)
                except Exception:  # noqa: BLE001 - 一筆更新失敗不能讓後面的都送不出去
                    log.exception("送出畫面更新失敗：%s %s", window, event)
            took = time.time() - started
            if took >= SLOW_SEND_SECONDS:
                log.warning("畫面更新變慢：這一批 %d 筆花了 %.1f 秒", len(batch), took)
            with self._wake:
                self._busy = False
                self._wake.notify_all()
