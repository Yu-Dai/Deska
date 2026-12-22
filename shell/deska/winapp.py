"""Windows 上的實際介面：pywebview 視窗、系統匣圖示、全域熱鍵。

這個檔案是唯一直接使用 pywebview 與 pystray 的地方。行為邏輯在 shellcore.py。
"""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
from typing import Any

import webview

from . import appicon, paths
from .bridge import Api
from .hotkey import HotkeyListener
from .notes.bridge import NotesApi
from .notes.core import WINDOW_ALERT, WINDOW_NOTEBOOK, WINDOW_STICKY, WINDOWS as NOTE_WINDOWS
from .shellcore import WINDOW_ADD, WINDOW_CHAT, WINDOW_INPUT, WINDOW_ORB, WINDOW_SETTINGS, WINDOW_TOUR, WINDOW_VIEWER, ShellCore

log = logging.getLogger("deska")

# 高度上限要和 ui/input.html 的 WINDOW_MAX_PX 一致：頁面保證內容不超過這個高度（範圍清單太長時自己捲動）。
INPUT_WIDTH, INPUT_MIN_HEIGHT, INPUT_MAX_HEIGHT = 720, 110, 520
TRAY_REFRESH_SECONDS = 30
ORB_SIZE = 96
STICKY_WIDTH, STICKY_HEIGHT = 360, 320
STICKY_MIN_WIDTH, STICKY_MIN_HEIGHT = 280, 200
STICKY_MAX_WIDTH, STICKY_MAX_HEIGHT = 1200, 1200
ALERT_WIDTH, ALERT_HEIGHT = 380, 300
NOTE_MARGIN = 24
SCREEN_MARGIN = 16
INPUT_BOTTOM_GAP = 40
FALLBACK_TASKBAR_HEIGHT = 48
# 透明的浮動視窗一開始放在螢幕外：pywebview 為了讓透明效果生效，會在頁面開始載入時把視窗顯示出來，
# 不管我們有沒有要求隱藏。放在螢幕外就不會閃一下；真正要顯示時再移到正確的位置。
OFFSCREEN = -32000
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_NOACTIVATE = 0x08000000
_SW_SHOWNOACTIVATE = 4


def _primary_scale() -> float:
    """主螢幕的顯示縮放比例（100% 是 1.0，150% 是 1.5）。"""
    try:
        import ctypes

        return max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96)
    except Exception:  # noqa: BLE001 - 舊版 Windows 沒有這個函式
        return 1.0


def _work_area() -> tuple[int, int, int, int]:
    """主螢幕扣掉工作列後的可用範圍（x, y, 寬, 高），單位是 pywebview 使用的邏輯像素。

    直接問 Windows 主螢幕的工作區，不用 pywebview 的螢幕清單：那份清單的第一個不一定是主螢幕，
    而且在有顯示縮放或多螢幕時，算出來的右下角會落在螢幕外。"""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            spi_getworkarea = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(spi_getworkarea, 0, ctypes.byref(rect), 0):
                scale = _primary_scale()
                return (int(rect.left / scale), int(rect.top / scale),
                        int((rect.right - rect.left) / scale), int((rect.bottom - rect.top) / scale))
        except Exception:  # noqa: BLE001 - 失敗時退回 pywebview 的資訊
            log.warning("無法取得主螢幕的工作區", exc_info=True)
    screen = webview.screens[0]
    return screen.x, screen.y, screen.width, screen.height - FALLBACK_TASKBAR_HEIGHT


def _on_any_screen(x: int, y: int, size: int) -> bool:
    """這個位置是不是還在某個螢幕上。螢幕配置變了（例如拔掉外接螢幕）時，記住的位置可能已經看不到。"""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        scale = _primary_scale()
        center = wintypes.POINT(int((x + size / 2) * scale), int((y + size / 2) * scale))
        monitor_defaulttonull = 0
        return bool(ctypes.windll.user32.MonitorFromPoint(center, monitor_defaulttonull))
    except Exception:  # noqa: BLE001
        return True


