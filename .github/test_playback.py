import runpy
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import windows_media


class PlaybackTest(unittest.TestCase):
    def test_play_pause_uses_the_session_and_falls_back_only_when_safe(self):
        app = runpy.run_path("media_remote_tray.pyw")
        reply_playback = app["Handler"].reply_playback
        handler = SimpleNamespace(
            server=SimpleNamespace(media_key_lock=threading.Lock()),
            reply=Mock(),
        )
        cases = [
            (True, False, 204),
            (False, True, 204),
            (TimeoutError(), False, 503),
        ]
        for result, use_media_key, status in cases:
            with self.subTest(result=result), patch.object(windows_media, "query") as query:
                if isinstance(result, Exception):
                    query.side_effect = result
                else:
                    query.return_value = result
                handler.reply.reset_mock()
                with patch.dict(reply_playback.__globals__, media_key=Mock()) as globals_:
                    reply_playback(handler, "/play")
                    query.assert_called_once_with(windows_media.toggle_playback)
                    self.assertEqual(globals_["media_key"].called, use_media_key)
                    self.assertEqual(handler.reply.call_args.args[0], status)


class MediaSessionTest(unittest.IsolatedAsyncioTestCase):
    async def test_toggle_targets_the_current_session(self):
        controls = SimpleNamespace(is_play_pause_toggle_enabled=True)
        session = SimpleNamespace(
            get_playback_info=lambda: SimpleNamespace(controls=controls),
            try_toggle_play_pause_async=AsyncMock(return_value=True),
        )
        with patch.object(windows_media, "current_session", return_value=session):
            self.assertTrue(await windows_media.toggle_playback())
            controls.is_play_pause_toggle_enabled = False
            self.assertFalse(await windows_media.toggle_playback())
        session.try_toggle_play_pause_async.assert_awaited_once()
