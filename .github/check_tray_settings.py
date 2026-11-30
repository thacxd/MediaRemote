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
        return gui_info(thread, ctypes.byref(info)) and info.menu_owner == tray

    def settings_window():
        window = find_window(None, "MediaRemote Settings")
        if window and visible(window) and thread_for(window, None) == thread:
            return window
        if not is_window(tray):
            raise RuntimeError("MediaRemote exited after Settings was selected from the tray menu.")

    if not post(tray, 0x8001, 1, 0x0205):  # Tray notification: WM_RBUTTONUP.
        raise RuntimeError("Could not open the MediaRemote tray menu.")
    wait_for(menu_open, "The MediaRemote tray menu did not open.")
    for key in (0x24, 0x0D):  # Home selects Settings, then Enter activates it.
        post(tray, 0x0100, key, 1)  # WM_KEYDOWN.
        post(tray, 0x0101, key, 0)  # WM_KEYUP.
    return wait_for(settings_window, "The MediaRemote Settings window did not become visible.")


if __name__ == "__main__":
    tray = wait_for(lambda: find_window("LocalMediaRemoteTray", None), "MediaRemote's tray window did not start.")
    for _ in range(2):
        settings = open_settings(tray)
        post(settings, 0x0010, 0, 0)  # WM_CLOSE.
        wait_for(lambda: not is_window(settings), "The Settings window did not close.")
    print("Opened and closed MediaRemote Settings twice from the tray menu.")
