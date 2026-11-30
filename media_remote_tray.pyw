from collections import OrderedDict, deque
import ctypes
from ctypes import byref, c_float, c_int, c_void_p, POINTER, wintypes as w
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import re
import socket
from socketserver import TCPServer
import struct
import sys
from tempfile import NamedTemporaryFile
import threading
from uuid import UUID

import windows_media
from remote_page import NONCE, PAGE

PORT = 8765
KEYS = {"/previous": 0xB1, "/play": 0xB3, "/next": 0xB0}
STEPS = {"/down": -2, "/up": 2}
ART_PATH = re.compile(r"/art/([0-9a-f]{64})(?:/([0-9a-f]{32})(?:/([0-9a-f]{32}))?)?")
CLIENT_ID = re.compile(r"[0-9a-f]{32}")
SEEK_PATH = re.compile(r"/seek/([0-9a-f]{64})/(-?[0-9]{1,12})")
VOLUME_PATH = re.compile(r"/volume/([0-9]{1,3})")
SHARED_IPV4 = ipaddress.IPv4Network("100.64.0.0/10")


def read_config(path):
    try:
        config = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {"allowed_ips": []}
    except (OSError, ValueError) as error:
        raise OSError(f"Could not read {path.name}: {error}") from error
    if not isinstance(config, dict):
        raise OSError(f"{path.name}: expected a JSON object.")
    return config


def parse_allowed_ips(addresses):
    if not isinstance(addresses, list) or not all(isinstance(address, str) for address in addresses):
        raise ValueError("allowed_ips must be a list of IPv4 address strings.")
    return frozenset(ipaddress.IPv4Address(address) for address in addresses)


def load_allowed_ips(path):
    try:
        return parse_allowed_ips(read_config(path).get("allowed_ips"))
    except ValueError as error:
        raise OSError(f"{path.name}: {error}") from error


def save_allowed_ips(path, lines):
    addresses = parse_allowed_ips([line.strip() for line in lines if line.strip()])
    config = read_config(path)
    config["allowed_ips"] = list(map(str, sorted(addresses)))
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".media-remote-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(config, stream, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return addresses


def local_subnets():
    subnets = {}
    table = winapi(ctypes.windll.iphlpapi, "GetIpAddrTable", w.DWORD, c_void_p, POINTER(w.DWORD), w.BOOL)
    size = w.DWORD(1024)
    for _ in range(3):
        data = ctypes.create_string_buffer(size.value)
        error = table(data, byref(size), False)
        if error != 122:  # Insufficient buffer.
            break
    if error:
        raise ctypes.WinError(error)
    count, = struct.unpack_from("=I", data)
    for offset in range(4, 4 + count * 24, 24):  # MIB_IPADDRROW, address and mask in network order.
        address, mask = map(ipaddress.IPv4Address, struct.unpack_from("=4s4x4s", data, offset))
        network = ipaddress.IPv4Network((address, str(mask)), strict=False)
        if address.is_loopback:
            subnets[str(address)] = ipaddress.IPv4Network((address, 32))
        elif network.prefixlen < 32 and (network.is_private or network.subnet_of(SHARED_IPV4)):
            subnets[str(address)] = network
    return subnets


GUID = ctypes.c_uint32 * 4
ENUMERATOR, ENUMERATOR_IID, VOLUME_IID = [
    GUID.from_buffer_copy(UUID(value).bytes_le) for value in (
        "BCDE0395-E52F-467C-8E3D-C4579291692E",
        "A95664D2-9614-4F35-A746-DE8DB63617E6",
        "5CDF2C82-841E-4546-9722-0CF74078229A",
    )
]


def method(obj, slot, result, *args):
    vtable = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(result, c_void_p, *args)(vtable[slot])


def check(result):
    if result < 0:
        raise OSError(f"Windows audio error 0x{result & 0xffffffff:08x}")


