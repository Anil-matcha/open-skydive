"""Display enumeration and cursor position via Win32 (ctypes).

Coordinates are physical virtual-screen pixels with the origin at the primary
display's top-left, Y growing down. Secondary monitors to the left or above can
therefore have negative origins, matching Mapping's assumptions and mss's
capture rectangles.
"""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

from .._win32 import ensure_dpi_aware
from ..types import DisplayGeometry

MONITORINFOF_PRIMARY = 1

user32 = ctypes.WinDLL("user32", use_last_error=True)


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HMONITOR,
    wintypes.HDC,
    ctypes.POINTER(wintypes.RECT),
    wintypes.LPARAM,
)


user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), _MONITORENUMPROC, wintypes.LPARAM]
user32.EnumDisplayMonitors.restype = wintypes.BOOL


def _display_number(device: str, fallback: int) -> int:
    """'\\\\.\\DISPLAY2' -> 2 (stable per monitor), else the enumeration index."""
    match = re.search(r"(\d+)$", device or "")
    return int(match.group(1)) if match else fallback


def list_displays() -> list[DisplayGeometry]:
    ensure_dpi_aware()
    found: list[DisplayGeometry] = []

    def collect(hmonitor, _hdc, _rect, _lparam):
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if not user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            return True
        rect = info.rcMonitor
        found.append(
            DisplayGeometry(
                display_id=_display_number(info.szDevice, len(found) + 1),
                x=float(rect.left),
                y=float(rect.top),
                width_pt=float(rect.right - rect.left),
                height_pt=float(rect.bottom - rect.top),
                scale=1.0,
                is_main=bool(info.dwFlags & MONITORINFOF_PRIMARY),
            )
        )
        return True

    # Keep a reference to the callback for the duration of the call.
    callback = _MONITORENUMPROC(collect)
    if not user32.EnumDisplayMonitors(None, None, callback, 0):
        raise OSError(ctypes.get_last_error(), "EnumDisplayMonitors failed")
    found.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return found


def cursor_position() -> tuple[float, float]:
    ensure_dpi_aware()
    point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise OSError(ctypes.get_last_error(), "GetCursorPos failed")
    return float(point.x), float(point.y)


# --------------------------------------------------------- following a window
# With more than one monitor, the display picked at start-up is often not where
# the task happens: an app opened by voice appears on its own monitor. The
# follower answers "which display should the next frame come from?".

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long

Rect = tuple[int, int, int, int]


def _rect(hwnd) -> Rect | None:
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def _cloaked(hwnd) -> bool:
    try:
        value = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
        return bool(value.value)
    except (AttributeError, OSError):
        return False


def _app_window(hwnd) -> bool:
    return bool(
        user32.IsWindowVisible(hwnd)
        and not user32.IsIconic(hwnd)
        and user32.GetWindowTextLengthW(hwnd) > 0
        and not user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW
        and not _cloaked(hwnd)
    )


def app_windows() -> list[tuple[int, Rect]]:
    """Visible, titled, non-minimized app windows with their rectangles, topmost first."""
    ensure_dpi_aware()
    found: list[tuple[int, Rect]] = []

    def collect(hwnd, _lparam):
        if _app_window(hwnd):
            rect = _rect(hwnd)
            if rect:
                found.append((int(hwnd), rect))
        return True

    callback = _WNDENUMPROC(collect)
    user32.EnumWindows(callback, 0)
    return found


def foreground_window() -> tuple[int, Rect] | None:
    """The active window and its rectangle, or None (none, or this process's console)."""
    ensure_dpi_aware()
    hwnd = user32.GetForegroundWindow()
    if not hwnd or hwnd == ctypes.windll.kernel32.GetConsoleWindow():
        return None
    rect = _rect(hwnd)
    return (int(hwnd), rect) if rect else None


def display_of(rect: Rect, displays: list[DisplayGeometry]) -> DisplayGeometry | None:
    """The display holding the centre of `rect`."""
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    for d in displays:
        if d.x <= cx < d.x + d.width_pt and d.y <= cy < d.y + d.height_pt:
            return d
    return None


class WindowFollower:
    """Picks the display to capture on a multi-monitor desktop.

    A window that appeared since `mark()` (the app the current task just opened)
    wins, even if the user clicks back into another window on another monitor.
    Otherwise the active window's display. With one display, or when neither is
    known, the current display stays."""

    def __init__(self, windows=app_windows, foreground=foreground_window, displays=list_displays):
        self._windows = windows
        self._foreground = foreground
        self._displays = displays
        self._baseline: set[int] | None = None

    def mark(self) -> None:
        """Call when a task starts: windows open now are not "new"."""
        try:
            self._baseline = {hwnd for hwnd, _ in self._windows()}
        except OSError:
            self._baseline = None

    def pick(self, current: DisplayGeometry) -> DisplayGeometry:
        try:
            displays = self._displays()
            if len(displays) < 2 or current not in displays:
                return current
            rect = None
            if self._baseline is not None:
                rect = next((r for hwnd, r in self._windows() if hwnd not in self._baseline), None)
            if rect is None:
                active = self._foreground()
                rect = active[1] if active else None
            if rect is None:
                return current
            return display_of(rect, displays) or current
        except OSError:
            return current


FOLLOWER = WindowFollower()
