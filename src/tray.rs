use crate::config::{self, Shared};
use qrcode::{Color, QrCode};
use std::{
    cell::{Cell, OnceCell, RefCell},
    path::PathBuf,
    ptr::copy_nonoverlapping,
    rc::Rc,
};
use windows::{
    Win32::{
        Foundation::{GlobalFree, HANDLE, HINSTANCE, HWND, LPARAM, LRESULT, POINT, RECT, WPARAM},
        Graphics::Gdi::*,
        System::{
            DataExchange::{CloseClipboard, EmptyClipboard, OpenClipboard, SetClipboardData},
            LibraryLoader::GetModuleHandleW,
            Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalUnlock},
            Ole::CF_UNICODETEXT,
        },
        UI::{
            Controls::EM_SETLIMITTEXT,
            HiDpi::*,
            Input::KeyboardAndMouse::{EnableWindow, SetFocus},
            Shell::{
                NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NIM_MODIFY, NOTIFYICONDATAW,
                Shell_NotifyIconW,
            },
            WindowsAndMessaging::*,
        },
    },
    core::{Error, PCWSTR, Result, w},
};

const TRAY: u32 = WM_APP + 1;
const SETTINGS: u16 = 100;
const EXIT: u16 = 101;
const ADDRESS: u16 = 102;
const COPY: u16 = 103;
const APPLY: u16 = 104;
const EDITOR: u16 = 105;
const TIMER: usize = 1;
const WIDTH: i32 = 420;
const HEIGHT: i32 = 500;
const SETTINGS_STYLE: WINDOW_STYLE = WINDOW_STYLE(WS_OVERLAPPEDWINDOW.0 & !WS_MAXIMIZEBOX.0);
const WINDOW_EX: WINDOW_EX_STYLE = WS_EX_CONTROLPARENT;
const CLASS: PCWSTR = w!("LocalMediaRemoteTray");
const SS_CENTER: u32 = 0x0001;
const SS_ETCHEDHORZ: u32 = 0x0010;