def audio_state(step=0, *, level=None, toggle_mute=False):
    ole = ctypes.windll.ole32
    initialize = winapi(ole, "CoInitializeEx", w.LONG, c_void_p, w.DWORD)
    uninitialize = winapi(ole, "CoUninitialize", None)
    create = winapi(ole, "CoCreateInstance", w.LONG,
                    POINTER(GUID), c_void_p, w.DWORD, POINTER(GUID), POINTER(c_void_p))
    enumerator, device, endpoint = c_void_p(), c_void_p(), c_void_p()
    check(initialize(None, 0))
    try:
        check(create(byref(ENUMERATOR), None, 1, byref(ENUMERATOR_IID), byref(enumerator)))
        default = method(enumerator, 4, w.LONG, c_int, c_int, POINTER(c_void_p))
        check(default(enumerator, 0, 1, byref(device)))  # Default multimedia playback device.
        activate = method(device, 3, w.LONG, POINTER(GUID), w.DWORD, c_void_p, POINTER(c_void_p))
        check(activate(device, byref(VOLUME_IID), 23, None, byref(endpoint)))
        scalar = c_float()
        read = method(endpoint, 9, w.LONG, POINTER(c_float))
        if step:
            check(read(endpoint, byref(scalar)))
            level = max(0, min(100, round(scalar.value * 100) + step))
        if level is not None:
            write = method(endpoint, 7, w.LONG, c_float, c_void_p)
            check(write(endpoint, level / 100, None))
        check(read(endpoint, byref(scalar)))
        muted = w.BOOL()
        get_mute = method(endpoint, 15, w.LONG, POINTER(w.BOOL))
        check(get_mute(endpoint, byref(muted)))
        if toggle_mute:
            set_mute = method(endpoint, 14, w.LONG, w.BOOL, c_void_p)
            check(set_mute(endpoint, not muted.value, None))
            check(get_mute(endpoint, byref(muted)))
        return {"volume": round(scalar.value * 100), "muted": bool(muted.value)}
    finally:
        for obj in (endpoint, device, enumerator):
            if obj:
                method(obj, 2, w.ULONG)(obj)
        uninitialize()


def media_key(key):
    press = winapi(ctypes.windll.user32, "keybd_event", None, w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t)
    press(key, 0, 1, 0)  # Extended key down.
    press(key, 0, 3, 0)  # Extended key up.


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    allowed_ips = frozenset()
    volume_lock = threading.Lock()
    media_key_lock = threading.Lock()

    def __init__(self, *args, **kwargs):
        self.paused_sessions = OrderedDict()
        super().__init__(*args, **kwargs)

    def remember_paused(self, client, paused):
        if paused is None:
            self.paused_sessions.pop(client, None)
            return
        self.paused_sessions[client] = paused
        self.paused_sessions.move_to_end(client)
        if len(self.paused_sessions) > 64:
            self.paused_sessions.popitem(last=False)

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)  # Skip HTTPServer's DNS lookup.

    def verify_request(self, request, client):
        address = ipaddress.IPv4Address(client[0])
        if address not in self.allowed_ips:
            return False
        try:
            subnet = local_subnets().get(request.getsockname()[0])
        except (OSError, ValueError):
            return False
        return subnet is not None and address in subnet


