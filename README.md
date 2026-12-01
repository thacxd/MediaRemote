# MediaRemote

**Control media on your Windows PC from your phone’s browser.**

MediaRemote runs in the Windows system tray and serves a remote on your local network. The standalone Windows x64 executable uses native Windows media and audio APIs. It requires Windows 10 version 1809 or later.

## What’s new in v1.2.2

- The portable executable is built in Rust and uses less memory.
- In **Automatic** mode, Play after Pause uses the saved player, even if Windows leaves it out of the media session list. If Windows replaces the session, MediaRemote can resume an unambiguous match for the same track in the same app.

To upgrade, exit MediaRemote from the tray, replace `MediaRemote.exe` with the [latest Windows x64 download](https://github.com/thacxd/MediaRemote/releases/latest/download/MediaRemote.exe), and start it again. Keep `config.json` beside the executable to preserve your allowed IPs.

## Quick start

1. On your Windows PC, [download `MediaRemote.exe` (x64)](https://github.com/thacxd/MediaRemote/releases/latest/download/MediaRemote.exe) and double-click it.
2. Right-click the blue play icon in the Windows system tray and choose **Settings…**.
3. On your iPhone, find its current IP address in **Settings → Wi-Fi → ⓘ** next to your connected network. On the PC, enter that IPv4 address under **Allowed devices** and click **Apply**.
4. With your phone on the same local network, scan the QR code in the Settings window or open the displayed URL in your phone’s browser.

The QR code contains the PC’s local URL. Each phone needs an entry in the allowlist before it can connect. If the PC’s address changes, scan the updated QR code. If your phone’s address changes, update its entry under **Allowed devices**.

## Allowed devices

Settings saves the allowlist in `config.json` next to `MediaRemote.exe` and applies changes immediately. Devices must also be on the same subnet. An empty list blocks every device. Add `127.0.0.1` if you also want to open the remote in a browser on the PC.

Existing `config.json` files use the same format. If you edit the file by hand, restart MediaRemote to load your changes.

```json
{
  "allowed_ips": ["192.168.1.42", "127.0.0.1"]
}
```

## Controls

Track title, artist, album, artwork, and playback progress come from the Windows system media session API, introduced in Windows 10 version 1809. Availability depends on the player. Artwork supports JPEG, PNG, GIF, and WebP up to 2 MiB. The progress bar lets you seek when the player supports it.

| Control | What it does |
| --- | --- |
| **Previous / Next** | Skips tracks in the chosen media player when supported. |
| **Play / Pause** | Toggles playback. |
| **Windows volume** | Shows the current Windows master volume. The **−2 / +2** buttons adjust it by two percentage points. |

In **Automatic**, MediaRemote can use the Windows media keys if the current session cannot handle a playback command. With a source selected, commands stay with that source.

Use **Media source** to choose a session Windows exposes, or choose **Automatic** to follow the current Windows player. The selected session provides Now Playing, artwork, and playback controls. The volume controls adjust the Windows master output.

When you pause from the browser remote, **Resume** targets the session you paused. In **Automatic**, if Windows replaces that session, MediaRemote can resume an unambiguous match for the same track in the same app. If the track has changed or MediaRemote cannot identify the paused player, choose a source to continue.

Right-click the MediaRemote tray icon and choose **Exit** to shut down the remote.

## Troubleshooting

If `127.0.0.1` is in the allowlist, open `http://127.0.0.1:8765` on the PC to check that the remote is running. If your phone can’t connect, check that its current Wi-Fi IPv4 address is in **Allowed devices**, both devices are on the same subnet, and Windows Firewall allows `MediaRemote.exe` on your private network. If your PC has multiple network adapters, choose the URL in **Settings…** for the network that your phone uses.

## Build the Windows executable

On Windows x64, install stable Rust and the **Desktop development with C++** workload from Visual Studio Build Tools. With the default x64 MSVC Rust toolchain, run:

```powershell
cargo build --release --locked --target x86_64-pc-windows-msvc
```

The portable executable is `target/x86_64-pc-windows-msvc/release/MediaRemote.exe`. The app uses Rust for the server, media integration, and native tray and Settings window. The embedded browser remote uses HTML, CSS, and JavaScript.

## Verify the build

```powershell
cargo fmt --check
cargo clippy --locked --all-targets --target x86_64-pc-windows-msvc -- -D warnings
cargo test --locked --target x86_64-pc-windows-msvc
./.github/smoke.ps1 -Executable ./target/x86_64-pc-windows-msvc/release/MediaRemote.exe
```

The smoke check starts its own copy of the app on port `8765` and drives its Windows Settings window. Exit any running instance before starting the check.
