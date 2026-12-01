#![windows_subsystem = "windows"]

mod audio;
mod catalog;
mod config;
mod http;
mod media;
mod tray;

use std::{
    io,
    sync::{Arc, RwLock},
    time::Duration,
};
use windows::Win32::System::WinRT::{RO_INIT_MULTITHREADED, RoInitialize, RoUninitialize};

fn random_id() -> io::Result<String> {
    let mut bytes = [0; 16];
    getrandom::fill(&mut bytes).map_err(|error| io::Error::other(error.to_string()))?;
    Ok(hex(&bytes))
}

fn hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut output = String::with_capacity(bytes.len() * 2);
    for &byte in bytes {
        output.push(char::from(HEX[usize::from(byte >> 4)]));
        output.push(char::from(HEX[usize::from(byte & 15)]));
    }
    output
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let path = std::env::current_exe()?.with_file_name("config.json");
    let allowed = config::load(&path)?;
    let access = Arc::new(RwLock::new(config::Access {
        allowed,
        subnets: config::local_subnets().unwrap_or_default(),
    }));
    let nonce = random_id()?;
    let listener = http::bind().map_err(|error| {
        io::Error::other(format!(
            "Could not listen on port {}: {error}",
            config::PORT
        ))
    })?;
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .max_blocking_threads(4)
        .enable_all()
        // All network and Core Audio workers enter the same Windows MTA.
        .on_thread_start(|| unsafe {
            RoInitialize(RO_INIT_MULTITHREADED)
                .expect("initialize a new worker's Windows apartment");
        })
        .on_thread_stop(|| unsafe {
            audio::release();
            RoUninitialize();
        })
        .build()?;
    let listener = {
        let _runtime = runtime.enter();
        tokio::net::TcpListener::from_std(listener)?
    };
    let server = runtime.spawn(http::serve(listener, access.clone(), nonce));
    let result = tray::run(access, path);
    server.abort();
    runtime.shutdown_timeout(Duration::from_secs(2));
    Ok(result?)
}

fn main() -> std::process::ExitCode {
    match run() {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(error) => {
            tray::show_error(&error.to_string());
            std::process::ExitCode::FAILURE
        }
    }
}