class Handler(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", content_type="text/plain; charset=utf-8", *, cache="no-store"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Cache-Control", cache)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status != 204:
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", content_type)
        if content_type.startswith("text/html"):
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'none'; style-src 'nonce-{NONCE}'; script-src 'nonce-{NONCE}'; "
                "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
            )
        self.end_headers()
        if data:
            self.wfile.write(data)

    def selected_session(self, source):
        session = windows_media.query(windows_media.find_session, source)
        if session is None:
            raise windows_media.PlaybackUnavailable(
                "This media session ended. Choose another source or Automatic."
            )
        return session

    def reply_sessions(self):
        try:
            sessions = windows_media.query(windows_media.list_sessions)
        except (OSError, AttributeError):
            self.reply(503, "Windows media sessions unavailable.")
        else:
            self.reply(200, json.dumps(sessions), "application/json")

    def reply_media(self, legacy, paused=None, source=None):
        try:
            session = self.selected_session(source) if source else None
            if paused is None:
                args = (session,) if session is not None else ()
                metadata = windows_media.query(windows_media.now_playing, *args)
            else:
                metadata = windows_media.query(windows_media.now_playing, paused.session)
                if paused.track is not None and metadata.get("track") != paused.track:
                    self.reply(409, "The paused media has changed. Select a media source to switch.")
                    return
                metadata.update(playing=False, rate=0, resumePending=True)
        except windows_media.SessionChanging:
            self.reply(202, json.dumps({"changingTrack": True}), "application/json")
            return
        except windows_media.PlaybackUnavailable as error:
            self.reply(409, str(error))
            return
        except (OSError, AttributeError):
            if legacy:
                self.reply(200)
            else:
                self.reply(503, "Windows media session unavailable.")
            return
        if legacy:
            self.reply(200, " — ".join(filter(None, (metadata.get("title"), metadata.get("artist")))))
        else:
            self.reply(200, json.dumps(metadata), "application/json")

    def reply_art(self, track, paused=None, source=None):
        try:
            selected = self.selected_session(source) if source else None
            session = paused.session if paused else selected
            args = (track, session) if session is not None else (track,)
            image = windows_media.query(windows_media.artwork, *args)
        except (windows_media.PlaybackUnavailable, OSError, AttributeError):
            image = None
        if image is None:
            self.reply(404, "Artwork unavailable.")
        else:
            content_type, data = image
            self.reply(200, data, content_type, cache="private, max-age=300")

    def reply_playback(self, command, client=None, resume_expected=False, source=None):
        selected_skip = bool(source and command in ("/next", "/previous"))
        try:
            with self.server.media_key_lock:
                paused = self.server.paused_sessions.get(client) if client else None
                if resume_expected and paused is None:
                    raise windows_media.PlaybackUnavailable(
                        "The paused session is no longer available. Select a media source to switch."
                    )
                if selected_skip:
                    changed = windows_media.query(windows_media.skip_selected, source, command)
                    if changed and paused:
                        self.server.remember_paused(client, None)
                else:
                    selected = self.selected_session(source) if source else None
                    if command == "/play" and client:
                        changed = windows_media.query(
                            windows_media.toggle_for_browser, paused,
                            lambda session: self.server.remember_paused(client, session), selected,
                        )
                    else:
                        session = paused.session if paused else selected
                        args = (command, session) if session is not None else (command,)
                        changed = windows_media.query(windows_media.send_transport_command, *args)
                if not changed:
                    if paused or source:
                        raise windows_media.PlaybackUnavailable("The selected player declined the command.")
                    media_key(KEYS[command])
                resume_pending = bool(client and client in self.server.paused_sessions)
        except windows_media.PlaybackUnavailable as error:
            self.reply(409, str(error))
        except (OSError, AttributeError):
            self.reply(503, "Windows could not confirm the playback command.")
        else:
            if client and (command == "/play" or selected_skip):
                self.reply(200, json.dumps({
                    "resumePending": resume_pending, "changingTrack": selected_skip,
                }), "application/json")
            else:
                self.reply(204)

    def reply_seek(self, track, position, client, resume_expected, source=None):
        try:
            with self.server.media_key_lock:
                paused = self.server.paused_sessions.get(client)
                if resume_expected and paused is None:
                    self.reply(409, "The paused session is no longer available. Select a media source to switch.")
                    return
                selected = self.selected_session(source) if source else None
                session = paused.session if paused else selected
                args = (track, int(position), session) if session is not None else (track, int(position))
                changed = windows_media.query(windows_media.seek, *args)
        except windows_media.PlaybackUnavailable as error:
            self.reply(409, str(error))
        except (OSError, AttributeError):
            self.reply(503, "Windows media session unavailable.")
        else:
            if changed:
                self.reply(204)
            else:
                self.reply(409, "The current player cannot seek to that position.")

    def reply_audio(self, *, legacy=False, step=0, level=None, toggle_mute=False):
        try:
            with self.server.volume_lock:
                state = audio_state(step, level=level, toggle_mute=toggle_mute)
        except OSError:
            self.reply(503, "Windows audio unavailable.")
        else:
            if legacy:
                self.reply(200, str(state["volume"]))
            else:
                self.reply(200, json.dumps(state), "application/json")

    def handle_request(self, post):
        address, port = self.connection.getsockname()
        host = f"{address}:{port}"
        if self.headers.get_all("Host") != [host]:
            self.reply(403, "Use the PC's local IPv4 address.")
            return
        if post and (self.headers.get_all("Origin") != [f"http://{host}"]
                     or self.headers.get_all("X-Media-Remote") != ["1"]):
            self.reply(403, "Same-origin requests only.")
            return
        client = self.headers.get("X-Media-Client", "")
        client = client if CLIENT_ID.fullmatch(client) else None
        resume_expected = client is not None and self.headers.get("X-Media-Resume") == "1"
        source = self.headers.get("X-Media-Source", "")
        if source and (not client or not CLIENT_ID.fullmatch(source)):
            self.reply(400, "Invalid media source.")
            return
        command = self.path
        if not post and command == "/":
            self.reply(200, PAGE, "text/html; charset=utf-8")
        elif not post and command == "/sessions":
            self.reply_sessions()
        elif not post and command in ("/track", "/now-playing"):
            paused = self.server.paused_sessions.get(client)
            if resume_expected and paused is None:
                self.reply(409, "The paused session is no longer available. Select a media source to switch.")
            else:
                self.reply_media(legacy=command == "/track", paused=paused, source=source)
        elif not post and (art := ART_PATH.fullmatch(command)):
            self.reply_art(art[1], self.server.paused_sessions.get(art[2]), art[3])
        elif post and command in KEYS:
            self.reply_playback(command, client, resume_expected, source)
        elif post and command == "/select-source" and client:
            with self.server.media_key_lock:
                self.server.remember_paused(client, None)
            self.reply(204)
        elif post and (seek := SEEK_PATH.fullmatch(command)):
            self.reply_seek(seek[1], seek[2], client, resume_expected, source)
        elif not post and command in ("/volume", "/audio"):
            self.reply_audio(legacy=command == "/volume")
        elif post and command in STEPS:
            self.reply_audio(legacy=True, step=STEPS[command])
        elif post and command == "/mute":
            self.reply_audio(toggle_mute=True)
        elif post and (volume := VOLUME_PATH.fullmatch(command)):
            level = int(volume[1])
            if level <= 100:
                self.reply_audio(level=level)
            else:
                self.reply(400, "Volume must be between 0 and 100.")
        else:
            self.reply(404, "Unknown command.")

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        if "Transfer-Encoding" in self.headers or self.headers.get_all("Content-Length", []) not in ([], ["0"]):
            self.reply(400, "Expected an empty request.")
            return
        self.handle_request(True)


