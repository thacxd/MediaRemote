use crate::catalog::{Catalog, Source};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    collections::VecDeque,
    future::IntoFuture,
    sync::Mutex,
    time::{Duration, Instant, SystemTime},
};
use tokio::{sync::Mutex as AsyncMutex, task::JoinSet, time::timeout};
use windows::{
    Media::Control::{
        GlobalSystemMediaTransportControlsSession as Session,
        GlobalSystemMediaTransportControlsSessionManager as Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
    },
    Storage::Streams::{
        DataReader, IRandomAccessStreamReference, IRandomAccessStreamWithContentType,
    },
    Win32::UI::Input::KeyboardAndMouse::*,
    core::{AgileReference, IUnknown, Interface, RuntimeType},
};
use windows_future::IAsyncOperation;

const SESSION_ENDED: &str = "This media session ended. Choose another source or Automatic.";
const PAUSE_LOST: &str =
    "The paused session is no longer available. Select a media source to switch.";
const PAUSE_CHANGED: &str = "The paused media has changed. Select a media source to switch.";
const PAUSE_UNAVAILABLE: &str = "The paused media is unavailable. Select a media source to switch.";
const RESUME_DECLINED: &str =
    "The paused player could not resume. Select a media source to switch.";
const MAX_ART_BYTES: u64 = 2 * 1024 * 1024;
const TICKS_PER_SECOND: i64 = 10_000_000;