thread_local! {
    static STATE: RefCell<Option<Rc<Window>>> = const { RefCell::new(None) };
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

fn scaled(dpi: u32, length: i32) -> i32 {
    (length * dpi.max(96) as i32 + 48) / 96
}

fn window_size(dpi: u32, width: i32, height: i32) -> (i32, i32) {
    let mut bounds = RECT {
        right: scaled(dpi, width),
        bottom: scaled(dpi, height),
        ..Default::default()
    };
    // The rectangle is initialized with the requested client size.
    let _ = unsafe { AdjustWindowRectExForDpi(&mut bounds, SETTINGS_STYLE, false, WINDOW_EX, dpi) };
    (bounds.right - bounds.left, bounds.bottom - bounds.top)
}

pub fn show_error(message: &str) {
    let message = wide(message);
    unsafe {
        MessageBoxW(
            None,
            PCWSTR(message.as_ptr()),
            w!("MediaRemote"),
            MB_OK | MB_ICONERROR,
        )
    };
}

struct Icon(HICON);

impl Drop for Icon {
    fn drop(&mut self) {
        let _ = unsafe { DestroyIcon(self.0) };
    }
}

struct Menu(HMENU);

impl Drop for Menu {
    fn drop(&mut self) {
        let _ = unsafe { DestroyMenu(self.0) };
    }
}

struct Font(HFONT);

impl Drop for Font {
    fn drop(&mut self) {
        let _ = unsafe { DeleteObject(self.0.into()) };
    }
}

struct Qr {
    width: usize,
    colors: Vec<Color>,
}

struct Window {
    hwnd: HWND,
    instance: HINSTANCE,
    access: Shared,
    path: PathBuf,
    icon: Icon,
    menu: Menu,
    taskbar_created: u32,
    tray_added: Cell<bool>,
    tip: RefCell<String>,
    controls: OnceCell<Controls>,
    urls: RefCell<Vec<String>>,
    qr: RefCell<Option<Qr>>,
    font: RefCell<Option<Font>>,
    dpi: Cell<u32>,
}

#[derive(Clone, Copy)]
struct Controls {
    address_label: HWND,
    address: HWND,
    copy: HWND,
    connection: HWND,
    status: HWND,
    separator: HWND,
    allowed_label: HWND,
    editor: HWND,
    apply: HWND,
    close: HWND,
}

pub fn run(access: Shared, path: PathBuf) -> Result<()> {
    // The window and its resources are owned exclusively by this UI thread.
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let instance: HINSTANCE = GetModuleHandleW(None)?.into();
        let icon = Icon(CreateIconFromResourceEx(
            &include_bytes!("../assets/MediaRemote.ico")[22..],
            true,
            0x0003_0000,
            0,
            0,
            IMAGE_FLAGS(0),
        )?);
        let menu = Menu(CreatePopupMenu()?);
        AppendMenuW(menu.0, MF_STRING, usize::from(SETTINGS), w!("Settings…"))?;
        AppendMenuW(menu.0, MF_STRING, usize::from(EXIT), w!("Exit"))?;
        let class = WNDCLASSW {
            lpfnWndProc: Some(window_proc),
            hInstance: instance,
            hCursor: LoadCursorW(None, IDC_ARROW)?,
            hIcon: icon.0,
            hbrBackground: GetSysColorBrush(COLOR_BTNFACE),
            lpszClassName: CLASS,
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err(Error::from_thread());
        }
        let dpi = GetDpiForSystem().max(96);
        let (width, height) = window_size(dpi, WIDTH, HEIGHT);
        let hwnd = CreateWindowExW(
            WINDOW_EX,
            CLASS,
            w!("MediaRemote Settings"),
            SETTINGS_STYLE,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            width,
            height,
            None,
            None,
            Some(instance),
            None,
        )?;
        let state = Rc::new(Window {
            hwnd,
            instance,
            access,
            path,
            icon,
            menu,
            taskbar_created: RegisterWindowMessageW(w!("TaskbarCreated")),
            tray_added: Cell::new(false),
            tip: RefCell::new(String::new()),
            controls: OnceCell::new(),
            urls: RefCell::new(Vec::new()),
            qr: RefCell::new(None),
            font: RefCell::new(None),
            dpi: Cell::new(GetDpiForWindow(hwnd).max(96)),
        });
        STATE.with_borrow_mut(|current| *current = Some(state.clone()));
        let result = state.message_loop();
        if IsWindow(Some(hwnd)).as_bool() {
            let _ = DestroyWindow(hwnd);
        }
        STATE.with_borrow_mut(|current| *current = None);
        result
    }
}

impl Window {
    fn message_loop(&self) -> Result<()> {
        self.update_tray();
        // A single timer refreshes the network addresses used by both the UI and the listener.
        if unsafe { SetTimer(Some(self.hwnd), TIMER, 5000, None) } == 0 {
            return Err(Error::from_thread());
        }
        let mut message = MSG::default();
        loop {
            // This loop stays on the HWND's creating thread.
            unsafe {
                match GetMessageW(&mut message, None, 0, 0).0 {
                    -1 => return Err(Error::from_thread()),
                    0 => return Ok(()),
                    _ => {}
                }
                if !IsWindowVisible(self.hwnd).as_bool()
                    || !IsDialogMessageW(self.hwnd, &message).as_bool()
                {
                    let _ = TranslateMessage(&message);
                    DispatchMessageW(&message);
                }
            }
        }
    }