def winapi(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype, function.argtypes = result, args
    return function


def tray_icon_resource():
    # A white play symbol on a blue badge, with transparent corners.
    rows = (
        "...##########...",
        "..############..",
        ".##############.",
        "################",
        "#####*##########",
        "#####***########",
        "#####*****######",
        "#####*******####",
        "#####*******####",
        "#####*****######",
        "#####***########",
        "#####*##########",
        "################",
        ".##############.",
        "..############..",
        "...##########...",
    )
    colors = {".": bytes(4), "#": bytes.fromhex("e8 62 4a ff"), "*": bytes.fromhex("ff ff ff ff")}
    pixels = b"".join(colors[pixel] for row in reversed(rows) for pixel in row)
    mask = b"".join(
        struct.pack(">Hxx", sum(1 << (15 - x) for x, pixel in enumerate(row) if pixel == "."))
        for row in reversed(rows)
    )
    # The resource stores a bottom-up color bitmap followed by a 1-bit mask.
    header = struct.pack("<IiiHHIIiiII", 40, 16, 32, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    return header + pixels + mask


def create_tray_icon(user):
    resource = tray_icon_resource()
    data = ctypes.create_string_buffer(resource)
    create = winapi(user, "CreateIconFromResourceEx", w.HICON, c_void_p, w.DWORD, w.BOOL,
                    w.DWORD, c_int, c_int, w.UINT)
    return create(data, len(resource), True, 0x00030000, 0, 0, 0)


def tray_tooltip(allowed_ips, subnets):
    if not allowed_ips:
        return "Media Remote\nNo IPs allowed"
    if subnets is None:
        return "Media Remote\nLocal IP unavailable"
    hosts = sorted(host for host, subnet in subnets.items() if any(peer in subnet for peer in allowed_ips))
    lan_hosts = [host for host in hosts if not ipaddress.IPv4Address(host).is_loopback]
    if lan_hosts:
        return "\n".join(["Media Remote"] + [f"http://{host}:{PORT}" for host in lan_hosts[:3]])
    if hosts:
        return f"Media Remote (PC only)\nhttp://{hosts[0]}:{PORT}"
    return "Media Remote\nNo local IP matches the whitelist"


def tray(server, config_path):
    import tkinter as tk

    from remote_settings import SettingsWindow

    user = ctypes.windll.user32
    proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [
            ("style", w.UINT), ("procedure", proc_type), ("class_extra", c_int),
            ("window_extra", c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
            ("cursor", w.HANDLE), ("background", w.HBRUSH),
            ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
        ]

    class IconData(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD), ("window", w.HWND), ("id", w.UINT), ("flags", w.UINT),
            ("callback", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128),
            ("state", w.DWORD), ("state_mask", w.DWORD), ("info", w.WCHAR * 256),
            ("version", w.UINT), ("title", w.WCHAR * 64), ("info_flags", w.DWORD),
            ("guid", GUID), ("balloon_icon", w.HICON),
        ]

    notify = winapi(ctypes.windll.shell32, "Shell_NotifyIconW", w.BOOL, w.DWORD, POINTER(IconData))
    module = winapi(ctypes.windll.kernel32, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
    register = winapi(user, "RegisterClassW", w.ATOM, POINTER(WindowClass))
    create = winapi(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR,
                    w.DWORD, c_int, c_int, c_int, c_int, w.HWND, w.HMENU, w.HINSTANCE, c_void_p)
    default = winapi(user, "DefWindowProcW", ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    destroy = winapi(user, "DestroyWindow", w.BOOL, w.HWND)
    destroy_icon = winapi(user, "DestroyIcon", w.BOOL, w.HICON)
    post = winapi(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    register_message = winapi(user, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
    cursor = winapi(user, "GetCursorPos", w.BOOL, POINTER(w.POINT))
    foreground = winapi(user, "SetForegroundWindow", w.BOOL, w.HWND)
    new_menu = winapi(user, "CreatePopupMenu", w.HMENU)
    append = winapi(user, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
    popup = winapi(user, "TrackPopupMenu", w.UINT, w.HMENU, w.UINT, c_int, c_int, c_int, w.HWND, c_void_p)
    destroy_menu = winapi(user, "DestroyMenu", w.BOOL, w.HMENU)

    taskbar_created = register_message("TaskbarCreated")
    icon = IconData()
    icon.size, icon.id, icon.flags, icon.callback = ctypes.sizeof(icon), 1, 7, 0x8001
    menu = new_menu()
    if not menu:
        raise OSError("Could not create the tray menu.")
    window = None
    root = None
    settings = None
    tray_actions = deque()

    def update_addresses(select_first=False):
        try:
            subnets = local_subnets()
        except (OSError, ValueError):
            subnets = None
        allowed_ips = server.allowed_ips
        if settings and settings.winfo_exists():
            hosts = [
                host for host in subnets or {}
                if not ipaddress.IPv4Address(host).is_loopback
            ]
            hosts.sort(key=lambda host: (not any(peer in subnets[host] for peer in allowed_ips), host))
            settings.update_addresses([f"http://{host}:{PORT}" for host in hosts], select_first)
        return tray_tooltip(allowed_ips, subnets)

    def update_tray(select_first=False):
        tip = update_addresses(select_first)
        if tip != icon.tip:
            previous_tip, icon.tip = icon.tip, tip
            if not notify(1, byref(icon)):  # NIM_MODIFY
                icon.tip = previous_tip

    def tick():
        update_tray()
        root.after(5000, tick)

    def save(lines):
        server.allowed_ips = save_allowed_ips(config_path, lines)
        update_tray(select_first=True)

    def show_settings():
        nonlocal settings
        if settings and settings.winfo_exists():
            settings.deiconify()
            settings.lift()
            settings.focus_force()
        else:
            settings = SettingsWindow(root, server.allowed_ips, save)
            update_addresses()

    def restore_tray():
        icon.tip = update_addresses()
        notify(0, byref(icon))  # Restore the icon after Explorer restarts.

    def run_tray_actions():
        # Win32 messages can arrive while Tcl dispatches events. Run Tk calls
        # from a Tk callback, after the native window procedure has returned.
        try:
            while tray_actions:
                tray_actions.popleft()()
        finally:
            root.after(50, run_tray_actions)

    @proc_type
    def on_message(hwnd, message, wp, lp):
        if message == icon.callback and lp == 0x205:  # WM_RBUTTONUP
            point = w.POINT()
            if cursor(byref(point)):
                foreground(hwnd)
                choice = popup(menu, 0x182, point.x, point.y, 0, hwnd, None)
                post(hwnd, 0, 0, 0)  # Let Windows dismiss the popup cleanly.
                if choice == 1:
                    tray_actions.append(root.quit)
                elif choice == 2:
                    tray_actions.append(show_settings)
            return 0
        if taskbar_created and message == taskbar_created and icon.window:
            tray_actions.append(restore_tray)
            return 0
        if message == 0x10:  # WM_CLOSE
            tray_actions.append(root.quit)
            return 0
        return default(hwnd, message, wp, lp)

    try:
        root = tk.Tk()
        root.withdraw()
        icon.icon = create_tray_icon(user)
        if not icon.icon:
            raise OSError("Could not create the tray icon.")
        if not append(menu, 0, 2, "Settings…") or not append(menu, 0, 1, "Exit"):
            raise OSError("Could not populate the tray menu.")
        window_class = WindowClass()
        window_class.procedure, window_class.instance = on_message, module(None)
        window_class.name = "LocalMediaRemoteTray"
        if not register(byref(window_class)):
            raise OSError("Could not register the tray window.")
        window = create(0, window_class.name, "Media Remote", 0, 0, 0, 0, 0,
                        None, None, window_class.instance, None)
        if not window:
            raise OSError("Could not create the tray window.")
        icon.window = window
        icon.tip = update_addresses()
        if not notify(0, byref(icon)):  # NIM_ADD
            raise OSError("Could not add the tray icon.")
        root.after(50, run_tray_actions)
        root.after(5000, tick)
        root.mainloop()
    finally:
        if window:
            notify(2, byref(icon))  # NIM_DELETE
            destroy(window)
        if icon.icon:
            destroy_icon(icon.icon)
        destroy_menu(menu)
        if root is not None:
            root.destroy()


def main():
    if sys.platform != "win32":
        sys.exit("Run this script on Windows.")
    program_path = sys.executable if getattr(sys, "frozen", False) else __file__
    config_path = Path(program_path).with_name("config.json")
    allowed_ips = load_allowed_ips(config_path)
    with Server(("", PORT), Handler) as server:
        server.allowed_ips = allowed_ips
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            tray(server, config_path)
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        message_box = winapi(ctypes.windll.user32, "MessageBoxW", c_int,
                             w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
        message_box(None, str(error), "Media Remote", 0x10)
        sys.exit(1)
