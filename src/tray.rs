use crate::http::PORT;
use std::{cell::RefCell, net::Ipv4Addr, rc::Rc};
use windows::{
    Win32::{
        Foundation::{ERROR_INSUFFICIENT_BUFFER, HINSTANCE, HWND, LPARAM, LRESULT, POINT, WPARAM},
        NetworkManagement::IpHelper::{
            GetBestInterface, GetIpAddrTable, MIB_IPADDR_DELETED, MIB_IPADDR_DISCONNECTED,
            MIB_IPADDRROW_XP,
        },
        System::LibraryLoader::GetModuleHandleW,
        UI::{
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
const EXIT: usize = 101;
const TIMER: usize = 1;
const CLASS: PCWSTR = w!("LocalMediaRemoteTray");

thread_local! {
    static STATE: RefCell<Option<Rc<Window>>> = const { RefCell::new(None) };
}

fn connection_url(rows: &[MIB_IPADDRROW_XP], preferred: u32) -> Option<String> {
    rows.iter()
        .filter(|row| u32::from(row.wType) & (MIB_IPADDR_DISCONNECTED | MIB_IPADDR_DELETED) == 0)
        .map(|row| (Ipv4Addr::from(row.dwAddr.to_ne_bytes()), row.dwIndex))
        .filter(|(ip, _)| !ip.is_loopback() && !ip.is_unspecified())
        .min_by_key(|&(ip, index)| (ip.is_link_local(), index != preferred, !ip.is_private(), ip))
        .map(|(ip, _)| format!("http://{ip}:{PORT}"))
}

fn local_url() -> Option<String> {
    let mut size = 1024u32;
    for _ in 0..3 {
        let mut buffer = vec![0u32; (size as usize).div_ceil(4)];
        match unsafe { GetIpAddrTable(Some(buffer.as_mut_ptr().cast()), &mut size, false) } {
            0 => {
                let count = buffer[0] as usize;
                if count > size_of_val(&buffer[1..]) / size_of::<MIB_IPADDRROW_XP>() {
                    return None;
                }
                // GetIpAddrTable writes a DWORD count followed by DWORD-aligned rows.
                let rows =
                    unsafe { std::slice::from_raw_parts(buffer.as_ptr().add(1).cast(), count) };
                // Ask Windows which adapter it would use off-link. No packets are sent.
                let mut preferred = 0;
                unsafe { GetBestInterface(u32::from_ne_bytes([192, 0, 2, 1]), &mut preferred) };
                return connection_url(rows, preferred);
            }
            error if error == ERROR_INSUFFICIENT_BUFFER.0 => continue,
            _ => break,
        }
    }
    None
}

pub fn show_error(message: &str) {
    let message: Vec<_> = message.encode_utf16().chain([0]).collect();
    unsafe {
        MessageBoxW(
            None,
            PCWSTR(message.as_ptr()),
            w!("MediaRemote"),
            MB_OK | MB_ICONERROR,
        )
    };
}

struct Menu(HMENU);

impl Menu {
    fn new() -> Result<Self> {
        unsafe {
            let menu = Self(CreatePopupMenu()?);
            AppendMenuW(menu.0, MF_STRING, EXIT, w!("Exit"))?;
            Ok(menu)
        }
    }

    fn show(&self, hwnd: HWND) {
        let mut point = POINT::default();
        unsafe {
            if GetCursorPos(&mut point).is_ok() {
                let _ = SetForegroundWindow(hwnd);
                let _ = TrackPopupMenu(self.0, TPM_RIGHTBUTTON, point.x, point.y, None, hwnd, None);
                let _ = PostMessageW(Some(hwnd), WM_NULL, WPARAM(0), LPARAM(0));
            }
        }
    }
}

impl Drop for Menu {
    fn drop(&mut self) {
        let _ = unsafe { DestroyMenu(self.0) };
    }
}

struct Window {
    hwnd: HWND,
    icon: HICON,
    menu: Menu,
    taskbar_created: u32,
    tip: RefCell<Option<String>>,
}

pub fn run() -> Result<()> {
    unsafe {
        let instance: HINSTANCE = GetModuleHandleW(None)?.into();
        // Load the shared icon from resource 1 in MediaRemote.rc.
        let icon = LoadIconW(Some(instance), PCWSTR(std::ptr::without_provenance(1)))?;
        let menu = Menu::new()?;
        let class = WNDCLASSW {
            lpfnWndProc: Some(window_proc),
            hInstance: instance,
            lpszClassName: CLASS,
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err(Error::from_thread());
        }
        // A hidden top-level window receives tray events and Explorer restart broadcasts.
        let hwnd = CreateWindowExW(
            WINDOW_EX_STYLE::default(),
            CLASS,
            w!("MediaRemote"),
            WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            Some(instance),
            None,
        )?;
        let state = Rc::new(Window {
            hwnd,
            icon,
            menu,
            taskbar_created: RegisterWindowMessageW(w!("TaskbarCreated")),
            tip: RefCell::new(None),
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
        if unsafe { SetTimer(Some(self.hwnd), TIMER, 5000, None) } == 0 {
            return Err(Error::from_thread());
        }
        let mut message = MSG::default();
        loop {
            unsafe {
                match GetMessageW(&mut message, None, 0, 0).0 {
                    -1 => return Err(Error::from_thread()),
                    0 => return Ok(()),
                    _ => DispatchMessageW(&message),
                };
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
            hIcon: self.icon,
            ..Default::default()
        }
    }

    fn update_tray(&self) {
        let tip = local_url().unwrap_or_else(|| "Local IPv4 address unavailable".into());
        if self.tip.borrow().as_ref() == Some(&tip) {
            return;
        }
        let mut icon = self.icon_data();
        for (target, unit) in icon.szTip.iter_mut().take(127).zip(tip.encode_utf16()) {
            *target = unit;
        }
        let action = if self.tip.borrow().is_none() {
            NIM_ADD
        } else {
            NIM_MODIFY
        };
        let updated = unsafe { Shell_NotifyIconW(action, &icon) }.as_bool();
        self.tip.replace(updated.then_some(tip));
    }
}

unsafe extern "system" fn window_proc(hwnd: HWND, message: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let state = STATE.with_borrow(Clone::clone);
    if let Some(state) = state.filter(|state| state.hwnd == hwnd) {
        match message {
            TRAY if lp.0 as u32 == WM_RBUTTONUP => state.menu.show(hwnd),
            WM_COMMAND if wp.0 == EXIT => {
                let _ = unsafe { DestroyWindow(hwnd) };
            }
            WM_TIMER if wp.0 == TIMER => state.update_tray(),
            WM_DESTROY => unsafe {
                let _ = KillTimer(Some(hwnd), TIMER);
                let _ = Shell_NotifyIconW(NIM_DELETE, &state.icon_data());
                PostQuitMessage(0);
            },
            msg if msg == state.taskbar_created && msg != 0 => {
                state.tip.take();
                state.update_tray();
            }
            _ => return unsafe { DefWindowProcW(hwnd, message, wp, lp) },
        }
        return LRESULT(0);
    }
    unsafe { DefWindowProcW(hwnd, message, wp, lp) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tray_menu_only_has_exit() {
        let menu = Menu::new().unwrap();
        unsafe {
            assert_eq!(GetMenuItemCount(Some(menu.0)), 1);
            assert_eq!(GetMenuItemID(menu.0, 0), EXIT as u32);
        }
    }

    #[test]
    fn tooltip_prefers_the_active_route_and_falls_back_to_another_adapter() {
        let row = |index, ip| MIB_IPADDRROW_XP {
            dwIndex: index,
            dwAddr: u32::from_ne_bytes(ip),
            ..Default::default()
        };
        let mut rows = [
            row(1, [127, 0, 0, 1]),
            row(2, [0, 0, 0, 0]),
            row(3, [10, 0, 0, 7]),
            row(4, [192, 168, 1, 21]),
        ];
        assert_eq!(
            connection_url(&rows, 4).as_deref(),
            Some("http://192.168.1.21:8765")
        );
        rows[3].wType = MIB_IPADDR_DISCONNECTED as u16;
        assert_eq!(
            connection_url(&rows, 4).as_deref(),
            Some("http://10.0.0.7:8765")
        );
        assert_eq!(connection_url(&rows[..2], 1), None);
    }
}