    fn icon_data(&self) -> NOTIFYICONDATAW {
        NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: self.hwnd,
            uID: 1,
            uFlags: NIF_ICON | NIF_MESSAGE | NIF_TIP,
            uCallbackMessage: TRAY,
            hIcon: self.icon.0,
            ..Default::default()
        }
    }

    fn update_tray(&self) {
        let add = !self.tray_added.get();
        let tip = self.access.read().unwrap().tooltip();
        if !add && self.tip.borrow().as_str() == tip {
            return;
        }
        let mut icon = self.icon_data();
        for (target, unit) in icon.szTip.iter_mut().take(127).zip(tip.encode_utf16()) {
            *target = unit;
        }
        // Shell_NotifyIconW copies the notification data before returning.
        let updated =
            unsafe { Shell_NotifyIconW(if add { NIM_ADD } else { NIM_MODIFY }, &icon) }.as_bool();
        self.tray_added.set(updated);
        if updated {
            *self.tip.borrow_mut() = tip;
        }
    }

    fn refresh_network(&self) {
        let subnets = config::local_subnets().unwrap_or_default();
        self.access.write().unwrap().subnets = subnets;
        self.update_tray();
        if self.controls.get().is_some() && unsafe { IsWindowVisible(self.hwnd) }.as_bool() {
            self.update_urls(false);
        }
    }

    fn open(&self) -> Result<()> {
        if self.controls.get().is_none() {
            self.controls.set(Controls::create(self)?).ok();
            self.update_font();
        }
        let controls = *self.controls.get().expect("settings controls");
        if !unsafe { IsWindowVisible(self.hwnd) }.as_bool() {
            self.refresh_network();
            let allowed = self
                .access
                .read()
                .unwrap()
                .allowed
                .iter()
                .map(ToString::to_string)
                .collect::<Vec<_>>()
                .join("\r\n");
            set_text(controls.editor, &allowed);
            set_text(controls.status, "");
            self.update_urls(true);
            self.layout();
        }
        unsafe {
            let _ = ShowWindow(self.hwnd, SW_RESTORE);
            if !IsWindowVisible(self.hwnd).as_bool() {
                let _ = SetWindowPos(
                    self.hwnd,
                    None,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_SHOWWINDOW,
                );
            }
            let _ = SetForegroundWindow(self.hwnd);
            let _ = SetFocus(Some(controls.editor));
        }
        Ok(())
    }

    fn update_font(&self) {
        let Some(controls) = self.controls.get() else {
            return;
        };
        let mut font = LOGFONTW {
            lfHeight: -scaled(self.dpi.get(), 15),
            ..Default::default()
        };
        for (target, source) in font.lfFaceName.iter_mut().zip("Segoe UI".encode_utf16()) {
            *target = source;
        }
        let handle = unsafe { CreateFontIndirectW(&font) };
        if handle.is_invalid() {
            return;
        }
        for control in [
            controls.address_label,
            controls.address,
            controls.copy,
            controls.connection,
            controls.status,
            controls.separator,
            controls.allowed_label,
            controls.editor,
            controls.apply,
            controls.close,
        ] {
            send(control, WM_SETFONT, handle.0 as usize, 1);
        }
        self.font.replace(Some(Font(handle)));
    }

    fn current_url(&self) -> Option<String> {
        let controls = self.controls.get()?;
        let index = send(controls.address, CB_GETCURSEL, 0, 0) as usize;
        self.urls.borrow().get(index).cloned()
    }

    fn update_urls(&self, select_first: bool) {
        let Some(controls) = self.controls.get() else {
            return;
        };
        let current = self.current_url();
        let urls = {
            let access = self.access.read().unwrap();
            let lan = access.urls(false);
            if lan.is_empty() && access.allowed.iter().any(|ip| ip.is_loopback()) {
                access.urls(true)
            } else {
                lan
            }
        };
        let changed = *self.urls.borrow() != urls;
        if !changed && !select_first {
            return;
        }
        if changed {
            send(controls.address, CB_RESETCONTENT, 0, 0);
            for url in &urls {
                let url = wide(url);
                send(controls.address, CB_ADDSTRING, 0, url.as_ptr() as isize);
            }
            *self.urls.borrow_mut() = urls;
        }
        let urls = self.urls.borrow();
        let selection = if select_first {
            0
        } else {
            current
                .and_then(|url| urls.iter().position(|item| *item == url))
                .unwrap_or(0)
        };
        let enabled = !urls.is_empty();
        drop(urls);
        send(
            controls.address,
            CB_SETCURSEL,
            if enabled { selection } else { usize::MAX },
            0,
        );
        unsafe {
            let _ = EnableWindow(controls.address, enabled);
            let _ = EnableWindow(controls.copy, enabled);
        }
        self.update_qr();
    }

    fn update_qr(&self) {
        let Some(controls) = self.controls.get() else {
            return;
        };
        let url = self.current_url();
        let qr = url
            .as_deref()
            .and_then(|url| QrCode::new(url.as_bytes()).ok())
            .map(|code| Qr {
                width: code.width(),
                colors: code.into_colors(),
            });
        *self.qr.borrow_mut() = qr;
        let label = match url.as_deref() {
            None => "No local network address is available.",
            Some(url) if url.starts_with("http://127.") => "Open this URL in a browser on this PC.",
            Some(_) => "Scan on the same network after adding your phone’s Wi-Fi IP below.",
        };
        set_text(controls.connection, label);
        self.layout();
    }

    fn layout(&self) {
        let Some(controls) = self.controls.get() else {
            return;
        };
        let mut rect = RECT::default();
        if unsafe { GetClientRect(self.hwnd, &mut rect) }.is_err() {
            return;
        }
        let px = |value| scaled(self.dpi.get(), value);
        let left = px(16);
        let width = (rect.right - 2 * left).max(0);
        let buttons = rect.bottom - px(16 + 30);
        let connection = if self.qr.borrow().is_some() { 278 } else { 107 };
        let editor_top = px(connection + 89);
        let position = |handle, left, top, width, height| {
            let _ = unsafe { MoveWindow(handle, left, top, width, height, true) };
        };
        position(controls.address_label, left, px(14), width, px(20));
        position(controls.address, left, px(36), width, px(220));
        position(controls.copy, left, px(67), px(94), px(28));
        position(controls.connection, left, px(connection), width, px(40));
        position(controls.status, left, px(connection + 40), width, px(20));
        position(controls.separator, left, px(connection + 62), width, px(2));
        position(
            controls.allowed_label,
            left,
            px(connection + 68),
            width,
            px(20),
        );
        position(
            controls.editor,
            left,
            editor_top,
            width,
            (buttons - px(9) - editor_top).max(0),
        );
        position(
            controls.apply,
            rect.right - left - px(166),
            buttons,
            px(78),
            px(30),
        );
        position(
            controls.close,
            rect.right - left - px(78),
            buttons,
            px(78),
            px(30),
        );
        let _ = unsafe { InvalidateRect(Some(self.hwnd), None, true) };
    }

    fn paint(&self) {
        // BeginPaint and EndPaint are paired even when there is no QR code to draw.
        unsafe {
            let mut paint = PAINTSTRUCT::default();
            let dc = BeginPaint(self.hwnd, &mut paint);
            if let Some(qr) = &*self.qr.borrow() {
                let mut client = RECT::default();
                let _ = GetClientRect(self.hwnd, &mut client);
                let step = (scaled(self.dpi.get(), 166) / (qr.width as i32 + 8)).max(1);
                let size = (qr.width as i32 + 8) * step;
                let left = (client.right - size) / 2;
                let top = scaled(self.dpi.get(), 104) + (scaled(self.dpi.get(), 166) - size) / 2;
                let white = HBRUSH(GetStockObject(WHITE_BRUSH).0);
                let black = HBRUSH(GetStockObject(BLACK_BRUSH).0);
                FillRect(
                    dc,
                    &RECT {
                        left,
                        top,
                        right: left + size,
                        bottom: top + size,
                    },
                    white,
                );
                for (index, color) in qr.colors.iter().enumerate() {
                    if *color == Color::Dark {
                        let left = left + (4 + (index % qr.width) as i32) * step;
                        let top = top + (4 + (index / qr.width) as i32) * step;
                        FillRect(
                            dc,
                            &RECT {
                                left,
                                top,
                                right: left + step,
                                bottom: top + step,
                            },
                            black,
                        );
                    }
                }
            }
            let _ = EndPaint(self.hwnd, &paint);
        }
    }

    fn copy(&self) {
        let Some(url) = self.current_url() else {
            return;
        };
        let Some(controls) = self.controls.get() else {
            return;
        };
        match clipboard(self.hwnd, &url) {
            Ok(()) => set_text(controls.status, "Copied URL."),
            Err(error) => self.error("Could not copy the URL", &error.to_string()),
        }
    }

    fn apply(&self) {
        let Some(controls) = self.controls.get() else {
            return;
        };
        let length = unsafe { GetWindowTextLengthW(controls.editor) };
        let mut buffer = vec![0; length.max(0) as usize + 1];
        let length = unsafe { GetWindowTextW(controls.editor, &mut buffer) }.max(0) as usize;
        match config::save(&self.path, &String::from_utf16_lossy(&buffer[..length])) {
            Ok(allowed) => {
                self.access.write().unwrap().allowed = allowed;
                self.update_tray();
                self.update_urls(true);
                set_text(controls.status, "Allowed IP addresses saved.");
            }
            Err(error) => self.error("Could not save settings", &error.to_string()),
        }
    }

    fn error(&self, title: &str, message: &str) {
        let title = wide(title);
        let message = wide(message);
        unsafe {
            MessageBoxW(
                Some(self.hwnd),
                PCWSTR(message.as_ptr()),
                PCWSTR(title.as_ptr()),
                MB_OK | MB_ICONERROR,
            )
        };
    }

    fn menu(&self) {
        let mut point = POINT::default();
        unsafe {
            if GetCursorPos(&mut point).is_ok() {
                let _ = SetForegroundWindow(self.hwnd);
                let selection = TrackPopupMenu(
                    self.menu.0,
                    TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY,
                    point.x,
                    point.y,
                    None,
                    self.hwnd,
                    None,
                )
                .0 as usize;
                let _ = PostMessageW(Some(self.hwnd), WM_NULL, WPARAM(0), LPARAM(0));
                if selection != 0 {
                    let _ = PostMessageW(Some(self.hwnd), WM_COMMAND, WPARAM(selection), LPARAM(0));
                }
            }
        }
    }
}

