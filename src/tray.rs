use std::{cell::RefCell, rc::Rc};
use windows::{
    Win32::{
        Foundation::{HINSTANCE, HWND, LPARAM, LRESULT, POINT, WPARAM},
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Shell::{
                NIF_ICON, NIF_MESSAGE, NIM_ADD, NIM_DELETE, NOTIFYICONDATAW, Shell_NotifyIconW,
            },
            WindowsAndMessaging::*,
        },
    },
    core::{Error, PCWSTR, Result, w},
};

const TRAY: u32 = WM_APP + 1;
const EXIT: usize = 101;
const CLASS: PCWSTR = w!("LocalMediaRemoteTray");

thread_local! {
    static STATE: RefCell<Option<Rc<Window>>> = const { RefCell::new(None) };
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
    icon: NOTIFYICONDATAW,
    menu: Menu,
    taskbar_created: u32,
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
            icon: NOTIFYICONDATAW {
                cbSize: size_of::<NOTIFYICONDATAW>() as u32,
                hWnd: hwnd,
                uID: 1,
                uFlags: NIF_ICON | NIF_MESSAGE,
                uCallbackMessage: TRAY,
                hIcon: icon,
                ..Default::default()
            },
            menu,
            taskbar_created: RegisterWindowMessageW(w!("TaskbarCreated")),
        });
        STATE.with_borrow_mut(|current| *current = Some(state.clone()));
        let _ = Shell_NotifyIconW(NIM_ADD, &state.icon);
        let result = message_loop();
        if IsWindow(Some(hwnd)).as_bool() {
            let _ = DestroyWindow(hwnd);
        }
        STATE.with_borrow_mut(|current| *current = None);
        result
    }
}

fn message_loop() -> Result<()> {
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

unsafe extern "system" fn window_proc(hwnd: HWND, message: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let state = STATE.with_borrow(Clone::clone);
    if let Some(state) = state.filter(|state| state.icon.hWnd == hwnd) {
        match message {
            TRAY if lp.0 as u32 == WM_RBUTTONUP => state.menu.show(hwnd),
            WM_COMMAND if wp.0 == EXIT => {
                let _ = unsafe { DestroyWindow(hwnd) };
            }
            WM_DESTROY => unsafe {
                let _ = Shell_NotifyIconW(NIM_DELETE, &state.icon);
                PostQuitMessage(0);
            },
            msg if msg == state.taskbar_created && msg != 0 => unsafe {
                let _ = Shell_NotifyIconW(NIM_ADD, &state.icon);
            },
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
}
