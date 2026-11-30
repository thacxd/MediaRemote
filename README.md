# MediaRemote

**Control media on your Windows PC from your phone’s browser.**

MediaRemote runs in the Windows system tray and serves a small remote on your local network. It uses Python’s standard library, so there are no packages to install.

## Quick start

1. On your Windows PC, download [`media_remote_tray.pyw`](./media_remote_tray.pyw). If Python isn’t installed, install Python 3 first.
2. Create `config.json` beside the script and add your phone's Wi-Fi IPv4 address as shown below.
3. Double-click the script. The Media Remote icon appears in the system tray.
4. Run `ipconfig` on the PC and find the **IPv4 Address** for your active Wi-Fi or Ethernet adapter.
5. On a phone connected to the same local network, open `http://<PC-IPv4-address>:8765`. For example, if your PC’s address is `192.168.1.23`, open `http://192.168.1.23:8765`.

## IP whitelist

Create `config.json` in the same folder as `media_remote_tray.pyw`:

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

If `127.0.0.1` is in `allowed_ips`, open `http://127.0.0.1:8765` on the PC to check that the remote is running. If your phone can’t connect, check that its current Wi-Fi IPv4 address is in `allowed_ips`, both devices are on the same subnet, and Windows Firewall allows Python on your private network.