fn set_text(handle: HWND, text: &str) {
    let text = wide(text);
    let _ = unsafe { SetWindowTextW(handle, PCWSTR(text.as_ptr())) };
}

fn send(handle: HWND, message: u32, wparam: usize, lparam: isize) -> isize {
    unsafe { SendMessageW(handle, message, Some(WPARAM(wparam)), Some(LPARAM(lparam))).0 }
}

impl Controls {
    fn create(window: &Window) -> Result<Self> {
        let child = |class, text, style: u32, ex, id| {
            // Each child is owned by the settings window and shares its message thread.
            unsafe {
                CreateWindowExW(
                    ex,
                    class,
                    text,
                    WS_CHILD | WS_VISIBLE | WINDOW_STYLE(style),
                    0,
                    0,
                    0,
                    0,
                    Some(window.hwnd),
                    Some(HMENU(id as usize as _)),
                    Some(window.instance),
                    None,
                )
            }
        };
        let normal = WINDOW_EX_STYLE(0);
        let tab = WS_TABSTOP.0;
        let button = |text, id| child(w!("BUTTON"), text, tab | BS_PUSHBUTTON as u32, normal, id);
        let label = |text, style| child(w!("STATIC"), text, style, normal, 0);
        let controls = Self {
            address_label: label(w!("PC address"), 0)?,
            address: child(
                w!("COMBOBOX"),
                w!(""),
                tab | WS_VSCROLL.0 | CBS_DROPDOWNLIST as u32,
                normal,
                ADDRESS,
            )?,
            copy: button(w!("Copy URL"), COPY)?,
            connection: label(w!(""), SS_CENTER)?,
            status: label(w!(""), SS_CENTER)?,
            separator: label(w!(""), SS_ETCHEDHORZ)?,
            allowed_label: label(w!("Allowed devices · one Wi-Fi IPv4 address per line"), 0)?,
            editor: child(
                w!("EDIT"),
                w!(""),
                tab | WS_VSCROLL.0
                    | WS_HSCROLL.0
                    | (ES_MULTILINE | ES_AUTOVSCROLL | ES_AUTOHSCROLL | ES_WANTRETURN) as u32,
                WS_EX_CLIENTEDGE,
                EDITOR,
            )?,
            apply: button(w!("Apply"), APPLY)?,
            close: button(w!("Close"), IDCANCEL.0 as u16)?,
        };
        send(controls.editor, EM_SETLIMITTEXT, 65_535, 0);
        Ok(controls)
    }
}

