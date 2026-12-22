"""Exercise the Windows pointer policy on CI without touching a desktop."""
from unittest.mock import Mock

import pytest

from live_subtitles.gui import windows_pointer as win


def packed(x, y):
    return ((y & 0xffff) << 16) | (x & 0xffff)


@pytest.fixture
def drag():
    user = Mock()
    user.GetForegroundWindow.return_value = 42
    user.IsZoomed.return_value = False
    user.GetCapture.return_value = 123

    def window_rect(hwnd, rect):
        assert hwnd == 123
        r = rect._obj
        r.left, r.top, r.right, r.bottom = -1200, -900, -200, -500
        return True

    def minmax(hwnd, message, wp, address):
        assert (hwnd, message, wp) == (123, win.WM_GETMINMAXINFO, 0)
        minimum = win._MinMaxInfo.from_address(address).min_track
        minimum.x, minimum.y = 712, 64  # DPI-scaled minimum including native frame.

    def to_screen(hwnd, pointer):
        # Captured mouse coordinates are client-relative and can be negative.
        assert hwnd == 123
        pointer._obj.x -= 1180
        pointer._obj.y -= 850
        return True

    user.GetWindowRect.side_effect = window_rect
    user.SendMessageW.side_effect = minmax
    user.ClientToScreen.side_effect = to_screen
    yield win._FrameDrag(user)
    user.SetForegroundWindow.assert_not_called()
    user.SetActiveWindow.assert_not_called()
    user.SetFocus.assert_not_called()


@pytest.mark.parametrize("hit", [win.HTCLIENT, win.HTCAPTION, *range(10, 18)])
def test_mouse_activation_preserves_click_without_keyboard_activation(drag, hit):
    assert drag.handle(123, win.WM_MOUSEACTIVATE, 123, packed(hit, 0x201)) == win.MA_NOACTIVATE
    assert not drag.user.method_calls


@pytest.mark.parametrize("hit", [3, 8, 9, 20])  # System menu, minimize, maximize, close
def test_system_buttons_are_not_intercepted(drag, hit):
    assert drag.handle(123, win.WM_MOUSEACTIVATE, 123, packed(hit, 0xa1)) is None
    assert drag.handle(123, win.WM_NCLBUTTONDOWN, hit, 0) is None
    assert not drag.user.method_calls


@pytest.mark.parametrize("active,zoomed", [(123, False), (42, True)])
def test_active_or_maximized_window_keeps_standard_system_drag(drag, active, zoomed):
    drag.user.GetForegroundWindow.return_value = active
    drag.user.IsZoomed.return_value = zoomed
    assert drag.handle(123, win.WM_NCLBUTTONDOWN, win.HTCAPTION, 0) is None
    drag.user.SetCapture.assert_not_called()


@pytest.mark.parametrize("hit,expected", [
    (2, (-1180, -890, 1000, 400)),
    (10, (-1180, -900, 980, 400)), (11, (-1200, -900, 1020, 400)),
    (12, (-1200, -890, 1000, 390)), (13, (-1180, -890, 980, 390)),
    (14, (-1200, -890, 1020, 390)), (15, (-1200, -900, 1000, 410)),
    (16, (-1180, -900, 980, 410)), (17, (-1200, -900, 1020, 410)),
])
def test_signed_virtual_screen_drag_and_all_resize_directions(drag, hit, expected):
    assert drag.handle(123, win.WM_NCLBUTTONDOWN, hit, packed(-1200, -900)) == 0
    assert drag.handle(123, win.WM_MOUSEMOVE, 1, packed(0, -40)) == 0
    drag.user.SetWindowPos.assert_called_once_with(123, None, *expected, 0x214)
    assert drag.handle(123, win.WM_LBUTTONUP, 0, 0) == 0
    assert drag.hwnd is None
    drag.user.ReleaseCapture.assert_called_once()


@pytest.mark.parametrize("hit,delta,origin", [(13, 1500, (-912, -564)), (17, -1500, (-1200, -900))])
def test_minimum_tracks_tk_frame_and_keeps_opposite_corner(drag, hit, delta, origin):
    drag.handle(123, win.WM_NCLBUTTONDOWN, hit, packed(-1180, -850))
    drag.handle(123, win.WM_MOUSEMOVE, 1, packed(delta, delta))
    drag.user.SetWindowPos.assert_called_once_with(123, None, *origin, 712, 64, 0x214)


@pytest.mark.parametrize("message", [win.WM_CANCELMODE, win.WM_NCDESTROY, win.WM_MOUSEMOVE, win.WM_CAPTURECHANGED])
def test_cancel_lost_release_or_destroy_never_releases_another_windows_capture(drag, message):
    drag.handle(123, win.WM_NCLBUTTONDOWN, 10, 0)
    if message == win.WM_CAPTURECHANGED:
        drag.user.GetCapture.return_value = 456
    assert drag.handle(123, message, 0, 0) is None
    assert drag.hwnd is None
    assert drag.user.ReleaseCapture.call_count == int(message != win.WM_CAPTURECHANGED)
    assert drag.handle(123, win.WM_MOUSEMOVE, 1, 0) is None
    drag.user.SetWindowPos.assert_not_called()


@pytest.mark.parametrize("failure", ["capture", "coordinates", "position", "interrupted"])
def test_native_failure_cancels_only_current_gesture(drag, failure):
    if failure == "capture":
        drag.user.GetCapture.return_value = 456
    elif failure == "coordinates":
        drag.user.ClientToScreen.side_effect = None
        drag.user.ClientToScreen.return_value = False
    elif failure == "interrupted":
        drag.user.SetWindowPos.side_effect = OSError("window closed")
    else:
        drag.user.SetWindowPos.return_value = False
    drag.handle(123, win.WM_NCLBUTTONDOWN, 10, 0)
    drag.handle(123, win.WM_MOUSEMOVE, 1, 0)
    assert drag.hwnd is None
    assert drag.user.ReleaseCapture.call_count == int(failure != "capture")
    drag.user.GetCapture.return_value = 123
    drag.handle(123, win.WM_NCLBUTTONDOWN, 10, 0)
    assert drag.hwnd == 123
