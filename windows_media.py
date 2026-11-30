"""Read the active Windows media session for the browser remote."""

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
import math


MAX_ART_BYTES = 2 * 1024 * 1024
ART_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}


async def wait_for(operation):
    try:
        return await asyncio.wait_for(operation, timeout=1)
    except TimeoutError:
        operation.cancel()
        raise


async def current_session():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager

    manager = await wait_for(GlobalSystemMediaTransportControlsSessionManager.request_async())
    return manager.get_current_session()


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
    return info, properties.thumbnail


def playback_details(session):
    playback = session.get_playback_info()
    playing = playback.playback_status.name == "PLAYING"
    rate = playback.playback_rate
    rate = rate if rate is not None and math.isfinite(rate) else 1
    timeline = session.get_timeline_properties()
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


async def now_playing():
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


async def artwork(track):
    from winrt.windows.storage.streams import DataReader

    session = await current_session()
    if session is None:
        return None
    info, thumbnail = await track_details(session)
    if info["track"] != track or thumbnail is None:
        return None
    stream = await wait_for(thumbnail.open_read_async())
    try:
        size = stream.size
        content_type = stream.content_type.lower()
        if not 0 < size <= MAX_ART_BYTES or content_type not in ART_TYPES:
            return None
        reader = DataReader(stream.get_input_stream_at(0))
        try:
            if await wait_for(reader.load_async(size)) != size:
                return None
            data = bytearray(size)
            reader.read_bytes(data)
            return content_type, bytes(data)
        finally:
            reader.close()
    finally:
        stream.close()


async def toggle_playback():
    try:
        session = await current_session()
        if session is None or not session.get_playback_info().controls.is_play_pause_toggle_enabled:
            return False
    except (OSError, AttributeError):
        return False
    return await wait_for(session.try_toggle_play_pause_async())


async def seek(track, position):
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
