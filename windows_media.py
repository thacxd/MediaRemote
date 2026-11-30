"""Read the active Windows media session for the browser remote."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from secrets import token_hex
from threading import Lock
from time import monotonic


MAX_ART_BYTES = 2 * 1024 * 1024
TRANSPORT_COMMANDS = {
    "/play": ("is_play_pause_toggle_enabled", "try_toggle_play_pause_async"),
    "/next": ("is_next_enabled", "try_skip_next_async"),
    "/previous": ("is_previous_enabled", "try_skip_previous_async"),
}


@dataclass(frozen=True)
class PausedSession:
    session: object
    track: str | None


class PlaybackUnavailable(Exception):
    pass


class SessionChanging(PlaybackUnavailable):
    pass


def source_app(session):
    try:
        return session.source_app_user_model_id
    except (OSError, AttributeError):
        return ""


class SessionCatalog:
    def __init__(self):
        self.ids = OrderedDict()
        self.lock = Lock()
        self.manager = None
        self.skips = {}

    def track_skip(self, source, previous):
        app = source_app(previous[source])
        if app:
            peers = {key for key, session in previous.items() if key != source and source_app(session) == app}
            with self.lock:
                self.skips[source] = (app, peers, set(), monotonic() + 6)

    def is_changing(self, source):
        with self.lock:
            skip = self.skips.get(source)
            return skip is not None and monotonic() < skip[3]

    def identify(self, sessions):
        with self.lock:
            current = {}
            for session in sessions:
                if session not in self.ids:
                    self.ids[session] = token_hex(16)
                self.ids.move_to_end(session)
                current[self.ids[session]] = session
            for source, (app, peers, coexisting, deadline) in list(self.skips.items()):
                if monotonic() >= deadline:
                    del self.skips[source]
                    continue
                matches = {key for key, session in current.items() if source_app(session) == app}
                if source in current:
                    coexisting.update(matches - {source})
                elif peers <= current.keys():
                    # A sibling observed alongside the selected session belongs to another source.
                    candidates = matches - peers - coexisting
                    if len(candidates) == 1:
                        session = current.pop(candidates.pop())
                        for old, key in self.ids.items():
                            if key == source:
                                del self.ids[old]
                                break
                        self.ids[session] = source
                        current[source] = session
                        del self.skips[source]
            while len(self.ids) > max(128, len(current)):
                self.ids.popitem(last=False)
        return current


catalog = SessionCatalog()


async def wait_for(operation):
    try:
        return await asyncio.wait_for(operation, timeout=1)
    except TimeoutError:
        operation.cancel()
        raise


async def session_manager():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager

    manager = catalog.manager
    if manager is not None:
        return manager
    manager = await wait_for(GlobalSystemMediaTransportControlsSessionManager.request_async())
    with catalog.lock:
        if catalog.manager is None:
            catalog.manager = manager
        return catalog.manager


async def current_session():
    manager = await session_manager()
    try:
        return manager.get_current_session()
    except OSError:
        discard_manager(manager)
        raise


async def available_sessions():
    manager = await session_manager()
    try:
        return catalog.identify(manager.get_sessions())
    except OSError:
        discard_manager(manager)
        raise


def discard_manager(manager):
    with catalog.lock:
        if catalog.manager is manager:
            catalog.manager = None


async def describe_session(source, session):
    app = source_app(session)
    # Desktop players commonly expose an executable name. Store apps expose a package ID.
    name = app.rsplit("\\", 1)[-1].split("!", 1)[0].split("_", 1)[0]
    name = name.rstrip(".").removesuffix(".exe")
    app_name = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox"}.get(name.lower(), name)
    try:
        properties = await wait_for(session.try_get_media_properties_async())
        title = properties.title
    except (OSError, AttributeError):
        title = ""
    return {"id": source, "app": app_name or "Media session", "title": title}


async def list_sessions():
    sessions = await available_sessions()
    return await asyncio.gather(*(describe_session(source, session) for source, session in sessions.items()))


async def find_session(source):
    session = (await available_sessions()).get(source)
    if session is None and catalog.is_changing(source):
        raise SessionChanging("Waiting for the selected player to change tracks.")
    return session


async def skip_selected(source, command):
    sessions = await available_sessions()
    session = sessions.get(source)
    if session is None:
        if catalog.is_changing(source):
            raise SessionChanging("Waiting for the selected player to change tracks.")
        raise PlaybackUnavailable("This media session ended. Choose another source or Automatic.")
    changed = await send_transport_command(command, session)
    if changed:
        catalog.track_skip(source, sessions)
    return changed


def query(operation, *args):
    from winrt.runtime import ApartmentType, init_apartment, uninit_apartment

    init_apartment(ApartmentType.MULTI_THREADED)
    try:
        return asyncio.run(operation(*args))
    finally:
        uninit_apartment()


async def track_details(session):
    properties = await wait_for(session.try_get_media_properties_async())
    info = {
        "title": properties.title,
        "artist": properties.artist,
        "album": properties.album_title,
    }
    identity = [session.source_app_user_model_id, *info.values(), properties.track_number]
    info["track"] = sha256(json.dumps(identity).encode()).hexdigest()
    try:
        thumbnail = properties.thumbnail
    except OSError:
        thumbnail = None
    return info, thumbnail


def playback_details(session):
    playback = session.get_playback_info()
    status = playback.playback_status.name
    playing = {"PLAYING": True, "PAUSED": False, "STOPPED": False}.get(status)
    rate = playback.playback_rate
    rate = rate if rate is not None and math.isfinite(rate) else 1
    try:
        timeline = session.get_timeline_properties()
    except OSError:
        return {"playing": playing}
    start = timeline.start_time.total_seconds()
    end = timeline.end_time.total_seconds()
    if end <= start:
        return {"playing": playing}

    position = timeline.position.total_seconds()
    if playing:
        updated = timeline.last_updated_time
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if updated.year > 1601:
            position += max(0, (datetime.now(timezone.utc) - updated).total_seconds()) * rate

    seek_start = math.ceil(max(start, timeline.min_seek_time.total_seconds()) * 1000)
    seek_end = math.floor(min(end, timeline.max_seek_time.total_seconds()) * 1000)
    return {
        "playing": playing,
        "rate": rate if playing else 0,
        "start": start,
        "end": end,
        "position": min(end, max(start, position)),
        "seekStart": seek_start,
        "seekEnd": seek_end,
        "seekable": playback.controls.is_playback_position_enabled and seek_end > seek_start,
    }


async def now_playing(session=None):
    if session is None:
        session = await current_session()
    if session is None:
        return {}

    info = {}
    try:
        info, thumbnail = await track_details(session)
        info["artwork"] = thumbnail is not None
    except (OSError, AttributeError):
        # A player may expose playback controls without media properties.
        pass
    try:
        info.update(playback_details(session))
    except (OSError, AttributeError):
        pass
    return info


async def artwork(track, session=None):
    if session is None:
        session = await current_session()
    if session is None:
        return None
    info, thumbnail = await track_details(session)
    if info["track"] != track or thumbnail is None:
        return None
    stream = await wait_for(thumbnail.open_read_async())
    try:
        data = await read_artwork(stream)
        if data is None:
            return None
        content_type = artwork_type(data)
        if content_type:
            return content_type, data
    finally:
        stream.close()


async def read_artwork(stream):
    from winrt.windows.storage.streams import DataReader

    size = stream.size
    if not 0 < size <= MAX_ART_BYTES:
        return None
    with DataReader(stream.get_input_stream_at(0)) as reader:
        if await wait_for(reader.load_async(size)) != size:
            return None
        data = bytearray(size)
        reader.read_bytes(data)
        return bytes(data)


def artwork_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def send_transport_command(command, session=None):
    if session is None:
        try:
            session = await current_session()
        except (OSError, AttributeError):
            return False
    if session is None:
        return False
    try:
        playback = session.get_playback_info()
        capability, method = TRANSPORT_COMMANDS[command]
        if command == "/play" and not playback.controls.is_play_pause_toggle_enabled:
            status = playback.playback_status.name
            if status == "PLAYING":
                capability, method = "is_pause_enabled", "try_pause_async"
            elif status in ("PAUSED", "STOPPED"):
                capability, method = "is_play_enabled", "try_play_async"
        if not getattr(playback.controls, capability):
            return False
    except (OSError, AttributeError):
        return False
    return await wait_for(getattr(session, method)())


async def toggle_for_browser(paused, remember, session=None):
    if paused is not None:
        session = paused.session
        if paused.track is not None:
            try:
                info, _ = await track_details(session)
            except (OSError, AttributeError) as error:
                raise PlaybackUnavailable("The paused media is unavailable. Select a media source to switch.") from error
            if info["track"] != paused.track:
                raise PlaybackUnavailable("The paused media has changed. Select a media source to switch.")
        playback = session.get_playback_info()
        controls = playback.controls
        status = playback.playback_status.name
        if controls.is_play_enabled:
            changed = await wait_for(session.try_play_async())
        elif status in ("PAUSED", "STOPPED") and controls.is_play_pause_toggle_enabled:
            changed = await wait_for(session.try_toggle_play_pause_async())
        else:
            changed = status == "PLAYING"
        if not changed:
            raise PlaybackUnavailable("The paused player could not resume. Select a media source to switch.")
        remember(None)
        return True

    try:
        if session is None:
            session = await current_session()
        playback = session.get_playback_info() if session is not None else None
    except (OSError, AttributeError):
        return False
    if session is None:
        return False
    if playback.playback_status.name != "PLAYING":
        return await send_transport_command("/play", session)

    controls = playback.controls
    if not controls.is_pause_enabled and not controls.is_play_pause_toggle_enabled:
        raise PlaybackUnavailable("This player does not expose a pause command.")
    try:
        info, _ = await track_details(session)
        track = info["track"]
    except (OSError, AttributeError):
        track = None
    # Keep the exact session even if Windows changes its active session during Pause.
    remember(PausedSession(session, track))
    command = session.try_pause_async if controls.is_pause_enabled else session.try_toggle_play_pause_async
    if not await wait_for(command()):
        remember(None)
        raise PlaybackUnavailable("The active player declined the pause command.")
    return True


async def seek(track, position, session=None):
    if session is None:
        session = await current_session()
    if session is None:
        return False
    info, _ = await track_details(session)
    if info["track"] != track:
        return False
    playback = playback_details(session)
    if not playback.get("seekable") or not playback["seekStart"] <= position <= playback["seekEnd"]:
        return False
    return await wait_for(session.try_change_playback_position_async(position * 10000))
