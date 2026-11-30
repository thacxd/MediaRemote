import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    if sys.platform != "win32":
        sys.exit("Build MediaRemote.exe on Windows.")

    root = Path(__file__).resolve().parent
    source = root / "media_remote_tray.pyw"
    resource = runpy.run_path(str(source))["tray_icon_resource"]()
    # ICO header and one directory entry for the app's existing 16×16 icon.
    icon_header = struct.pack("<HHHBBBBHHII", 0, 1, 1, 16, 16, 0, 0, 1, 32, len(resource), 22)
    with TemporaryDirectory() as directory:
        scratch = Path(directory)
        icon = scratch / "MediaRemote.ico"
        icon.write_bytes(icon_header + resource)
        subprocess.run(
            [
                sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noupx",
                "--name", "MediaRemote", "--icon", str(icon), "--distpath", str(root / "dist"),
                "--workpath", str(scratch / "build"), "--specpath", str(scratch), str(source),
            ],
            cwd=root,
            env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(scratch / "cache")},
            check=True,
        )


if __name__ == "__main__":
    main()
