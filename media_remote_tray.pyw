from contextlib import ExitStack
import ctypes
from ctypes import byref, c_float, c_int, c_void_p, POINTER, wintypes as w
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import secrets
import socket
from socketserver import TCPServer
import struct
import sys
import threading
import time
from uuid import UUID

PORT = 8765
KEYS = {"/previous": 0xB1, "/play": 0xB3, "/next": 0xB0}
STEPS = {"/down": -2, "/up": 2}
NONCE = secrets.token_urlsafe(16)
SHARED_IPV4 = ipaddress.IPv4Network("100.64.0.0/10")

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Media Remote</title>
<style nonce="@nonce@">
  :root { color-scheme:dark; background:#14171e; color:#f1f4ff; font:16px system-ui,sans-serif }
  main { max-width:400px; margin:36px auto; padding:0 12px }
  h1 { margin:0 0 20px; font-size:28px }
  #track { overflow-wrap:anywhere }
  .row { display:grid; grid-template-columns:1fr 1.2fr 1fr; gap:8px; margin:12px 0 }
  button {
    min-height:60px; padding:6px; background:#272f42; color:inherit; font:inherit;
    border:1px solid #58617a; border-radius:10px; touch-action:manipulation
  }
  button:active { background:#3c4863 }
  .play { background:#adbeff; color:#111c39 }
  output { align-self:center; text-align:center; font-size:24px; font-variant-numeric:tabular-nums }
  #message { color:#c3cbe0 }
</style>
<main>
  <h1>Media Remote</h1>
  <p id="track" hidden></p>
  <div class="row">
    <button data-command="previous">Previous</button>
    <button class="play" data-command="play">Play / Pause</button>
    <button data-command="next">Next</button>
  </div>
  <div class="row" aria-label="Volume">
    <button data-command="down" aria-label="Decrease volume by 2 percentage points">&minus;2</button>
    <output id="volume" aria-label="Current volume">&mdash;</output>
    <button data-command="up" aria-label="Increase volume by 2 percentage points">+2</button>
  </div>
  <p id="message" role="status"></p>
</main>
<script nonce="@nonce@">
  const track = document.getElementById('track');
  const volume = document.getElementById('volume');
  const message = document.getElementById('message');
  let pending = 0;
  const queues = {playback: Promise.resolve(), volume: Promise.resolve()};
  const errors = {playback: '', volume: '', poll: ''};

  function setRequestError(source, error) {
    errors[source] = error;
    message.textContent = errors.volume || errors.playback || errors.poll;
  }

  function send(command) {
    const deadline = performance.now() + 4000;
    pending++;
    const queueName = command && command !== 'up' && command !== 'down' ? 'playback' : 'volume';
    const source = command ? queueName : 'poll';
    queues[queueName] = queues[queueName].then(async () => {
      const abort = new AbortController();
      let timeout;
      try {
        const remaining = deadline - performance.now();
        if (remaining <= 0) {
          setRequestError(source, 'Request timed out.');
          return;
        }
        timeout = setTimeout(() => abort.abort(), remaining);
        const response = await fetch(command ? '/' + command : '/volume', {
          method: command ? 'POST' : 'GET',
          headers: { 'X-Media-Remote': '1' },
          signal: abort.signal
        });
        const value = await response.text();
        if (response.status === 200) {
          errors.poll = '';
          if (volume.textContent !== value + '%') volume.textContent = value + '%';
        }
        setRequestError(source, response.ok ? '' : value);
      } catch {
        setRequestError(source, abort.signal.aborted ? 'Request timed out.' : 'Cannot reach the PC.');
      } finally {
        clearTimeout(timeout);
        pending--;
      }
    });
  }

  for (const button of document.querySelectorAll('button[data-command]')) {
    button.addEventListener('click', () => send(button.dataset.command));
  }
  async function refreshTrack() {
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 4000);
    let value = '';
    try {
      const response = await fetch('/track', {signal: abort.signal});
      if (response.ok) value = await response.text();
    } catch {
      // Track information is optional.
    } finally {
      clearTimeout(timeout);
    }
    if (track.textContent !== value) track.textContent = value;
    track.hidden = !value;
  }

  function refresh() {
    if (!pending) send();
    refreshTrack();
  }

  setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  refresh();
</script></html>
""".replace("@nonce@", NONCE).encode("utf-8")


def load_allowed_ips(path):
    try:
        config = json.loads(path.read_bytes())
    except FileNotFoundError:
        return frozenset()
    except (OSError, ValueError) as error:
        raise OSError(f"Could not read {path.name}: {error}") from error

    addresses = config.get("allowed_ips") if isinstance(config, dict) else None
    if not isinstance(addresses, list) or not all(isinstance(address, str) for address in addresses):
        raise OSError(f"{path.name}: allowed_ips must be a list of IPv4 address strings.")
    try:
        return frozenset(ipaddress.IPv4Address(address) for address in addresses)
    except ValueError as error:
        raise OSError(f"{path.name}: {error}") from error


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


def master_volume(step):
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
        check(read(endpoint, byref(scalar)))
        if step:
            target = max(0, min(100, round(scalar.value * 100) + step))
            write = method(endpoint, 7, w.LONG, c_float, c_void_p)
            check(write(endpoint, target / 100, None))
            check(read(endpoint, byref(scalar)))
        return round(scalar.value * 100)
    finally:
        for obj in (endpoint, device, enumerator):
            if obj:
                method(obj, 2, w.ULONG)(obj)
        uninitialize()


def current_track():
    combase = ctypes.windll.combase
    initialize = winapi(combase, "RoInitialize", w.LONG, c_int)
    uninitialize = winapi(combase, "RoUninitialize", None)
    activate = winapi(combase, "RoGetActivationFactory", w.LONG, c_void_p, POINTER(GUID), POINTER(c_void_p))
    create_string = winapi(combase, "WindowsCreateString", w.LONG, w.LPCWSTR, w.UINT, POINTER(c_void_p))
    delete_string = winapi(combase, "WindowsDeleteString", w.LONG, c_void_p)
    string_buffer = winapi(combase, "WindowsGetStringRawBuffer", c_void_p, c_void_p, POINTER(w.UINT))
    manager_iid = GUID.from_buffer_copy(UUID("2050c4ee-11a0-57de-aed7-c97c70338245").bytes_le)
    async_iid = GUID.from_buffer_copy(UUID("00000036-0000-0000-c000-000000000046").bytes_le)

    check(initialize(1))  # RO_INIT_MULTITHREADED.
    with ExitStack() as cleanup:
        cleanup.callback(uninitialize)

        def own(obj):
            if obj:
                cleanup.callback(method(obj, 2, w.ULONG), obj)  # IUnknown::Release.
            return obj

        def get_pointer(obj, slot):
            pointer = c_void_p()
            check(method(obj, slot, w.LONG, POINTER(c_void_p))(obj, byref(pointer)))
            return pointer

        def wait_for(obj, slot):
            operation = own(get_pointer(obj, slot))
            if not operation:
                return operation
            info = c_void_p()
            query = method(operation, 0, w.LONG, POINTER(GUID), POINTER(c_void_p))
            check(query(operation, byref(async_iid), byref(info)))
            own(info)
            get_status = method(info, 7, w.LONG, POINTER(c_int))
            status = c_int()
            deadline = time.monotonic() + 1
            while True:
                check(get_status(info, byref(status)))
                if status.value:
                    return own(get_pointer(operation, 8))  # IAsyncOperation::GetResults.
                if time.monotonic() >= deadline:
                    method(info, 9, w.LONG)(info)  # IAsyncInfo::Cancel.
                    raise TimeoutError("Windows media session timed out.")
                time.sleep(0.01)

        def read_string(obj, slot):
            value = get_pointer(obj, slot)
            cleanup.callback(delete_string, value)
            length = w.UINT()
            buffer = string_buffer(value, byref(length))
            return ctypes.string_at(buffer, length.value * 2).decode("utf-16-le", errors="replace")

        name = "Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager"
        class_name, factory = c_void_p(), c_void_p()
        check(create_string(name, len(name), byref(class_name)))
        cleanup.callback(delete_string, class_name)
        check(activate(class_name, byref(manager_iid), byref(factory)))
        own(factory)
        manager = wait_for(factory, 6)  # RequestAsync.
        if not manager:
            return ""
        session = own(get_pointer(manager, 6))  # GetCurrentSession.
        if not session:
            return ""
        properties = wait_for(session, 7)  # TryGetMediaPropertiesAsync.
        if not properties:
            return ""
        title, artist = read_string(properties, 6), read_string(properties, 9)
        return " — ".join(part for part in (title, artist) if part)


def media_key(key):
    press = winapi(ctypes.windll.user32, "keybd_event", None, w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t)
    press(key, 0, 1, 0)  # Extended key down.
    press(key, 0, 3, 0)  # Extended key up.


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    allowed_ips = frozenset()
    volume_lock = threading.Lock()
    media_key_lock = threading.Lock()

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
        except OSError:
            return False
        return subnet is not None and address in subnet


class Handler(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        pass

    def reply(self, status, body="", page=False):
        data = PAGE if page else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status != 204:
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", ("text/html" if page else "text/plain") + "; charset=utf-8")
        if page:
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'none'; style-src 'nonce-{NONCE}'; script-src 'nonce-{NONCE}'; "
                "connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
            )
        self.end_headers()
        if data:
            self.wfile.write(data)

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
        command = self.path
        if not post and command == "/":
            self.reply(200, page=True)
            return
        if not post and command == "/track":
            try:
                track = current_track()
            except (OSError, AttributeError):
                track = ""
            self.reply(200, track)
        elif post and command in KEYS:
            with self.server.media_key_lock:
                media_key(KEYS[command])
            self.reply(204)
        elif (post and command in STEPS) or (not post and command == "/volume"):
            try:
                with self.server.volume_lock:
                    value = master_volume(STEPS[command] if post else 0)
            except OSError:
                self.reply(503, "Windows audio unavailable.")
            else:
                self.reply(200, str(value))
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


def tray_tooltip(allowed_ips):
    if not allowed_ips:
        return "Media Remote\nNo IPs allowed"
    try:
        subnets = local_subnets()
    except (OSError, ValueError):
        return "Media Remote\nLocal IP unavailable"
    hosts = sorted(host for host, subnet in subnets.items() if any(peer in subnet for peer in allowed_ips))
    lan_hosts = [host for host in hosts if not ipaddress.IPv4Address(host).is_loopback]
    if lan_hosts:
        return "\n".join(["Media Remote"] + [f"http://{host}:{PORT}" for host in lan_hosts[:3]])
    if hosts:
        return f"Media Remote (PC only)\nhttp://{hosts[0]}:{PORT}"
    return "Media Remote\nNo local IP matches the whitelist"


def tray(allowed_ips):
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
    set_timer = winapi(user, "SetTimer", ctypes.c_size_t, w.HWND, ctypes.c_size_t, w.UINT, c_void_p)
    kill_timer = winapi(user, "KillTimer", w.BOOL, w.HWND, ctypes.c_size_t)
    get_message = winapi(user, "GetMessageW", w.BOOL, POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
    dispatch = winapi(user, "DispatchMessageW", ctypes.c_ssize_t, POINTER(w.MSG))
    post = winapi(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    quit_loop = winapi(user, "PostQuitMessage", None, c_int)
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
    timer = 0

    @proc_type
    def on_message(hwnd, message, wp, lp):
        if message == icon.callback and lp == 0x205:  # WM_RBUTTONUP
            point = w.POINT()
            if cursor(byref(point)):
                foreground(hwnd)
                choice = popup(menu, 0x182, point.x, point.y, 0, hwnd, None)
                post(hwnd, 0, 0, 0)  # Let Windows dismiss the popup cleanly.
                if choice == 1:
                    quit_loop(0)
            return 0
        if message == 0x113 and wp == 1:  # WM_TIMER
            tip = tray_tooltip(allowed_ips)
            if tip != icon.tip:
                previous_tip, icon.tip = icon.tip, tip
                if not notify(1, byref(icon)):  # NIM_MODIFY
                    icon.tip = previous_tip
            return 0
        if taskbar_created and message == taskbar_created and icon.window:
            icon.tip = tray_tooltip(allowed_ips)
            notify(0, byref(icon))  # Restore the icon after Explorer restarts.
            return 0
        if message == 0x10:  # WM_CLOSE
            quit_loop(0)
            return 0
        return default(hwnd, message, wp, lp)

    try:
        icon.icon = create_tray_icon(user)
        if not icon.icon:
            raise OSError("Could not create the tray icon.")
        if not append(menu, 0, 1, "Exit"):
            raise OSError("Could not add Exit to the tray menu.")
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
        icon.tip = tray_tooltip(allowed_ips)
        if not notify(0, byref(icon)):  # NIM_ADD
            raise OSError("Could not add the tray icon.")
        if allowed_ips:
            timer = set_timer(window, 1, 5000, None)
        message = w.MSG()
        while True:
            result = get_message(byref(message), None, 0, 0)
            if result == 0:
                break
            if result == -1:
                raise OSError("The tray message loop failed.")
            dispatch(byref(message))
    finally:
        if timer:
            kill_timer(window, 1)
        if window:
            notify(2, byref(icon))  # NIM_DELETE
            destroy(window)
        if icon.icon:
            destroy_icon(icon.icon)
        destroy_menu(menu)


def main():
    if sys.platform != "win32":
        sys.exit("Run this script on Windows.")
    program_path = sys.executable if getattr(sys, "frozen", False) else __file__
    allowed_ips = load_allowed_ips(Path(program_path).with_name("config.json"))
    with Server(("", PORT), Handler) as server:
        server.allowed_ips = allowed_ips
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            tray(allowed_ips)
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