app_icon = appicon.app_icon


def _show_without_focus(window: Any) -> bool:
    """顯示視窗但不把鍵盤焦點搶過來。pywebview 的 show() 一定會啟用視窗，使用者正在別處打字時會被打斷。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.ShowWindow(int(window.native.Handle.ToInt64()), _SW_SHOWNOACTIVATE)) or True
    except Exception:  # noqa: BLE001 - 失敗時退回一般的顯示方式
        log.warning("無法以不搶焦點的方式顯示視窗", exc_info=True)
        return False


def _restore_transparency(window: Any) -> None:
    """透明視窗調整大小之後，背景會變成不透明。把透明的設定重新套用一次，並要求整個視窗重畫。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        from System import Action  # pythonnet，pywebview 在 Windows 上本來就會載入
        from System.Drawing import Color

        form = window.native

        def apply() -> None:
            # pywebview 的透明作法：表單用一個特定的顏色當「透明色」，裡面的瀏覽器元件背景設成透明。兩個都重設。
            key = form.TransparencyKey
            form.BackColor = key
            form.TransparencyKey = key
            browser = getattr(getattr(form, "browser", None), "webview", None) or getattr(getattr(form, "browser", None), "web_view", None)
            if browser is not None:
                browser.DefaultBackgroundColor = Color.Transparent
            rdw_invalidate, rdw_erase, rdw_allchildren, rdw_frame = 0x0001, 0x0004, 0x0080, 0x0400
            ctypes.windll.user32.RedrawWindow(int(form.Handle.ToInt64()), None, None, rdw_invalidate | rdw_erase | rdw_allchildren | rdw_frame)

        form.Invoke(Action(apply))
    except Exception:  # noqa: BLE001 - 這只影響外觀，失敗時記下來就好
        log.warning("無法重新套用輸入框的透明背景", exc_info=True)


def _hide_from_taskbar(window: Any, no_activate: bool = False) -> None:
    """浮動小視窗不該在工作列出現按鈕。pywebview 沒有這個選項，所以兩種做法都做：
    先請 WinForms 把視窗的 ShowInTaskbar 關掉（正規做法），再把視窗樣式改成工具視窗（Alt+Tab 也不會出現）。"""
    if sys.platform != "win32":
        return
    try:
        from System import Action  # pythonnet，pywebview 在 Windows 上本來就會載入

        form = window.native

        def apply() -> None:
            form.ShowInTaskbar = False
            # 改這個屬性會讓 Windows 重新建立視窗，有時會順便把它顯示出來，所以再收起來一次。
            form.Hide()

        form.Invoke(Action(apply))
    except Exception:  # noqa: BLE001 - 失敗時還有下面的做法
        log.warning("無法關閉 ShowInTaskbar", exc_info=True)
    try:
        import ctypes

        handle = int(window.native.Handle.ToInt64())
        user32 = ctypes.windll.user32
        get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        style = get_style(handle, _GWL_EXSTYLE)
        # 上面改 ShowInTaskbar 會讓 Windows 重新建立視窗，pywebview 原本設好的「點了也不取得焦點」會消失，這裡補回去。
        extra = _WS_EX_TOOLWINDOW | (_WS_EX_NOACTIVATE if no_activate else 0)
        set_style(handle, _GWL_EXSTYLE, (style | extra) & ~_WS_EX_APPWINDOW)
    except Exception:  # noqa: BLE001 - 失敗只是多一個工作列按鈕，不影響功能
        log.warning("無法把浮動視窗從工作列隱藏", exc_info=True)


