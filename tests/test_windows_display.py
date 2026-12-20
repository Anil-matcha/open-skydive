"""Windows display/capture/doctor selection. Skipped on other platforms."""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_display_number_from_device_name():
    from openskydive.capture.displays_win import _display_number

    assert _display_number(r"\\.\DISPLAY1", 9) == 1
    assert _display_number(r"\\.\DISPLAY12", 9) == 12
    assert _display_number("", 4) == 4


def test_windows_displays_and_cursor_are_physical_pixels():
    from openskydive.capture.displays import list_displays, pick_display

    displays = list_displays()
    assert displays, "expected at least one Windows display"
    assert displays[0].is_main
    assert all(d.width_pt > 0 and d.height_pt > 0 and d.scale == 1.0 for d in displays)
    picked = pick_display(0)
    assert picked in displays


def test_windows_capture_backend_selection():
    from openskydive.capture import backends

    assert isinstance(backends.make_backend("auto"), backends.MSSBackend)
    assert isinstance(backends.make_backend("mss"), backends.MSSBackend)
    with pytest.raises(backends.CaptureError, match="macOS-only"):
        backends.make_backend("sck")


def test_windows_doctor_permission_rows_need_no_macos_fixes():
    from openskydive.cli import _perm_checks_windows

    rows = _perm_checks_windows()
    names = [name for name, _status, _why in rows]
    assert names == ["Screen capture", "Input injection", "Microphone"]
    assert all(status not in {"MISSING", "DENIED"} for _name, status, _why in rows)


def _screens():
    from openskydive.types import DisplayGeometry

    main = DisplayGeometry(1, 0.0, 0.0, 2560.0, 1600.0, 1.0, is_main=True)
    left = DisplayGeometry(2, -2560.0, -641.0, 2560.0, 1440.0, 1.0)
    return main, left


def test_follower_prefers_a_window_the_task_opened():
    from openskydive.capture.displays_win import WindowFollower

    main, left = _screens()
    windows = [(10, (-2000, -500, -1000, 200))]  # the user's browser, on the left monitor
    follower = WindowFollower(
        windows=lambda: windows,
        foreground=lambda: (10, (-2000, -500, -1000, 200)),
        displays=lambda: [main, left],
    )
    follower.mark()
    assert follower.pick(main) == left  # nothing new yet: follow the active window
    windows.insert(0, (20, (100, 100, 900, 700)))  # Notepad opens on the main monitor
    assert follower.pick(left) == main  # the new window wins over the active one


def test_follower_keeps_the_display_when_unsure():
    from openskydive.capture.displays_win import WindowFollower
    from openskydive.types import DisplayGeometry

    main, left = _screens()
    one = WindowFollower(windows=lambda: [], foreground=lambda: None, displays=lambda: [main])
    assert one.pick(main) == main  # a single monitor never switches
    none = WindowFollower(windows=lambda: [], foreground=lambda: None, displays=lambda: [main, left])
    assert none.pick(left) == left  # no window known
    fake = DisplayGeometry(0, 0.0, 0.0, 200.0, 100.0, 1.0)
    active = WindowFollower(windows=lambda: [], foreground=lambda: (1, (0, 0, 50, 50)), displays=lambda: [main, left])
    assert active.pick(fake) == fake  # a display that is not a real monitor (tests, fakes) is kept


def test_follower_survives_win32_errors():
    from openskydive.capture.displays_win import WindowFollower

    main, left = _screens()

    def broken():
        raise OSError("EnumWindows failed")

    follower = WindowFollower(windows=broken, foreground=broken, displays=lambda: [main, left])
    follower.mark()
    assert follower.pick(main) == main


def test_real_window_list_and_foreground_do_not_raise():
    from openskydive.capture.displays_win import app_windows, foreground_window

    assert isinstance(app_windows(), list)
    fg = foreground_window()
    assert fg is None or (isinstance(fg[0], int) and len(fg[1]) == 4)
