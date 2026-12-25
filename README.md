# MediaRemote

**Control media on your Windows PC from your phone’s browser.**

MediaRemote runs in the Windows system tray and serves a remote on your local network. The standalone Windows x64 executable uses native Windows media and audio APIs. It requires Windows 10 version 1809 or later.

**Use MediaRemote on a trusted network.** Anyone who can reach the PC on TCP port `8765` can see what’s playing, control playback, and change the Windows volume. Keep the port closed to the internet.

## Quick start

1. On your Windows PC, [download `MediaRemote.exe` (x64)](https://github.com/thacxd/MediaRemote/releases/latest/download/MediaRemote.exe) and double-click it.
2. Hover over the blue play icon in the Windows system tray. The tooltip shows the PC’s address, for example `http://192.168.1.21:8765`.
3. Connect your phone to the same network and open that URL in its browser.

If the PC’s address changes, hover over the icon again to see the new URL. To stop the remote, right-click the icon and choose **Exit**.

## Upgrading to v1.3.0

Exit MediaRemote, replace `MediaRemote.exe`, and start it again. The app no longer checks device IPs or subnets. It ignores any old `config.json` file, which you can delete. The tray tooltip replaces the Settings window and QR code.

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

## Troubleshooting

Open `http://127.0.0.1:8765` on the PC to check that the remote is running. If your phone can’t connect, check that Windows Firewall allows `MediaRemote.exe` on your private network. If you use a VPN or have multiple network adapters, run `ipconfig` on the PC and try the IPv4 address of the Wi-Fi or Ethernet adapter that shares your phone’s network, keeping `:8765` at the end.

## Build the Windows executable

On Windows x64, install stable Rust and the **Desktop development with C++** workload from Visual Studio Build Tools. Run this command with the default x64 MSVC Rust toolchain.

```powershell
cargo build --release --locked --target x86_64-pc-windows-msvc
```

The portable executable is `target/x86_64-pc-windows-msvc/release/MediaRemote.exe`. The app uses Rust for the server, media integration, and system tray icon. The embedded browser remote uses HTML, CSS, and JavaScript.

## Verify the build

```powershell
cargo fmt --check
cargo clippy --locked --all-targets --target x86_64-pc-windows-msvc -- -D warnings
cargo test --locked --target x86_64-pc-windows-msvc
./.github/smoke.ps1 -Executable ./target/x86_64-pc-windows-msvc/release/MediaRemote.exe
```

Exit any running instance before the smoke check. It starts the packaged app on port `8765` without a config file, tests the remote and tray behavior, and checks that Exit shuts down the app.