pub enum Error {
    Windows,
    Timeout,
    Conflict(&'static str),
    Changing,
}

impl From<windows::core::Error> for Error {
    fn from(_: windows::core::Error) -> Self {
        Self::Windows
    }
}

type Result<T> = std::result::Result<T, Error>;

async fn wait<T: RuntimeType + 'static>(
    operation: windows::core::Result<IAsyncOperation<T>>,
) -> Result<T> {
    let operation = operation?;
    match timeout(Duration::from_secs(1), operation.clone().into_future()).await {
        Ok(result) => Ok(result?),
        Err(_) => {
            let _ = operation.Cancel();
            Err(Error::Timeout)
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Command {
    Play,
    Previous,
    Next,
}

#[derive(Clone, Copy, Default)]
pub struct Client<'a> {
    pub id: Option<&'a str>,
    pub source: Option<&'a str>,
    pub resume: bool,
}

#[derive(Serialize)]
pub struct CommandResult {
    #[serde(rename = "resumePending")]
    pub resume_pending: bool,
    #[serde(rename = "changingTrack")]
    pub changing_track: bool,
}

#[derive(Clone)]
struct Paused {
    session: Session,
    track: Option<TrackIdentity>,
}

#[derive(Clone)]
struct TrackIdentity {
    app: String,
    fingerprint: String,
}

#[derive(Serialize)]
pub struct SessionInfo {
    id: String,
    app: String,
    title: String,
}

#[derive(Serialize)]
struct Track {
    title: String,
    artist: String,
    album: String,
    track: String,
    artwork: bool,
    #[serde(skip)]
    app: String,
}

#[derive(Default, Serialize)]
pub struct Metadata {
    #[serde(flatten, skip_serializing_if = "Option::is_none")]
    track: Option<Track>,
    #[serde(skip_serializing_if = "Option::is_none")]
    playing: Option<Option<bool>>,
    #[serde(flatten, skip_serializing_if = "Option::is_none")]
    timeline: Option<Timeline>,
    #[serde(skip_serializing_if = "Option::is_none")]
    rate: Option<f64>,
    #[serde(rename = "resumePending", skip_serializing_if = "Option::is_none")]
    resume_pending: Option<bool>,
}

impl Metadata {
    pub fn label(&self) -> String {
        self.track
            .as_ref()
            .map(|track| {
                [track.title.as_str(), track.artist.as_str()]
                    .into_iter()
                    .filter(|text| !text.is_empty())
                    .collect::<Vec<_>>()
                    .join(" — ")
            })
            .unwrap_or_default()
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Timeline {
    start: f64,
    end: f64,
    position: f64,
    seek_start: i64,
    seek_end: i64,
    seekable: bool,
}

pub struct Media {
    manager: AsyncMutex<Option<Manager>>,
    catalog: Mutex<Catalog<Session>>,
    paused: Mutex<VecDeque<(String, Paused)>>,
    commands: AsyncMutex<()>,
}

impl Media {
    pub fn new() -> Self {
        Self {
            manager: AsyncMutex::new(None),
            catalog: Mutex::new(Catalog::new()),
            paused: Mutex::new(VecDeque::new()),
            commands: AsyncMutex::new(()),
        }
    }

    async fn manager(&self) -> Result<Manager> {
        let mut current = self.manager.lock().await;
        if let Some(manager) = &*current {
            return Ok(manager.clone());
        }
        let manager = wait(Manager::RequestAsync()).await?;
        *current = Some(manager.clone());
        Ok(manager)
    }

    async fn discard_manager(&self, manager: &Manager) {
        let mut current = self.manager.lock().await;
        if current.as_ref() == Some(manager) {
            *current = None;
        }
    }

    async fn current(&self) -> Result<Option<Session>> {
        let manager = self.manager().await?;
        match manager.GetCurrentSession() {
            Ok(session) => Ok(Some(session)),
            Err(error) if error.code() == windows::core::Error::empty().code() => Ok(None),
            Err(error) => {
                self.discard_manager(&manager).await;
                Err(error.into())
            }
        }
    }

    async fn available(&self) -> Result<Vec<Source<Session>>> {
        let manager = self.manager().await?;
        // Read and apply one snapshot under the same lock so older snapshots cannot win a race.
        let error = {
            let mut catalog = self.catalog.lock().unwrap();
            match manager.GetSessions() {
                Ok(sessions) => {
                    let size = sessions.Size()?;
                    let mut snapshot = Vec::with_capacity(size as usize);
                    for index in 0..size {
                        let session = sessions.GetAt(index)?;
                        let app = session
                            .SourceAppUserModelId()
                            .map(|id| id.to_string())
                            .unwrap_or_default();
                        let key = session.cast::<IUnknown>()?.as_raw() as usize;
                        snapshot.push((key, app, session));
                    }
                    return catalog
                        .identify(snapshot, Instant::now())
                        .map_err(|_| Error::Windows);
                }
                Err(error) => error,
            }
        };
        self.discard_manager(&manager).await;
        Err(error.into())
    }

    fn locate<'a>(&self, id: &str, sessions: &'a [Source<Session>]) -> Result<&'a Source<Session>> {
        if let Some(source) = sessions.iter().find(|source| source.id == id) {
            Ok(source)
        } else if self.catalog.lock().unwrap().is_changing(id, Instant::now()) {
            Err(Error::Changing)
        } else {
            Err(Error::Conflict(SESSION_ENDED))
        }
    }

    async fn session_for(&self, source: Option<&str>) -> Result<Option<Session>> {
        match source {
            Some(id) => Ok(Some(
                self.locate(id, &self.available().await?)?.session.clone(),
            )),
            None => self.current().await,
        }
    }

    pub async fn sessions(&self) -> Result<Vec<SessionInfo>> {
        let sources = self.available().await?;
        let mut tasks = JoinSet::new();
        for (index, source) in sources.into_iter().enumerate() {
            tasks.spawn(async move {
                let title = wait(source.session.TryGetMediaPropertiesAsync())
                    .await
                    .ok()
                    .and_then(|properties| properties.Title().ok())
                    .map(|title| title.to_string())
                    .unwrap_or_default();
                (
                    index,
                    SessionInfo {
                        id: source.id,
                        app: app_name(&source.app),
                        title,
                    },
                )
            });
        }
        let mut results = Vec::with_capacity(tasks.len());
        while let Some(result) = tasks.join_next().await {
            results.push(result.map_err(|_| Error::Windows)?);
        }
        results.sort_unstable_by_key(|(index, _)| *index);
        Ok(results.into_iter().map(|(_, info)| info).collect())
    }

    fn paused(&self, client: Client<'_>) -> Result<Option<Paused>> {
        let paused = client.id.and_then(|id| {
            self.paused
                .lock()
                .unwrap()
                .iter()
                .find(|(peer, _)| peer == id)
                .map(|(_, paused)| paused.clone())
        });
        if client.resume && paused.is_none() {
            return Err(Error::Conflict(PAUSE_LOST));
        }
        Ok(paused)
    }

    fn remember(&self, id: &str, state: Option<Paused>) {
        let mut paused = self.paused.lock().unwrap();
        paused.retain(|(peer, _)| peer != id);
        if let Some(state) = state {
            if paused.len() == 64 {
                paused.pop_front();
            }
            paused.push_back((id.to_owned(), state));
        }
    }

    pub async fn clear_pause(&self, id: &str) {
        let _command = self.commands.lock().await;
        self.remember(id, None);
    }

    pub async fn now_playing(&self, client: Client<'_>) -> Result<Metadata> {
        let paused = self.paused(Client {
            resume: false,
            ..client
        })?;
        if client.resume && paused.is_none() {
            // A browser tab can outlive the server's in-memory pause state.
            return Ok(Metadata {
                resume_pending: Some(false),
                ..Default::default()
            });
        }
        let session = match &paused {
            Some(paused) => Some(paused.session.clone()),
            None => self.session_for(client.source).await?,
        };
        let Some(session) = session else {
            return Ok(Metadata::default());
        };
        let track = track_details(&session).await.ok().map(|(track, _)| track);
        let mut data = playback(&session).unwrap_or_default();
        data.track = track;
        if let Some(paused) = paused {
            if let (Some(expected), Some(actual)) = (&paused.track, &data.track)
                && actual.track != expected.fingerprint
            {
                return Err(Error::Conflict(PAUSE_CHANGED));
            }
            data.playing = Some(Some(false));
            data.rate = Some(0.0);
            data.resume_pending = Some(true);
        }
        Ok(data)
    }

    pub async fn artwork(
        &self,
        track: &str,
        client: Client<'_>,
    ) -> Result<Option<(&'static str, Vec<u8>)>> {
        let paused = self.paused(client)?;
        let session = match paused {
            Some(paused) => Some(paused.session),
            None => self.session_for(client.source).await?,
        };
        let Some(session) = session else {
            return Ok(None);
        };
        let open = {
            let (info, thumbnail) = track_details(&session).await?;
            let Some(thumbnail) = thumbnail.filter(|_| info.track == track) else {
                return Ok(None);
            };
            thumbnail.OpenReadAsync()
        };
        let Some((stream, reader, size)) = prepare_artwork(wait(open).await?)? else {
            return Ok(None);
        };
        let data = read_artwork(&reader, size).await;
        if let Ok(stream) = stream.resolve() {
            let _ = stream.Close();
        }
        Ok(data?.and_then(|data| artwork_type(&data).map(|mime| (mime, data))))
    }

    pub async fn transport(&self, client: Client<'_>, command: Command) -> Result<CommandResult> {
        let _command = self.commands.lock().await;
        let paused = self.paused(client)?;
        if let (Command::Play, Some(id), Some(paused)) = (command, client.id, &paused) {
            self.resume(paused, client.source.is_none()).await?;
            self.remember(id, None);
            return Ok(CommandResult {
                resume_pending: false,
                changing_track: false,
            });
        }
        let selected_skip = client.source.filter(|_| command != Command::Play);
        let changed = if let Some(id) = selected_skip {
            let sources = self.available().await?;
            let source = self.locate(id, &sources)?;
            self.catalog
                .lock()
                .unwrap()
                .track_skip(source, &sources, Instant::now());
            let result = send_transport(&source.session, command).await;
            self.catalog
                .lock()
                .unwrap()
                .finish_skip(id, matches!(result, Ok(true)));
            let changed = result?;
            if changed && let Some(id) = client.id {
                self.remember(id, None);
            }
            changed
        } else {
            let session = match &paused {
                Some(paused) => Some(paused.session.clone()),
                None => match self.session_for(client.source).await {
                    Ok(session) => session,
                    Err(Error::Windows) if client.source.is_none() => None,
                    Err(error) => return Err(error),
                },
            };
            if let Some(session) = session {
                if let Some(id) = client.id.filter(|_| command == Command::Play) {
                    self.toggle(id, session).await?
                } else {
                    send_transport(&session, command).await?
                }
            } else {
                false
            }
        };
        if !changed {
            if paused.is_some() || client.source.is_some() {
                return Err(Error::Conflict("The selected player declined the command."));
            }
            media_key(command)?;
        }
        Ok(CommandResult {
            resume_pending: self
                .paused(Client {
                    resume: false,
                    ..client
                })?
                .is_some(),
            changing_track: selected_skip.is_some(),
        })
    }

    async fn resume(&self, paused: &Paused, automatic: bool) -> Result<()> {
        resume_with(
            async || {
                // Windows can omit a paused player from its session list while its handle works.
                if let Some(expected) = &paused.track
                    && let Ok((actual, _)) = track_details(&paused.session).await
                    && actual.track != expected.fingerprint
                {
                    return Err(Error::Conflict(PAUSE_CHANGED));
                }
                resume_playback(&paused.session).await
            },
            async || {
                if !automatic {
                    return Ok(false);
                }
                let Some(session) = self.resume_replacement(paused).await? else {
                    return Ok(false);
                };
                resume_playback(&session).await
            },
        )
        .await
    }

    async fn resume_replacement(&self, paused: &Paused) -> Result<Option<Session>> {
        let Some(expected) = &paused.track else {
            return Ok(None);
        };
        let sources = self.available().await?;
        if sources
            .iter()
            .any(|source| source.session == paused.session)
        {
            return Ok(None);
        }
        let mut tasks = JoinSet::new();
        for source in sources {
            if source.app == expected.app {
                tasks.spawn(async move {
                    let fingerprint = track_details(&source.session)
                        .await
                        .ok()
                        .map(|(track, _)| track.track);
                    (source.session, fingerprint)
                });
            }
        }
        let mut candidates = Vec::with_capacity(tasks.len());
        while let Some(candidate) = tasks.join_next().await {
            candidates.push(candidate.map_err(|_| Error::Windows)?);
        }
        Ok(unique_track_match(&expected.fingerprint, candidates))
    }

    async fn toggle(&self, id: &str, session: Session) -> Result<bool> {
        let Ok(playback) = session.GetPlaybackInfo() else {
            return Ok(false);
        };
        if playback.PlaybackStatus()? != Status::Playing {
            return send_transport(&session, Command::Play).await;
        }
        let controls = playback.Controls()?;
        let pause_enabled = controls.IsPauseEnabled()?;
        if !pause_enabled && !controls.IsPlayPauseToggleEnabled()? {
            return Err(Error::Conflict(
                "This player does not expose a pause command.",
            ));
        }
        let track = track_details(&session)
            .await
            .ok()
            .map(|(track, _)| TrackIdentity {
                app: track.app,
                fingerprint: track.track,
            });
        let operation = if pause_enabled {
            session.TryPauseAsync()
        } else {
            session.TryTogglePlayPauseAsync()
        }?;
        // Keep the exact session if Windows switches its current player or the command times out.
        self.remember(id, Some(Paused { session, track }));
        if !wait(Ok(operation)).await? {
            self.remember(id, None);
            return Err(Error::Conflict(
                "The active player declined the pause command.",
            ));
        }
        Ok(true)
    }

    pub async fn seek(&self, client: Client<'_>, track: &str, position: i64) -> Result<bool> {
        let _command = self.commands.lock().await;
        let paused = self.paused(client)?;
        let session = match paused {
            Some(paused) => Some(paused.session),
            None => self.session_for(client.source).await?,
        };
        let Some(session) = session else {
            return Ok(false);
        };
        if track_details(&session).await?.0.track != track {
            return Ok(false);
        }
        let timeline = playback(&session)?.timeline;
        if !timeline.is_some_and(|timeline| {
            timeline.seekable && (timeline.seek_start..=timeline.seek_end).contains(&position)
        }) {
            return Ok(false);
        }
        wait(session.TryChangePlaybackPositionAsync(position * 10_000)).await
    }
}

async fn resume_with(
    retained: impl AsyncFnOnce() -> Result<bool>,
    replacement: impl AsyncFnOnce() -> Result<bool>,
) -> Result<()> {
    let original_error = match retained().await {
        Ok(true) => return Ok(()),
        Ok(false) => Error::Conflict(RESUME_DECLINED),
        Err(error @ (Error::Timeout | Error::Conflict(PAUSE_CHANGED))) => return Err(error),
        Err(Error::Windows) => Error::Conflict(PAUSE_UNAVAILABLE),
        Err(error) => error,
    };
    if replacement().await? {
        Ok(())
    } else {
        Err(original_error)
    }
}

fn unique_track_match<T>(
    expected: &str,
    candidates: impl IntoIterator<Item = (T, Option<String>)>,
) -> Option<T> {
    let mut matched = None;
    for (session, fingerprint) in candidates {
        // An unreadable sibling could also be showing the paused track.
        if fingerprint.as_deref()? == expected && matched.replace(session).is_some() {
            return None;
        }
    }
    matched
}

async fn resume_playback(session: &Session) -> Result<bool> {
    let playback = session.GetPlaybackInfo()?;
    let status = playback.PlaybackStatus()?;
    if status == Status::Playing {
        return Ok(true);
    }

    let controls = playback.Controls()?;
    if controls.IsPlayEnabled()? {
        if wait(session.TryPlayAsync()).await? {
            return Ok(true);
        }
        // Recheck the state before trying a toggle after Windows declined direct Play.
        let playback = session.GetPlaybackInfo()?;
        let status = playback.PlaybackStatus()?;
        if status == Status::Playing {
            return Ok(true);
        }
        if stopped(status) && playback.Controls()?.IsPlayPauseToggleEnabled()? {
            return wait(session.TryTogglePlayPauseAsync()).await;
        }
    } else if stopped(status) && controls.IsPlayPauseToggleEnabled()? {
        return wait(session.TryTogglePlayPauseAsync()).await;
    }
    Ok(false)
}

fn app_name(app: &str) -> String {
    let name = app
        .rsplit('\\')
        .next()
        .unwrap_or(app)
        .split(['!', '_'])
        .next()
        .unwrap_or(app)
        .trim_end_matches('.');
    let name = name.strip_suffix(".exe").unwrap_or(name);
    match name.to_ascii_lowercase().as_str() {
        "" => "Media session".into(),
        "chrome" => "Chrome".into(),
        "msedge" => "Edge".into(),
        "firefox" => "Firefox".into(),
        _ => name.into(),
    }
}

async fn track_details(session: &Session) -> Result<(Track, Option<IRandomAccessStreamReference>)> {
    let properties = wait(session.TryGetMediaPropertiesAsync()).await?;
    let title = properties.Title()?.to_string();
    let artist = properties.Artist()?.to_string();
    let album = properties.AlbumTitle()?.to_string();
    let app = session.SourceAppUserModelId()?.to_string();
    let track_number = properties.TrackNumber()?;
    let identity = serde_json::to_vec(&(&app, &title, &artist, &album, track_number))
        .map_err(|_| Error::Windows)?;
    let track = crate::hex(&Sha256::digest(identity));
    let thumbnail = properties.Thumbnail().ok();
    Ok((
        Track {
            title,
            artist,
            album,
            track,
            artwork: thumbnail.is_some(),
            app,
        },
        thumbnail,
    ))
}

fn stopped(status: Status) -> bool {
    matches!(status, Status::Paused | Status::Stopped)
}

fn playback(session: &Session) -> Result<Metadata> {
    let info = session.GetPlaybackInfo()?;
    let status = info.PlaybackStatus()?;
    let playing = if status == Status::Playing {
        Some(true)
    } else if stopped(status) {
        Some(false)
    } else {
        None
    };
    let mut metadata = Metadata {
        playing: Some(playing),
        ..Default::default()
    };
    let rate = info
        .PlaybackRate()
        .ok()
        .and_then(|rate| rate.Value().ok())
        .filter(|rate| rate.is_finite())
        .unwrap_or(1.0);
    let timeline = (|| -> windows::core::Result<Option<Timeline>> {
        let props = session.GetTimelineProperties()?;
        let start = props.StartTime()?.Duration;
        let end = props.EndTime()?.Duration;
        if end <= start {
            return Ok(None);
        }
        let seconds = |ticks: i64| ticks as f64 / TICKS_PER_SECOND as f64;
        let start_time = seconds(start);
        let end_time = seconds(end);
        let mut position = seconds(props.Position()?.Duration);
        let updated = props.LastUpdatedTime()?.UniversalTime;
        const EPOCH_DIFF: f64 = 11_644_473_600.0;
        if playing == Some(true)
            && updated >= 365 * 86_400 * TICKS_PER_SECOND
            && let Ok(now) = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH)
        {
            position += (now.as_secs_f64() + EPOCH_DIFF - seconds(updated)).max(0.0) * rate;
        }
        let min = start.max(props.MinSeekTime()?.Duration);
        let max = end.min(props.MaxSeekTime()?.Duration);
        let seek_start = min.div_euclid(10_000) + i64::from(min.rem_euclid(10_000) != 0);
        let seek_end = max.div_euclid(10_000);
        let seekable = seek_end > seek_start
            && info
                .Controls()
                .and_then(|controls| controls.IsPlaybackPositionEnabled())
                .unwrap_or(false);
        Ok(Some(Timeline {
            start: start_time,
            end: end_time,
            position: position.clamp(start_time, end_time),
            seek_start,
            seek_end,
            seekable,
        }))
    })()
    .ok()
    .flatten();
    if timeline.is_some() {
        metadata.rate = Some(if playing == Some(true) { rate } else { 0.0 });
        metadata.timeline = timeline;
    }
    Ok(metadata)
}

async fn send_transport(session: &Session, command: Command) -> Result<bool> {
    let operation = (|| -> windows::core::Result<_> {
        let playback = session.GetPlaybackInfo()?;
        let controls = playback.Controls()?;
        let operation = match command {
            Command::Next if controls.IsNextEnabled()? => Session::TrySkipNextAsync,
            Command::Previous if controls.IsPreviousEnabled()? => Session::TrySkipPreviousAsync,
            Command::Play if controls.IsPlayPauseToggleEnabled()? => {
                Session::TryTogglePlayPauseAsync
            }
            Command::Play
                if playback.PlaybackStatus()? == Status::Playing
                    && controls.IsPauseEnabled()? =>
            {
                Session::TryPauseAsync
            }
            Command::Play if stopped(playback.PlaybackStatus()?) && controls.IsPlayEnabled()? => {
                Session::TryPlayAsync
            }
            _ => return Ok(None),
        };
        Ok(Some(operation))
    })();
    match operation {
        Ok(Some(operation)) => wait(operation(session)).await,
        Ok(None) | Err(_) => Ok(false),
    }
}

fn media_key(command: Command) -> Result<()> {
    let key = match command {
        Command::Play => VK_MEDIA_PLAY_PAUSE,
        Command::Previous => VK_MEDIA_PREV_TRACK,
        Command::Next => VK_MEDIA_NEXT_TRACK,
    };
    let input = |flags| INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: key,
                dwFlags: flags,
                ..Default::default()
            },
        },
    };
    let size = size_of::<INPUT>() as i32;
    let up = input(KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP);
    // Send down and up together so another input cannot slip between them.
    match unsafe { SendInput(&[input(KEYEVENTF_EXTENDEDKEY), up], size) } {
        2 => Ok(()),
        1 => {
            unsafe { SendInput(&[up], size) };
            Err(Error::Windows)
        }
        _ => Err(Error::Windows),
    }
}

