"""Drive the Windows API boundary with in-memory handles on any host."""

import ctypes
from unittest.mock import Mock

import pytest

from openskydive.act import windows
from openskydive.providers import windows_trust as trust


@pytest.fixture
def desktop(monkeypatch):
    api = Mock()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: api, raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *args: lambda f: f, raising=False)
    api.EnumWindows.side_effect = lambda callback, arg: callback(10, arg)
    api.GetWindowTextLengthW.return_value = 20
    api.GetWindowTextW.side_effect = lambda hwnd, buf, size: setattr(buf, "value", "Untitled")
    api.GetWindowThreadProcessId.return_value = 1
    return api


def test_close_only_matching_process(desktop):
    def image(handle, flags, buf, size):
        buf.value = "NOTEPAD.EXE"
        return True

    desktop.QueryFullProcessImageNameW.side_effect = image
    with pytest.raises(FileNotFoundError):
        windows.close_windows_app("Paint")
    desktop.PostMessageW.assert_not_called()
    windows.close_windows_app("Notepad")
    desktop.PostMessageW.assert_called_once_with(10, 0x0010, 0, 0)
    assert desktop.CloseHandle.call_count == 2


@pytest.mark.parametrize(
    "label,exe",
    [
        ("VS Code", "Code.exe"),
        ("WhatsApp Desktop", "WhatsApp.Root.exe"),
        ("Camera", "WindowsCamera.exe"),
        ("Discord", "Discord.exe"),
        ("Telegram Desktop", "Telegram.exe"),
        ("VLC media player", "vlc.exe"),
        ("Brave", "brave.exe"),
        ("Windows Terminal", "WindowsTerminal.exe"),
    ],
)
def test_close_supports_common_installed_apps_and_shared_aliases(desktop, label, exe):
    desktop.QueryFullProcessImageNameW.side_effect = lambda h, f, buf, s: setattr(buf, "value", exe) or True
    windows.close_windows_app(label)
    desktop.PostMessageW.assert_called_once_with(10, 0x0010, 0, 0)


def test_close_rejects_invalid_and_unknown_app_names():
    for bad in ("explorer-but-not-really", "foo*bar", "foo?bar", r"C:\Windows\notepad.exe"):
        with pytest.raises(ValueError):
            windows.close_windows_app(bad)


def test_editor_checks_focus_and_verifies_write(desktop):
    def get_info(thread, info):
        info._obj.active = 10
        info._obj.focus = 20
        return True

    def class_name(hwnd, buf, size):
        buf.value = "Notepad" if hwnd.value == 10 else "Edit"
        return len(buf.value)

    document = []

    def message(hwnd, code, param, data, flags, timeout, result):
        assert hwnd.value == 20
        if code == 0x00C2:
            document.append(data.value)
        elif code == 0x000D:
            data.value = "".join(document)
        elif code == 0x000E:
            result._obj.value = len("".join(document))
        else:
            pytest.fail("unexpected editor message")
        return True

    desktop.GetGUIThreadInfo.side_effect = get_info
    desktop.GetClassNameW.side_effect = class_name
    desktop.SendMessageTimeoutW.side_effect = message
    desktop.GetAncestor.return_value = 10
    assert windows.focused_notepad(11) is None
    assert windows.notepad_editors() == {20: 0}
    windows.write_blank_notepad(20, "hello")
    assert windows.focused_notepad() == (20, 5)
    with pytest.raises(ValueError, match="no longer available"):
        windows.write_blank_notepad(20, "overwrite")
    assert document == ["hello"]
    desktop.SendMessageTimeoutW.side_effect = None
    desktop.SendMessageTimeoutW.return_value = 0
    assert windows.focused_notepad() is None


