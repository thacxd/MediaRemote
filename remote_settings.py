"""Local settings window for the Windows tray application."""

import tkinter as tk
from tkinter import messagebox, ttk

import segno


class SettingsWindow(tk.Toplevel):
    def __init__(self, parent, allowed_ips, save):
        super().__init__(parent)
        self.title("MediaRemote Settings")
        self.minsize(400, 500)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.save = save

        layout = ttk.Frame(self, padding=16)
        layout.grid(sticky="nsew")
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(8, weight=1)

        ttk.Label(layout, text="PC address").grid(row=0, sticky="w")
        self.url = tk.StringVar(self)
        self.address = ttk.Combobox(layout, textvariable=self.url, state="readonly")
        self.address.grid(row=1, sticky="ew", pady=(4, 8))
        self.address.bind("<<ComboboxSelected>>", self.draw_qr)
        self.copy_button = ttk.Button(layout, text="Copy URL", command=self.copy_url)
        self.copy_button.grid(row=2, sticky="w")

        self.code = tk.Canvas(layout, width=168, height=168, highlightthickness=0)
        self.code.grid(row=3, pady=(12, 4))
        self.code.grid_remove()
        self.connection = ttk.Label(layout, wraplength=360, justify="center")
        self.connection.configure(text="No local network address is available.")
        self.connection.grid(row=4)
        self.status = ttk.Label(layout)
        self.status.grid(row=5, pady=(2, 6))

        ttk.Separator(layout).grid(row=6, sticky="ew", pady=(0, 12))
        ttk.Label(layout, text="Allowed devices · one Wi-Fi IPv4 address per line").grid(row=7, sticky="w")
        editor = ttk.Frame(layout)
        editor.grid(row=8, sticky="nsew", pady=(4, 12))
        editor.columnconfigure(0, weight=1)
        editor.rowconfigure(0, weight=1)
        self.ips = tk.Text(editor, height=5, width=32, wrap="none")
        self.ips.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(editor, orient="vertical", command=self.ips.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.ips.configure(yscrollcommand=bar.set)
        self.ips.insert("1.0", "\n".join(map(str, sorted(allowed_ips))))

        buttons = ttk.Frame(layout)
        buttons.grid(row=9, sticky="e")
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Apply", command=self.apply).pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda event: self.destroy())

    def update_addresses(self, urls, select_first=False):
        current = self.url.get()
        self.address.configure(values=urls)
        if select_first or current not in urls:
            self.url.set(urls[0] if urls else "")
        self.address.configure(state="readonly" if urls else "disabled")
        self.copy_button.configure(state="normal" if urls else "disabled")
        if self.url.get() != current:
            self.draw_qr()

    def draw_qr(self, event=None):
        self.code.delete("all")
        url = self.url.get()
        if not url:
            self.code.grid_remove()
            self.connection.configure(text="No local network address is available.")
            return

        qr = segno.make(url, micro=False)
        scale = 5
        border = 4
        width, height = qr.symbol_size(scale=scale, border=border)
        self.code.configure(width=width, height=height, background="white")
        self.code.grid()
        for y, row in enumerate(qr.matrix, border):
            for x, dark in enumerate(row, border):
                if dark:
                    self.code.create_rectangle(
                        x * scale, y * scale, (x + 1) * scale, (y + 1) * scale,
                        fill="black", width=0,
                    )
        self.connection.configure(text="Scan on the same network. Add the phone's Wi-Fi IP below first.")

    def copy_url(self):
        self.clipboard_clear()
        self.clipboard_append(self.url.get())
        self.status.configure(text="Copied URL.")

    def apply(self):
        try:
            self.save(self.ips.get("1.0", "end").splitlines())
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not save settings", str(error), parent=self)
        else:
            self.status.configure(text="Allowed IP addresses saved.")
