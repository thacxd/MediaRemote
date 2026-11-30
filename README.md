# MediaRemote

**Control media on your Windows PC from your phone’s browser.**

MediaRemote runs in the Windows system tray and serves a small remote on your local network. It uses Python’s standard library, so there are no packages to install.

## Quick start

1. On your Windows PC, [download `MediaRemote.exe` (x64)](https://github.com/thacxd/MediaRemote/releases/latest), or download [`media_remote_tray.pyw`](./media_remote_tray.pyw) to run with Python 3.
2. Create `config.json` beside the executable or script and add your phone's Wi-Fi IPv4 address as shown below.
3. Double-click the executable or script. The Media Remote icon appears in the system tray.
4. Hover over the blue play icon in the Windows system tray to see the PC’s connection URL.
5. On a phone connected to the same local network, open the URL shown, such as `http://192.168.1.23:8765`.

## IP whitelist

Create `config.json` in the same folder as `MediaRemote.exe` or `media_remote_tray.pyw`:

```json
{
  "allowed_ips": ["192.168.1.42", "127.0.0.1"]
}
```

Replace `192.168.1.42` with your phone's Wi-Fi IPv4 address. Keep `127.0.0.1` in the list if you also want to open the remote on the PC. Save the file and restart MediaRemote.

The list applies to the page and every control. Devices must also pass the existing local-subnet check. A missing `config.json` or an empty list blocks every device.

## Controls

On Windows 10 version 1809 or later, the remote shows the current track’s title and artist when the player shares them with Windows.

| Control | What it does |
| --- | --- |
| **Previous / Next** | Skips tracks in the active media player. |
| **Play / Pause** | Toggles playback. |
| **−2 / +2** | Adjusts Windows volume by two percentage points. The current volume appears between the buttons. |

Right-click the Media Remote tray icon and choose **Exit** to shut down the remote.

## Troubleshooting

If `127.0.0.1` is in `allowed_ips`, open `http://127.0.0.1:8765` on the PC to check that the remote is running. If your phone can’t connect, check that its current Wi-Fi IPv4 address is in `allowed_ips`, both devices are on the same subnet, and Windows Firewall allows MediaRemote (or Python when running the script) on your private network.

## Build the Windows executable

Run these commands on Windows with Python installed:

```powershell
python -m pip install pyinstaller==6.22.3
python build_exe.py
```

The build writes `dist/MediaRemote.exe`. The executable includes Python and runs without an installer.