class WinUi:
    """shellcore.Ui 的實作。"""

    def __init__(self) -> None:
        self.core: ShellCore | None = None
        self._windows: dict[str, Any] = {}
        self._visible: dict[str, bool] = {}
        self._positions: dict[str, tuple[int, int]] = {}
        self._loaded: dict[str, threading.Event] = {}
        self._input_height = INPUT_MIN_HEIGHT
        self._hotkey = HotkeyListener(self._on_hotkey)
        self._note_hotkey = HotkeyListener(self._on_note_hotkey)
        # 筆記的頁面還沒載入完就送來的事件先記著，載入完再送（例如一啟動就要求整理）。
        self._pending: dict[str, list[tuple[str, Any]]] = {name: [] for name in NOTE_WINDOWS}
        self._tray: Any = None
        self._quitting = False

    # ---- 建立 ----

    def create_windows(self, api: Api, notes_api: NotesApi) -> None:
        ui = paths.ui_dir()
        x, y, width, height = _work_area()
        right = x + width - SCREEN_MARGIN
        bottom = y + height - SCREEN_MARGIN

        def make(name: str, page: str, **options: Any) -> None:
            window = webview.create_window(f"Deska {name}", str(ui / page), js_api=api, hidden=True, **options)
            self._windows[name] = window
            self._loaded[name] = threading.Event()
            window.events.loaded += lambda: self._on_loaded(name)
            # 關閉按鈕只是把視窗收起來；真正結束要從系統匣選「結束 Deska」。
            window.events.closing += lambda: self._on_closing(name)

        default_orb = (right - ORB_SIZE, bottom - ORB_SIZE)
        saved = self.core.settings.window if self.core is not None else None
        if saved is not None and saved.orb_x is not None and saved.orb_y is not None and _on_any_screen(saved.orb_x, saved.orb_y, ORB_SIZE):
            self._positions[WINDOW_ORB] = (saved.orb_x, saved.orb_y)
        else:
            self._positions[WINDOW_ORB] = default_orb
        make(WINDOW_INPUT, "input.html", width=INPUT_WIDTH, height=INPUT_MIN_HEIGHT, x=OFFSCREEN, y=OFFSCREEN,
             frameless=True, on_top=True, transparent=True, resizable=False, shadow=False, easy_drag=False)
        make(WINDOW_ORB, "orb.html", width=ORB_SIZE, height=ORB_SIZE, x=OFFSCREEN, y=OFFSCREEN,
             frameless=True, on_top=True, transparent=True, resizable=False, shadow=False, easy_drag=False, focus=False)
        make(WINDOW_CHAT, "chat.html", width=560, height=min(820, height - 2 * SCREEN_MARGIN), x=right - 560,
             y=y + SCREEN_MARGIN, min_size=(400, 480), text_select=True)
        make(WINDOW_SETTINGS, "settings.html", width=920, height=min(760, height - 2 * SCREEN_MARGIN), min_size=(560, 480), text_select=True)
        make(WINDOW_TOUR, "tour.html", width=760, height=min(700, height - 2 * SCREEN_MARGIN), min_size=(600, 520), text_select=True)
        make(WINDOW_ADD, "addkb.html", width=680, height=min(780, height - 2 * SCREEN_MARGIN), min_size=(520, 480), text_select=True)
        make(WINDOW_VIEWER, "viewer.html", width=min(1200, width - 2 * SCREEN_MARGIN), height=min(860, height - 2 * SCREEN_MARGIN), min_size=(480, 360), text_select=True)

        def make_note(name: str, title: str, page: str, **options: Any) -> None:
            # 筆記的頁面用 file:// 網址載入。只給檔案路徑的話 pywebview 會改用它內建的 HTTP 伺服器，
            # 那樣頁面就不能顯示筆記資料夾裡的圖片（瀏覽器不讓 http 頁面讀本機檔案）。
            window = webview.create_window(title, (ui / "notes" / page).as_uri(), js_api=notes_api, hidden=True, **options)
            self._windows[name] = window
            self._loaded[name] = threading.Event()
            window.events.loaded += lambda: self._on_loaded(name)
            window.events.closing += lambda: self._on_closing(name)

        notes = self.core.settings.notes if self.core is not None else None
        sticky_width = min(max((notes.sticky_width if notes else None) or STICKY_WIDTH, STICKY_MIN_WIDTH), STICKY_MAX_WIDTH)
        sticky_height = min(max((notes.sticky_height if notes else None) or STICKY_HEIGHT, STICKY_MIN_HEIGHT), STICKY_MAX_HEIGHT)
        sticky_x, sticky_y = x + width - sticky_width - NOTE_MARGIN, y + height - sticky_height - NOTE_MARGIN
        if notes is not None and notes.sticky_x is not None and notes.sticky_y is not None:
            # 用視窗中心判斷還在不在螢幕上。
            side = min(sticky_width, sticky_height)
            if _on_any_screen(notes.sticky_x + (sticky_width - side) // 2, notes.sticky_y + (sticky_height - side) // 2, side):
                sticky_x, sticky_y = notes.sticky_x, notes.sticky_y
        make_note(WINDOW_STICKY, "Deska 隨手記", "sticky.html", width=sticky_width, height=sticky_height, x=sticky_x, y=sticky_y,
                  min_size=(STICKY_MIN_WIDTH, STICKY_MIN_HEIGHT), frameless=True, on_top=True, easy_drag=False, text_select=True)
        make_note(WINDOW_NOTEBOOK, "Deska 筆記本", "notebook.html", width=min(1120, width - 2 * NOTE_MARGIN),
                  height=min(760, height - 2 * NOTE_MARGIN), min_size=(760, 480), text_select=True)
        # 提醒視窗：固定出現在主螢幕右下角，蓋在其他視窗上面。
        make_note(WINDOW_ALERT, "Deska 提醒", "alert.html", width=ALERT_WIDTH, height=ALERT_HEIGHT,
                  x=x + width - ALERT_WIDTH - NOTE_MARGIN, y=y + height - ALERT_HEIGHT - NOTE_MARGIN,
                  frameless=True, on_top=True, easy_drag=False, resizable=False)

    def _on_loaded(self, name: str) -> None:
        self._loaded[name].set()
        for event, payload in self._pending.pop(name, []):
            self.emit(name, event, payload)
        # pywebview 會在透明視窗的頁面開始載入時把它顯示出來。不是我們要它顯示的就收回去。
        if not self._visible.get(name):
            try:
                self._windows[name].hide()
            except Exception:  # noqa: BLE001 - 視窗正在關閉時會失敗，可以忽略
                pass

    def _on_closing(self, name: str) -> bool:
        if self._quitting:
            return True
        # 經過 core，讓它知道聊天面板關了（呼吸圖示與未讀要跟著更新）。
        if self.core is not None:
            self.core.hide_window(name)
        else:
            self.hide(name)
        return False

    def after_start(self) -> None:
        """GUI 迴圈開始後執行（在背景執行緒）。"""
        _hide_from_taskbar(self._windows[WINDOW_INPUT])
        _hide_from_taskbar(self._windows[WINDOW_ORB], no_activate=True)
        _hide_from_taskbar(self._windows[WINDOW_STICKY])
        _hide_from_taskbar(self._windows[WINDOW_ALERT])
        self._start_tray()
        assert self.core is not None
        self.core.start()

    # ---- shellcore.Ui ----

    def show(self, name: str, focus: bool = True) -> None:
        window = self._windows.get(name)
        if window is None:
            return
        if not focus and name != WINDOW_ORB:
            # 程式自己跳出來的視窗：顯示但不搶鍵盤焦點。已經開著就不動它。
            if not self._visible.get(name):
                self._visible[name] = True
                if not _show_without_focus(window):
                    window.show()
            return
        if name == WINDOW_ORB:
            # 呼吸圖示常駐在角落，狀態一有變化就會被要求「顯示」。已經在畫面上就什麼都不做；
            # 第一次出現時也不取得焦點。否則使用者正在別的視窗打字時，焦點會被搶走。
            if self._visible.get(name):
                return
            window.move(*self._positions[name])
            self._visible[name] = True
            if not _show_without_focus(window):
                window.show()
            return
        if name == WINDOW_INPUT:
            self._place_input()
        self._visible[name] = True
        window.show()
        if name == WINDOW_NOTEBOOK:
            try:
                window.restore()  # 被縮到工作列時要還原才看得到
            except Exception:  # noqa: BLE001 - 不是每個版本都支援，失敗就維持原狀
                pass

    def hide(self, name: str) -> None:
        window = self._windows.get(name)
        if window is not None:
            if name == WINDOW_INPUT:
                self._remember_input()
            if name == WINDOW_STICKY:
                self._remember_sticky()
            self._visible[name] = False
            window.hide()

    def is_visible(self, name: str) -> bool:
        return bool(self._visible.get(name))

    def emit(self, name: str, event: str, payload: Any) -> None:
        window = self._windows.get(name)
        if window is None:
            return
        if not self._loaded[name].is_set():
            if name in self._pending:
                self._pending[name].append((event, payload))
            return
        # 筆記的頁面有自己的橋接（ui/notes/bridge.js），接事件的物件名稱不同。
        target = "window.__notes" if name in NOTE_WINDOWS else "window.Deska"
        try:
            window.evaluate_js(f"{target} && {target}.emit({json.dumps(event)}, {json.dumps(payload, ensure_ascii=False)})")
        except Exception:  # noqa: BLE001 - 視窗正在關閉或頁面還沒準備好時會失敗，下一次事件再送
            log.debug("emit 失敗：%s %s", name, event, exc_info=True)

    def set_input_height(self, height: int) -> None:
        # 先記下使用者可能剛拖過的位置，再依新的高度重新擺放，否則會被拉回舊位置。
        self._input_height = max(INPUT_MIN_HEIGHT, min(INPUT_MAX_HEIGHT, height))
        if not self._visible.get(WINDOW_INPUT):
            # 輸入框已經收起來了（送出後頁面清空文字，會再回報一次高度）：只記下高度，下次顯示時再套用。
            # 這時去調整視窗大小會讓它重新出現在畫面上。
            return
        self._remember_input()
        self._place_input()

    def _input_anchor(self) -> tuple[int, int]:
        """輸入框的左邊界與下邊界。使用者拖過就用記住的位置，否則放在主螢幕底部中間。"""
        saved = self.core.settings.window if self.core is not None else None
        if saved is not None and saved.input_x is not None and saved.input_bottom is not None:
            if _on_any_screen(saved.input_x + INPUT_WIDTH // 2 - INPUT_MIN_HEIGHT // 2, saved.input_bottom - INPUT_MIN_HEIGHT, INPUT_MIN_HEIGHT):
                return saved.input_x, saved.input_bottom
        x, y, width, height = _work_area()
        return x + (width - INPUT_WIDTH) // 2, y + height - INPUT_BOTTOM_GAP

    def _place_input(self) -> None:
        """把輸入框放到定位。內容變多時往上長，下邊界不動。"""
        window = self._windows[WINDOW_INPUT]
        left, bottom = self._input_anchor()
        window.resize(INPUT_WIDTH, self._input_height)
        window.move(left, bottom - self._input_height)
        self._input_placed = (left, bottom - self._input_height)
        _restore_transparency(window)

    def _remember_input(self) -> None:
        """收起輸入框之前看它是不是被拖到別的地方了；是的話記下來，下次在同一個位置出現（包含第二個螢幕）。"""
        if not self._visible.get(WINDOW_INPUT) or self.core is None:
            return
        try:
            window = self._windows[WINDOW_INPUT]
            x, y = int(window.x), int(window.y)
        except Exception:  # noqa: BLE001 - 讀不到位置就不記
            return
        placed = getattr(self, "_input_placed", None)
        if placed is not None and (abs(x - placed[0]) > 2 or abs(y - placed[1]) > 2):
            self.core.remember_input_position(x, y + self._input_height)

    def reset_positions(self) -> None:
        x, y, width, height = _work_area()
        self._positions[WINDOW_ORB] = (x + width - SCREEN_MARGIN - ORB_SIZE, y + height - SCREEN_MARGIN - ORB_SIZE)
        if self._visible.get(WINDOW_ORB):
            self._windows[WINDOW_ORB].move(*self._positions[WINDOW_ORB])
        if self._visible.get(WINDOW_INPUT):
            self._place_input()

    def pick_folder(self) -> str | None:
        # 對話框掛在目前看得到的那個視窗底下。
        owner = self._windows[WINDOW_ADD] if self._visible.get(WINDOW_ADD) else self._windows[WINDOW_SETTINGS]
        picked = owner.create_file_dialog(webview.FileDialog.FOLDER)
        return str(picked[0]) if picked else None

    def move_orb(self, dx: int, dy: int) -> tuple[int, int] | None:
        x, y = self._positions[WINDOW_ORB]
        self._positions[WINDOW_ORB] = (x + dx, y + dy)
        if self._visible.get(WINDOW_ORB):
            self._windows[WINDOW_ORB].move(x + dx, y + dy)
        return self._positions[WINDOW_ORB]

    def pick_files(self) -> list[str]:
        picked = self._windows[WINDOW_ADD].create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True)
        return [str(path) for path in picked] if picked else []

    def set_hotkey(self, hotkey: str) -> str | None:
        return self._hotkey.start(hotkey)

    def set_note_hotkey(self, hotkey: str) -> str | None:
        if not hotkey:
            self._note_hotkey.stop()
            return None
        return self._note_hotkey.start(hotkey)

    def resize_sticky(self, width: int, height: int) -> None:
        """隨手記沒有標題列與邊框，大小由頁面右下角的把手拖曳決定。"""
        width = min(max(width, STICKY_MIN_WIDTH), STICKY_MAX_WIDTH)
        height = min(max(height, STICKY_MIN_HEIGHT), STICKY_MAX_HEIGHT)
        self._windows[WINDOW_STICKY].resize(width, height)

    def _remember_sticky(self) -> None:
        """收起隨手記之前記下它的位置與大小，下次在同一個地方出現。"""
        if not self._visible.get(WINDOW_STICKY) or self.core is None:
            return
        try:
            window = self._windows[WINDOW_STICKY]
            self.core.notes.remember_sticky(int(window.x), int(window.y), int(window.width), int(window.height))
        except Exception:  # noqa: BLE001 - 讀不到位置就不記
            log.debug("無法記下隨手記的位置", exc_info=True)

    def set_tray_state(self, running: int, unread: int) -> None:
        if self._tray is None:
            return
        if running > 0:
            self._tray.title = f"Deska：正在處理 {running} 個問題"
        elif unread > 0:
            self._tray.title = f"Deska：有 {unread} 個回覆還沒看"
        else:
            self._tray.title = "Deska"
        self._refresh_tray_menu()

    def _refresh_tray_menu(self) -> None:
        # 選單上的數字（整理進度、待整理的隨手記、今天的提醒）是建立選單時算的，要重建才會更新。
        if self._tray is not None:
            try:
                self._tray.update_menu()
            except Exception:  # noqa: BLE001 - 系統匣還沒準備好或正在結束
                log.debug("無法更新系統匣選單", exc_info=True)

    def _keep_tray_fresh(self) -> None:
        while not self._quitting:
            time.sleep(TRAY_REFRESH_SECONDS)
            self._refresh_tray_menu()

    # ---- 熱鍵與系統匣 ----

    def _on_hotkey(self) -> None:
        if self.core is not None:
            self.core.show_input()

    def _on_note_hotkey(self) -> None:
        if self.core is not None:
            self.core.notes.toggle_sticky()

    def _start_tray(self) -> None:
        import pystray
        from PIL import Image

        core = self.core
        assert core is not None
        labels: dict[str, str] = {}

        def label(key: str, fallback: str) -> Any:
            # pystray 在建立選單時才呼叫；同一次建立只算一次（第一項負責重算）。
            def text(_item: Any) -> str:
                if key == "ask" or not labels:
                    labels.clear()
                    try:
                        labels.update(core.tray_labels())
                    except Exception:  # noqa: BLE001 - 算不出數字就顯示不帶數字的名稱
                        log.debug("無法計算系統匣選單的數字", exc_info=True)
                return labels.get(key, fallback)
            return text

        def heading(text: str) -> Any:
            return pystray.MenuItem(text, None, enabled=False)

        menu = pystray.Menu(
            heading("問"),
            pystray.MenuItem(label("ask", "提問"), lambda: core.show_input(), default=True),
            pystray.MenuItem("開啟對話", lambda: core.open_chat(None)),
            pystray.Menu.SEPARATOR,
            heading("知識庫"),
            pystray.MenuItem("把檔案加入知識庫", lambda: core.open_add([])),
            pystray.MenuItem(label("progress", "整理進度"), lambda: core.open_add([])),
            pystray.MenuItem("管理知識庫", lambda: core.open_settings("kb")),
            pystray.Menu.SEPARATOR,
            heading("筆記"),
            pystray.MenuItem(label("note", "隨手記"), lambda: core.notes.toggle_sticky()),
            pystray.MenuItem(label("notebook", "筆記本"), lambda: core.notes.open_notebook()),
            pystray.MenuItem(label("reminders", "提醒"), lambda: core.notes.open_notebook({"type": "reminders"})),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("設定", lambda: core.open_settings(None)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("結束 Deska", lambda: self.quit()),
        )
        self._tray = pystray.Icon("Deska", Image.open(paths.ui_dir() / "assets" / "logo.png"), "Deska", menu)
        self._tray.run_detached()
        threading.Thread(target=self._keep_tray_fresh, name="deska-tray-refresh", daemon=True).start()

    def quit(self) -> None:
        self._remember_sticky()
        self._quitting = True
        self._hotkey.stop()
        self._note_hotkey.stop()
        if self.core is not None:
            self.core.shutdown()
        if self._tray is not None:
            self._tray.stop()
        for window in list(self._windows.values()):
            try:
                window.destroy()
            except Exception:  # noqa: BLE001 - 視窗可能已經關了
                pass


def run_with_commands(pending: list[dict]) -> None:
    """啟動 Deska。pending 是啟動參數要求的動作；之後再啟動的行程送來的動作也走同一條路。"""
    from . import singleinstance

    # 只有直接點在拖曳區本身才拖曳視窗，點在裡面的輸入框與按鈕照常運作。
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    ui = WinUi()
    core = ShellCore(ui)
    ui.core = core
    ui.create_windows(Api(core), NotesApi(core.notes))

    def handle(command: dict) -> None:
        action = command.get("action")
        if action == "settings":
            core.open_settings(None)
        elif action == "add":
            paths_to_add = command.get("paths")
            core.open_add([str(item) for item in paths_to_add] if isinstance(paths_to_add, list) else [])
        elif action == "ask":
            core.show_input()
        elif action == "note":
            core.notes.show_sticky()
        elif action == "notebook":
            core.notes.open_notebook()

    def after_start() -> None:
        ui.after_start()
        singleinstance.listen(handle)
        for command in pending:
            handle(command)

    try:
        # 頁面用本機檔案載入；private_mode 關閉才能記住主題等偏好。
        webview.start(after_start, private_mode=False, storage_path=str(paths.data_dir() / "webview"), icon=app_icon())
    finally:
        core.shutdown()
