# MediaRemote

**Control media on your Windows PC from your phone’s browser.**

MediaRemote runs in the Windows system tray and serves a small remote on your local network. It uses Python’s standard library, so there are no packages to install.

## Quick start

1. On your Windows PC, download and double-click [`media_remote_tray.pyw`](./media_remote_tray.pyw). If Python isn’t installed, install Python 3 first. The Media Remote icon appears in the system tray.
2. Run `ipconfig` on the PC and find the **IPv4 Address** for your active Wi-Fi or Ethernet adapter.
3. On a phone connected to the same local network, open `http://<PC-IPv4-address>:8765`. For example, if your PC’s address is `192.168.1.23`, open `http://192.168.1.23:8765`.

## Optional IP whitelist

Create `config.json` in the same folder as `media_remote_tray.pyw`:

```json
{
  "allowed_ips": ["192.168.1.42", "127.0.0.1"]
}
```

Replace `192.168.1.42` with your phone's Wi-Fi IPv4 address. Keep `127.0.0.1` in the list if you also want to open the remote on the PC. Save the file and restart MediaRemote.

The list applies to the page and every control. Devices must also pass the existing local-subnet check. An empty list blocks every device. Without `config.json`, the whitelist is off.

## Controls

| Control | What it does |
| --- | --- |
| **Previous / Next** | Skips tracks in the active media player. |
| **Play / Pause** | Toggles playback. |
| **−2 / +2** | Adjusts Windows volume by two percentage points. The current volume appears between the buttons. |

Right-click the Media Remote tray icon and choose **Exit** to shut down the remote.

## Troubleshooting

Open `http://127.0.0.1:8765` on the PC to check that the remote is running. If it works there but your phone can’t connect, check that both devices are on the same subnet and that Windows Firewall allows Python on your private network.
