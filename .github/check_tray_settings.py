"""Open and reopen Settings from the packaged app's Windows tray menu."""

import ctypes
from ctypes import wintypes as w
from time import monotonic, sleep


def user32(name, result, *argtypes):
    function = getattr(ctypes.windll.user32, name)
    function.restype = result
    function.argtypes = argtypes
    return function


class GUIThreadInfo(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD), ("flags", w.DWORD), ("active", w.HWND),
        ("focus", w.HWND), ("capture", w.HWND), ("menu_owner", w.HWND),
        ("move_size", w.HWND), ("caret", w.HWND), ("caret_rect", w.RECT),
    ]


find_window = user32("FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
thread_for = user32("GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.c_void_p)
gui_info = user32("GetGUIThreadInfo", w.BOOL, w.DWORD, ctypes.POINTER(GUIThreadInfo))
post = user32("PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
visible = user32("IsWindowVisible", w.BOOL, w.HWND)
is_window = user32("IsWindow", w.BOOL, w.HWND)
window_rect = user32("GetWindowRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
set_cursor = user32("SetCursorPos", w.BOOL, ctypes.c_int, ctypes.c_int)
mouse_event = user32("mouse_event", None, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.WPARAM)


def wait_for(condition, message):
    deadline = monotonic() + 6
    while monotonic() < deadline:
        if result := condition():
            return result
        sleep(0.05)
    raise RuntimeError(message)


def open_settings(tray):
    thread = thread_for(tray, None)

    def menu_open():
        info = GUIThreadInfo(size=ctypes.sizeof(GUIThreadInfo))
        menu = find_window("#32768", None)
        if menu and visible(menu) and gui_info(thread, ctypes.byref(info)) and info.menu_owner == tray:
            return menu

    def settings_window():
        window = find_window(None, "MediaRemote Settings")
        if window and visible(window) and thread_for(window, None) == thread:
            return window
        if not is_window(tray):
            raise RuntimeError("MediaRemote exited after Settings was selected from the tray menu.")

    if not post(tray, 0x8001, 1, 0x0205):  # Tray notification: WM_RBUTTONUP.
        raise RuntimeError("Could not open the MediaRemote tray menu.")
    menu = wait_for(menu_open, "The MediaRemote tray menu did not open.")
    bounds = w.RECT()
    if not window_rect(menu, ctypes.byref(bounds)):
        raise RuntimeError("Could not find the tray menu on screen.")
    # Settings is the first of two equally sized items in the native menu.
    x = (bounds.left + bounds.right) // 2
    y = bounds.top + (bounds.bottom - bounds.top) // 4
    if not set_cursor(x, y):
        raise RuntimeError("Could not move the pointer onto the Settings menu item.")
    mouse_event(0x0002, 0, 0, 0, 0)  # Left button down.
    mouse_event(0x0004, 0, 0, 0, 0)  # Left button up.
    wait_for(lambda: not menu_open(), "Clicking Settings did not dismiss the tray menu.")
    return wait_for(settings_window, "The MediaRemote Settings window did not become visible.")


if __name__ == "__main__":
    tray = wait_for(lambda: find_window("LocalMediaRemoteTray", None), "MediaRemote's tray window did not start.")
    for _ in range(2):
        if not set_cursor(100, 100):
            raise RuntimeError("Could not position the pointer before opening the menu.")
        settings = open_settings(tray)
        post(settings, 0x0010, 0, 0)  # WM_CLOSE.
        wait_for(lambda: not is_window(settings), "The Settings window did not close.")
    print("Opened and closed MediaRemote Settings twice from the tray menu.")
