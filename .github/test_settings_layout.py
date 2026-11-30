import tkinter as tk
import unittest

from remote_settings import SettingsWindow


class SettingsLayoutTest(unittest.TestCase):
    def test_connection_instructions_stay_below_qr_code(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        settings = SettingsWindow(root, (), lambda lines: None)

        for address in ("http://192.168.178.20:8765", None, "http://192.168.178.21:8765"):
            with self.subTest(address=address):
                settings.update_addresses([address] if address else [])
                settings.apply()
                root.update_idletasks()
                self.assertTrue(settings.connection.winfo_viewable())
                self.assertEqual(bool(settings.code.winfo_viewable()), bool(address))
                if address:
                    code_bottom = settings.code.winfo_y() + settings.code.winfo_height()
                    self.assertLess(code_bottom, settings.connection.winfo_y())
                help_bottom = settings.connection.winfo_y() + settings.connection.winfo_height()
                self.assertLess(help_bottom, settings.status.winfo_y())