def test_store_apps_require_unique_id(monkeypatch):
    output = b"""[
        {"Name":"Demo","AppID":"pkg_1!App"},
        {"Name":"Other","AppID":"pkg_2!App"},
        {"Name":"other","AppID":"pkg_3!App"},
        {"Name":"Invalid","AppID":"launch --args"}
    ]"""
    run = Mock(return_value=Mock(stdout=output))
    monkeypatch.setattr(windows.subprocess, "run", run)
    monkeypatch.setattr(windows.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    assert windows.packaged_apps.__wrapped__() == {"demo": "pkg_1!App"}
    assert run.call_args.kwargs["check"]


@pytest.mark.parametrize("mask, expected", [(1, True), (2, False), (0x40000000, False)])
def test_codex_trust_checks_untrusted_write_access(desktop, tmp_path, mask, expected):
    # A single access-allowed entry for a principal other than the owner.
    entry = (ctypes.c_uint32 * 3)(0, mask, 0)
    owner = ctypes.create_unicode_buffer("owner")
    other = ctypes.create_unicode_buffer("other")

    def token_info(token, kind, data, length, needed):
        needed._obj.value = ctypes.sizeof(trust._TokenUser)
        if data is not None:
            ctypes.cast(data, ctypes.POINTER(trust._TokenUser)).contents.user.sid = 1
        return True

    def convert(sid, result):
        sid = getattr(sid, "value", sid)
        result._obj.value = ctypes.addressof(owner if sid == 1 else other)
        return True

    def descriptor(path, kind, flags, user, group, dacl, sacl, result):
        user._obj.value = 1
        dacl._obj.value = 2
        result._obj.value = 3
        return 0

    def info(dacl, output, size, kind):
        output._obj.ace_count = 1
        return True

    def ace(dacl, index, result):
        result._obj.value = ctypes.addressof(entry)
        return True

    desktop.GetTokenInformation.side_effect = token_info
    desktop.ConvertSidToStringSidW.side_effect = convert
    desktop.GetNamedSecurityInfoW.side_effect = descriptor
    desktop.GetAclInformation.side_effect = info
    desktop.GetAce.side_effect = ace
    assert trust.checks_available()
    assert trust.safe_owner(tmp_path) is expected
    assert desktop.CloseHandle.call_count == 2
    desktop.GetNamedSecurityInfoW.side_effect = OSError("unavailable")
    assert not trust.safe_owner(tmp_path)


def test_codex_trust_accepts_owner_rights_ace(desktop, tmp_path):
    # os.mkdir(0o700) on Windows 3.13+ grants full control to OWNER RIGHTS
    # (S-1-3-4) instead of an explicit user SID; the owner is already checked.
    entry = (ctypes.c_uint32 * 3)(0, 0x40000000, 0)
    owner = ctypes.create_unicode_buffer("owner")
    owner_rights = ctypes.create_unicode_buffer("S-1-3-4")

    def token_info(token, kind, data, length, needed):
        needed._obj.value = ctypes.sizeof(trust._TokenUser)
        if data is not None:
            ctypes.cast(data, ctypes.POINTER(trust._TokenUser)).contents.user.sid = 1
        return True

    def convert(sid, result):
        sid = getattr(sid, "value", sid)
        result._obj.value = ctypes.addressof(owner if sid == 1 else owner_rights)
        return True

    def descriptor(path, kind, flags, user, group, dacl, sacl, result):
        user._obj.value = 1
        dacl._obj.value = 2
        result._obj.value = 3
        return 0

    def info(dacl, output, size, kind):
        output._obj.ace_count = 1
        return True

    def ace(dacl, index, result):
        result._obj.value = ctypes.addressof(entry)
        return True

    desktop.GetTokenInformation.side_effect = token_info
    desktop.ConvertSidToStringSidW.side_effect = convert
    desktop.GetNamedSecurityInfoW.side_effect = descriptor
    desktop.GetAclInformation.side_effect = info
    desktop.GetAce.side_effect = ace
    assert trust.safe_owner(tmp_path) is True


def test_private_dacl_names_the_current_user(monkeypatch):
    from openskydive.providers import windows_trust

    monkeypatch.setattr(windows_trust, "_current_user_sid", lambda: "S-1-5-21-1-2-3-1001")
    assert windows_trust._private_sddl().endswith("(A;OICI;FA;;;S-1-5-21-1-2-3-1001)")