fn clipboard(window: HWND, text: &str) -> Result<()> {
    let text = wide(text);
    // Moveable global memory becomes the clipboard's property on success.
    unsafe {
        OpenClipboard(Some(window))?;
        let result = (|| {
            let memory = GlobalAlloc(GMEM_MOVEABLE, text.len() * size_of::<u16>())?;
            let transferred = (|| {
                let target = GlobalLock(memory).cast::<u16>();
                if target.is_null() {
                    return Err(Error::from_thread());
                }
                copy_nonoverlapping(text.as_ptr(), target, text.len());
                let _ = GlobalUnlock(memory);
                EmptyClipboard()?;
                SetClipboardData(u32::from(CF_UNICODETEXT.0), Some(HANDLE(memory.0)))?;
                Ok(())
            })();
            if transferred.is_err() {
                let _ = GlobalFree(Some(memory));
            }
            transferred
        })();
        let _ = CloseClipboard();
        result
    }
}

unsafe extern "system" fn window_proc(hwnd: HWND, message: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let state = STATE.with_borrow(Clone::clone);
    if let Some(state) = state.filter(|state| state.hwnd == hwnd) {
        match message {
            TRAY if lp.0 as u32 == WM_RBUTTONUP => state.menu(),
            TRAY if lp.0 as u32 == WM_LBUTTONDBLCLK => {
                if let Err(error) = state.open() {
                    state.error("Could not open settings", &error.to_string());
                }
            }
            WM_COMMAND => {
                let id = wp.0 as u16;
                let event = (wp.0 >> 16) as u32;
                match id {
                    SETTINGS => {
                        if let Err(error) = state.open() {
                            state.error("Could not open settings", &error.to_string());
                        }
                    }
                    EXIT => {
                        let _ = unsafe { DestroyWindow(hwnd) };
                    }
                    ADDRESS if event == CBN_SELCHANGE => state.update_qr(),
                    COPY => state.copy(),
                    APPLY => state.apply(),
                    id if id == IDCANCEL.0 as u16 => {
                        let _ = unsafe { ShowWindow(hwnd, SW_HIDE) };
                    }
                    _ => {}
                }
            }
            WM_CLOSE => {
                let _ = unsafe { ShowWindow(hwnd, SW_HIDE) };
            }
            WM_SIZE => state.layout(),
            WM_PAINT => state.paint(),
            WM_TIMER if wp.0 == TIMER => state.refresh_network(),
            WM_GETMINMAXINFO => {
                // Windows supplies a writable MINMAXINFO for the duration of this message.
                let info = unsafe { &mut *(lp.0 as *mut MINMAXINFO) };
                let (x, y) = window_size(state.dpi.get(), WIDTH, HEIGHT);
                info.ptMinTrackSize = POINT { x, y };
            }
            WM_DPICHANGED => {
                state.dpi.set(wp.0 as u16 as u32);
                // Windows supplies the recommended RECT for the new monitor DPI.
                let rect = unsafe { &*(lp.0 as *const RECT) };
                unsafe {
                    let _ = SetWindowPos(
                        hwnd,
                        None,
                        rect.left,
                        rect.top,
                        rect.right - rect.left,
                        rect.bottom - rect.top,
                        SWP_NOZORDER | SWP_NOACTIVATE,
                    );
                }
                state.update_font();
                state.layout();
            }
            WM_DESTROY => unsafe {
                let _ = KillTimer(Some(hwnd), TIMER);
                let _ = Shell_NotifyIconW(NIM_DELETE, &state.icon_data());
                PostQuitMessage(0);
            },
            msg if msg == state.taskbar_created && msg != 0 => {
                state.tray_added.set(false);
                state.update_tray();
            }
            _ => return unsafe { DefWindowProcW(hwnd, message, wp, lp) },
        }
        return LRESULT(0);
    }
    unsafe { DefWindowProcW(hwnd, message, wp, lp) }
}