type ArtReader = (
    AgileReference<IRandomAccessStreamWithContentType>,
    DataReader,
    u32,
);

fn prepare_artwork(stream: IRandomAccessStreamWithContentType) -> Result<Option<ArtReader>> {
    let result = (|| {
        let size = stream.Size()?;
        if !(1..=MAX_ART_BYTES).contains(&size) {
            return Ok(None);
        }
        let reader = DataReader::CreateDataReader(&stream.GetInputStreamAt(0)?)?;
        Ok(Some((AgileReference::new(&stream)?, reader, size as u32)))
    })();
    if !matches!(&result, Ok(Some(_))) {
        let _ = stream.Close();
    }
    result
}

async fn read_artwork(reader: &DataReader, size: u32) -> Result<Option<Vec<u8>>> {
    let result = async {
        if wait(reader.LoadAsync(size)).await? != size {
            return Ok(None);
        }
        let mut data = vec![0; size as usize];
        reader.ReadBytes(&mut data)?;
        Ok(Some(data))
    }
    .await;
    let _ = reader.Close();
    result
}

fn artwork_type(data: &[u8]) -> Option<&'static str> {
    match data {
        [0x89, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a, ..] => Some("image/png"),
        [0xff, 0xd8, 0xff, ..] => Some("image/jpeg"),
        data if data.starts_with(b"GIF87a") || data.starts_with(b"GIF89a") => Some("image/gif"),
        data if data.starts_with(b"RIFF") && data.get(8..12) == Some(b"WEBP") => Some("image/webp"),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::{
        Storage::Streams::{DataWriter, InMemoryRandomAccessStream, RandomAccessStreamReference},
        Win32::System::WinRT::{RO_INIT_MULTITHREADED, RoInitialize, RoUninitialize},
    };

    #[tokio::test]
    async fn resumes_a_retained_handle_without_enumerating_sessions() {
        let result = resume_with(
            async || Ok(true),
            async || panic!("a working paused handle must not depend on the session list"),
        )
        .await;
        assert!(result.is_ok());
    }

    #[tokio::test]
    async fn tries_a_replacement_after_the_retained_handle_goes_stale() {
        let result = resume_with(async || Err(Error::Windows), async || Ok(true)).await;
        assert!(result.is_ok());
        let no_match = resume_with(async || Err(Error::Windows), async || Ok(false)).await;
        assert!(matches!(no_match, Err(Error::Conflict(PAUSE_UNAVAILABLE))));
    }

    #[tokio::test]
    async fn does_not_send_another_command_when_resume_times_out() {
        let result = resume_with(
            async || Err(Error::Timeout),
            async || panic!("Windows may already have accepted the timed-out command"),
        )
        .await;
        assert!(matches!(result, Err(Error::Timeout)));
    }

    #[tokio::test]
    async fn keeps_the_conflict_when_the_retained_player_changed_tracks() {
        let result = resume_with(
            async || Err(Error::Conflict(PAUSE_CHANGED)),
            async || panic!("a known change is not a lost Windows handle"),
        )
        .await;
        assert!(matches!(result, Err(Error::Conflict(PAUSE_CHANGED))));
    }

    #[test]
    fn replacement_requires_one_verified_track_match() {
        let matched = || Some("paused-track".to_owned());
        assert_eq!(
            unique_track_match(
                "paused-track",
                [(1, Some("other-track".into())), (2, matched())]
            ),
            Some(2)
        );
        assert_eq!(
            unique_track_match("paused-track", [(1, matched()), (2, matched())]),
            None
        );
        assert_eq!(
            unique_track_match("paused-track", [(1, None), (2, matched())]),
            None
        );
        assert_eq!(
            unique_track_match("paused-track", [(1, Some("other-track".into()))]),
            None
        );
    }

    #[test]
    fn identifies_supported_artwork_from_bytes() {
        for (data, mime) in [
            (&b"\x89PNG\r\n\x1a\n"[..], "image/png"),
            (&b"\xff\xd8\xff"[..], "image/jpeg"),
            (&b"GIF87a"[..], "image/gif"),
            (&b"GIF89a"[..], "image/gif"),
            (&b"RIFF\x00\x00\x00\x00WEBP"[..], "image/webp"),
        ] {
            assert_eq!(artwork_type(data), Some(mime));
        }
        assert_eq!(artwork_type(b"RIFF"), None);
        assert_eq!(artwork_type(b"<svg>"), None);
    }

    #[test]
    fn empty_metadata_matches_the_browser_contract() {
        assert_eq!(serde_json::to_string(&Metadata::default()).unwrap(), "{}");
    }

    #[tokio::test]
    async fn reads_exact_artwork_bytes_through_winrt() {
        unsafe { RoInitialize(RO_INIT_MULTITHREADED) }.unwrap();
        {
            let image = b"\x89PNG\r\n\x1a\nMediaRemote";
            let memory = InMemoryRandomAccessStream::new().unwrap();
            let writer =
                DataWriter::CreateDataWriter(&memory.GetOutputStreamAt(0).unwrap()).unwrap();
            writer.WriteBytes(image).unwrap();
            assert_eq!(
                writer.StoreAsync().unwrap().await.unwrap() as usize,
                image.len()
            );
            writer.DetachStream().unwrap();
            let reference = RandomAccessStreamReference::CreateFromStream(&memory).unwrap();
            let stream = reference.OpenReadAsync().unwrap().await.unwrap();
            let (stream, reader, size) = prepare_artwork(stream).ok().flatten().unwrap();
            assert_eq!(
                read_artwork(&reader, size).await.ok().flatten().unwrap(),
                image
            );
            stream.resolve().unwrap().Close().unwrap();
        }
        unsafe { RoUninitialize() };
    }
}
