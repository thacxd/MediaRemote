import runpy
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import windows_media


class PlaybackTest(unittest.TestCase):
    def test_transport_falls_back_only_when_safe(self):
        app = runpy.run_path("media_remote_tray.pyw")
        reply_playback = app["Handler"].reply_playback
        handler = SimpleNamespace(
            server=SimpleNamespace(media_key_lock=threading.Lock()),
            reply=Mock(),
        )
        for command, result, use_media_key, status in (
            ("/play", True, False, 204),
            ("/next", False, True, 204),
            ("/previous", TimeoutError(), False, 503),
        ):
            with self.subTest(command=command), patch.object(windows_media, "query") as query:
                if isinstance(result, Exception):
                    query.side_effect = result
                else:
                    query.return_value = result
                handler.reply.reset_mock()
                with patch.dict(reply_playback.__globals__, media_key=Mock()) as globals_:
                    reply_playback(handler, command)
                    query.assert_called_once_with(windows_media.send_transport_command, command)
                    media_key = globals_["media_key"]
                    if use_media_key:
                        media_key.assert_called_once_with(app["KEYS"][command])
                    else:
                        media_key.assert_not_called()
                    self.assertEqual(handler.reply.call_args.args[0], status)


class MediaSessionTest(unittest.IsolatedAsyncioTestCase):
    def test_catalog_keeps_separate_ids_for_sessions_from_the_same_app(self):
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class Session:
            identity: int
            source_app_user_model_id: str = "Chrome"

        catalog = windows_media.SessionCatalog()
        music, video = Session(1), Session(2)
        listed = catalog.identify([music, video])
        self.assertEqual(list(listed.values()), [music, video])
        self.assertEqual(
            catalog.identify([Session(2), Session(1)]),
            listed,
        )
        self.assertEqual(list(catalog.identify([Session(1)])), [next(iter(listed))])

    def test_skip_keeps_source_id_only_for_an_unambiguous_replacement(self):
        class Session:
            source_app_user_model_id = "Chrome"

        catalog = windows_media.SessionCatalog()
        music, video, replacement, unrelated = Session(), Session(), Session(), Session()
        previous = catalog.identify([music, video])
        source, sibling = previous
        catalog.track_skip(source, previous)

        self.assertEqual(catalog.identify([video]), {sibling: video})
        self.assertTrue(catalog.is_changing(source))
        self.assertNotIn(source, catalog.identify([replacement]))
        self.assertNotIn(source, catalog.identify([video, replacement, unrelated]))
        self.assertEqual(catalog.identify([video, replacement]), {sibling: video, source: replacement})
        self.assertFalse(catalog.is_changing(source))

    def test_skip_does_not_rebind_to_a_new_tab_seen_alongside_the_old_one(self):
        class Session:
            source_app_user_model_id = "Chrome"

        catalog = windows_media.SessionCatalog()
        music, video, replacement = Session(), Session(), Session()
        previous = catalog.identify([music])
        source = next(iter(previous))
        catalog.track_skip(source, previous)

        video_id = next(key for key in catalog.identify([music, video]) if key != source)
        self.assertEqual(catalog.identify([video]), {video_id: video})
        self.assertEqual(catalog.identify([video, replacement]), {video_id: video, source: replacement})

    async def test_resume_uses_the_paused_session_after_windows_switches(self):
        controls = SimpleNamespace(is_pause_enabled=True, is_play_enabled=True)
        music = SimpleNamespace(
            get_playback_info=lambda: SimpleNamespace(
                controls=controls, playback_status=SimpleNamespace(name="PLAYING"),
            ),
            try_pause_async=AsyncMock(return_value=True),
            try_play_async=AsyncMock(return_value=True),
        )
        video = SimpleNamespace(try_play_async=AsyncMock(return_value=True))
        remember = Mock()
        with (
            patch.object(windows_media, "current_session", return_value=music) as active,
            patch.object(windows_media, "track_details", return_value=({"track": "music"}, None)) as details,
        ):
            self.assertTrue(await windows_media.toggle_for_browser(None, remember))
            paused = remember.call_args.args[0]
            self.assertIs(paused.session, music)
            active.return_value = video
            details.return_value = ({"track": "video"}, None)
            with self.assertRaisesRegex(windows_media.PlaybackUnavailable, "has changed"):
                await windows_media.toggle_for_browser(paused, remember)
            music.try_play_async.assert_not_awaited()
            details.return_value = ({"track": "music"}, None)
            self.assertTrue(await windows_media.toggle_for_browser(paused, remember))
            active.assert_awaited_once()
        music.try_pause_async.assert_awaited_once()
        music.try_play_async.assert_awaited_once()
        video.try_play_async.assert_not_awaited()
        remember.assert_called_with(None)

    async def test_transport_uses_supported_commands(self):
        controls = SimpleNamespace(
            is_play_pause_toggle_enabled=True, is_pause_enabled=True,
            is_play_enabled=True, is_next_enabled=True, is_previous_enabled=False,
        )
        playback = SimpleNamespace(controls=controls, playback_status=SimpleNamespace(name="PLAYING"))
        session = SimpleNamespace(
            get_playback_info=lambda: playback,
            try_toggle_play_pause_async=AsyncMock(return_value=True),
            try_pause_async=AsyncMock(return_value=True),
            try_play_async=AsyncMock(return_value=True),
            try_skip_next_async=AsyncMock(return_value=True),
            try_skip_previous_async=AsyncMock(return_value=True),
        )
        with patch.object(windows_media, "current_session", return_value=session):
            self.assertTrue(await windows_media.send_transport_command("/play"))
            controls.is_play_pause_toggle_enabled = False
            self.assertTrue(await windows_media.send_transport_command("/play"))
            playback.playback_status.name = "PAUSED"
            self.assertTrue(await windows_media.send_transport_command("/play"))
            self.assertTrue(await windows_media.send_transport_command("/next"))
            self.assertFalse(await windows_media.send_transport_command("/previous"))
        session.try_toggle_play_pause_async.assert_awaited_once()
        session.try_pause_async.assert_awaited_once()
        session.try_play_async.assert_awaited_once()
        session.try_skip_next_async.assert_awaited_once()
        session.try_skip_previous_async.assert_not_awaited()

    def test_playback_status_survives_missing_timeline(self):
        playback = SimpleNamespace(playback_status=SimpleNamespace(name="PLAYING"), playback_rate=None)
        session = SimpleNamespace(
            get_playback_info=lambda: playback,
            get_timeline_properties=Mock(side_effect=OSError),
        )
        self.assertEqual(windows_media.playback_details(session), {"playing": True})
        playback.playback_status.name = "CHANGING"
        self.assertEqual(windows_media.playback_details(session), {"playing": None})


class ArtworkTest(unittest.TestCase):
    def test_recognizes_supported_images_by_content(self):
        for data, expected in (
            (b"\x89PNG\r\n\x1a\n", "image/png"),
            (b"\xff\xd8\xff", "image/jpeg"),
            (b"GIF89a", "image/gif"),
            (b"RIFF\x00\x00\x00\x00WEBP", "image/webp"),
            (b"<svg>", None),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(windows_media.artwork_type(data), expected)

    @unittest.skipUnless(sys.platform == "win32", "Requires Windows Runtime")
    def test_reads_bytes_through_real_winrt_stream(self):
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        data = b"\x89PNG\r\n\x1a\nmedia remote"

        async def roundtrip():
            with InMemoryRandomAccessStream() as stream:
                with DataWriter(stream.get_output_stream_at(0)) as writer:
                    writer.write_bytes(data)
                    await writer.store_async()
                return await windows_media.read_artwork(stream)

        self.assertEqual(windows_media.query(roundtrip), data)
