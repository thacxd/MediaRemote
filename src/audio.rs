use serde::Serialize;
use std::{cell::RefCell, ptr::null};
use windows::{
    Win32::{
        Media::Audio::{
            Endpoints::IAudioEndpointVolume, IMMDeviceEnumerator, MMDeviceEnumerator, eMultimedia,
            eRender,
        },
        System::Com::{CLSCTX_ALL, CLSCTX_INPROC_SERVER, CoCreateInstance},
    },
    core::Result,
};

thread_local! {
    static ENUMERATOR: RefCell<Option<IMMDeviceEnumerator>> = const { RefCell::new(None) };
}

#[derive(Clone, Copy)]
pub enum Command {
    Read,
    Adjust(i8),
    Set(u8),
    Mute,
}

#[derive(Serialize)]
pub struct Audio {
    pub volume: u8,
    pub muted: bool,
}

pub fn state(command: Command) -> Result<Audio> {
    ENUMERATOR.with_borrow_mut(|enumerator| {
        let result = read_or_change(enumerator, command);
        if result.is_err() {
            *enumerator = None;
        }
        result
    })
}

fn read_or_change(cached: &mut Option<IMMDeviceEnumerator>, command: Command) -> Result<Audio> {
    // The blocking pool enters the Windows MTA before running any audio work.
    unsafe {
        if cached.is_none() {
            *cached = Some(CoCreateInstance(
                &MMDeviceEnumerator,
                None,
                CLSCTX_INPROC_SERVER,
            )?);
        }
        let enumerator = cached.as_ref().expect("enumerator initialized");
        let device = enumerator.GetDefaultAudioEndpoint(eRender, eMultimedia)?;
        let endpoint: IAudioEndpointVolume = device.Activate(CLSCTX_ALL, None)?;
        let level = |scalar: f32| (f64::from(scalar) * 100.0).round_ties_even() as u8;
        let new_level = match command {
            Command::Adjust(step) => {
                let current = i16::from(level(endpoint.GetMasterVolumeLevelScalar()?));
                Some((current + i16::from(step)).clamp(0, 100) as u8)
            }
            Command::Set(value) => Some(value),
            Command::Read | Command::Mute => None,
        };
        if let Some(value) = new_level {
            endpoint.SetMasterVolumeLevelScalar(f32::from(value) / 100.0, null())?;
        }
        if matches!(command, Command::Mute) {
            endpoint.SetMute(!endpoint.GetMute()?.as_bool(), null())?;
        }
        Ok(Audio {
            volume: level(endpoint.GetMasterVolumeLevelScalar()?),
            muted: endpoint.GetMute()?.as_bool(),
        })
    }
}

pub fn release() {
    ENUMERATOR.with_borrow_mut(|enumerator| *enumerator = None);
}
