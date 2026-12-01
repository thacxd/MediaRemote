use crate::{
    audio,
    config::{PORT, Shared},
    media::{self, Client, Media},
};
use bytes::Bytes;
use http_body_util::Full;
use hyper::{
    HeaderMap, Method, Request, Response, StatusCode, body::Incoming, header, server::conn::http1,
    service::service_fn,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use serde::Serialize;
use serde_json::json;
use socket2::{Domain, Protocol, Socket, Type};
use std::{
    convert::Infallible,
    io,
    net::{Ipv4Addr, SocketAddr, SocketAddrV4},
    os::windows::io::AsRawSocket,
    sync::Arc,
    time::Duration,
};
use tokio::{
    net::TcpListener,
    sync::{Mutex, Semaphore},
};
use windows::Win32::Networking::WinSock::{
    SO_EXCLUSIVEADDRUSE, SOCKET, SOCKET_ERROR, SOL_SOCKET, WSAGetLastError, setsockopt,
};

type Reply = Response<Full<Bytes>>;

struct App {
    access: Shared,
    media: Media,
    audio: Arc<Mutex<()>>,
    page: Bytes,
    csp: header::HeaderValue,
}

pub fn bind() -> io::Result<std::net::TcpListener> {
    let socket = Socket::new(Domain::IPV4, Type::STREAM, Some(Protocol::TCP))?;
    // Prevent a second process from sharing the listener on Windows.
    let result = unsafe {
        setsockopt(
            SOCKET(socket.as_raw_socket() as usize),
            SOL_SOCKET,
            SO_EXCLUSIVEADDRUSE,
            Some(&1i32.to_ne_bytes()),
        )
    };
    if result == SOCKET_ERROR {
        return Err(io::Error::from_raw_os_error(unsafe { WSAGetLastError() }.0));
    }
    socket.set_nonblocking(true)?;
    socket.bind(&SocketAddrV4::new(Ipv4Addr::UNSPECIFIED, PORT).into())?;
    socket.listen(128)?;
    Ok(socket.into())
}

pub async fn serve(listener: TcpListener, access: Shared, nonce: String) {
    let csp = format!(
        "default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; \
         connect-src 'self'; img-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'"
    );
    let app = Arc::new(App {
        access,
        media: Media::new(),
        audio: Arc::new(Mutex::new(())),
        page: Bytes::from(include_str!("remote.html").replace("@nonce@", &nonce)),
        csp: header::HeaderValue::from_str(&csp).expect("ASCII content policy"),
    });
    let capacity = Arc::new(Semaphore::new(96));
    loop {
        let (stream, peer) = match listener.accept().await {
            Ok(pair) => pair,
            Err(_) => {
                tokio::time::sleep(Duration::from_millis(100)).await;
                continue;
            }
        };
        let (SocketAddr::V4(peer), Ok(SocketAddr::V4(local))) = (peer, stream.local_addr()) else {
            continue;
        };
        if !app.access.read().unwrap().admits(*local.ip(), *peer.ip()) {
            continue;
        }
        let Ok(permit) = capacity.clone().try_acquire_owned() else {
            continue;
        };
        let _ = stream.set_nodelay(true);
        let app = app.clone();
        let host = local.to_string();
        let origin = format!("http://{host}");
        tokio::spawn(async move {
            let _permit = permit;
            let handler = service_fn(|request| async {
                let reply = if app.access.read().unwrap().admits(*local.ip(), *peer.ip()) {
                    app.handle(request, &host, &origin).await
                } else {
                    let mut reply =
                        text(StatusCode::FORBIDDEN, "This device is no longer allowed.");
                    reply.headers_mut().insert(
                        header::CONNECTION,
                        header::HeaderValue::from_static("close"),
                    );
                    reply
                };
                Ok::<_, Infallible>(reply)
            });
            let _ = http1::Builder::new()
                .timer(TokioTimer::new())
                .header_read_timeout(Duration::from_secs(12))
                .max_headers(40)
                .max_buf_size(16 * 1024)
                .serve_connection(TokioIo::new(stream), handler)
                .await;
        });
    }
}

fn reply(status: StatusCode, data: impl Into<Bytes>, mime: &'static str) -> Reply {
    let mut reply = Response::new(Full::new(data.into()));
    *reply.status_mut() = status;
    let headers = reply.headers_mut();
    headers.insert(
        header::CACHE_CONTROL,
        header::HeaderValue::from_static("no-store"),
    );
    headers.insert(
        header::REFERRER_POLICY,
        header::HeaderValue::from_static("no-referrer"),
    );
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        header::HeaderValue::from_static("nosniff"),
    );
    if status != StatusCode::NO_CONTENT {
        headers.insert(header::CONTENT_TYPE, header::HeaderValue::from_static(mime));
    }
    reply
}

fn text(status: StatusCode, data: impl Into<Bytes>) -> Reply {
    reply(status, data, "text/plain; charset=utf-8")
}

fn json_response(status: StatusCode, data: &impl Serialize) -> Reply {
    match serde_json::to_vec(data) {
        Ok(data) => reply(status, data, "application/json"),
        Err(_) => text(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Could not encode the response.",
        ),
    }
}

fn no_content() -> Reply {
    text(StatusCode::NO_CONTENT, Bytes::new())
}

fn media_error(error: media::Error, unavailable: &'static str) -> Reply {
    match error {
        media::Error::Windows | media::Error::Timeout => {
            text(StatusCode::SERVICE_UNAVAILABLE, unavailable)
        }
        media::Error::Conflict(message) => text(StatusCode::CONFLICT, message),
        media::Error::Changing => text(
            StatusCode::CONFLICT,
            "Waiting for the selected player to change tracks.",
        ),
    }
}

fn single<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    let values = headers.get_all(name);
    let mut items = values.iter();
    let first = items.next()?;
    if items.next().is_some() {
        return None;
    }
    first.to_str().ok()
}

fn is_hex(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

fn decimal(value: &str, max_digits: usize) -> bool {
    !value.is_empty()
        && value.len() <= max_digits
        && value.bytes().all(|byte| byte.is_ascii_digit())
}

fn access_headers<'a>(
    headers: &'a HeaderMap,
    host: &str,
    origin: &str,
    post: bool,
) -> Result<Client<'a>, (StatusCode, &'static str)> {
    if single(headers, "host") != Some(host) {
        return Err((StatusCode::FORBIDDEN, "Use the PC's local IPv4 address."));
    }
    if post
        && (single(headers, "origin") != Some(origin)
            || single(headers, "x-media-remote") != Some("1"))
    {
        return Err((StatusCode::FORBIDDEN, "Same-origin requests only."));
    }
    if headers.contains_key("transfer-encoding")
        || (headers.contains_key("content-length")
            && single(headers, "content-length") != Some("0"))
    {
        return Err((StatusCode::BAD_REQUEST, "Expected an empty request."));
    }
    let id = single(headers, "x-media-client").filter(|id| is_hex(id, 32));
    let source = single(headers, "x-media-source");
    if (source.is_none() && headers.contains_key("x-media-source"))
        || source.is_some_and(|source| !source.is_empty() && (id.is_none() || !is_hex(source, 32)))
    {
        return Err((StatusCode::BAD_REQUEST, "Invalid media source."));
    }
    let resume = id.is_some() && single(headers, "x-media-resume") == Some("1");
    Ok(Client {
        id,
        source: source.filter(|source| !source.is_empty()),
        resume,
    })
}

impl App {
    async fn handle(&self, request: Request<Incoming>, host: &str, origin: &str) -> Reply {
        let post = request.method() == Method::POST;
        if !post && request.method() != Method::GET {
            let mut reply = text(StatusCode::METHOD_NOT_ALLOWED, "Use GET or POST.");
            reply
                .headers_mut()
                .insert(header::ALLOW, header::HeaderValue::from_static("GET, POST"));
            return reply;
        }
        let client = match access_headers(request.headers(), host, origin, post) {
            Ok(client) => client,
            Err((status, message)) => return text(status, message),
        };
        if request.uri().authority().is_some()
            || request.uri().scheme().is_some()
            || request.uri().query().is_some()
        {
            return text(StatusCode::NOT_FOUND, "Unknown command.");
        }
        let path = request.uri().path();
        match (post, path) {
            (false, "/") => {
                let mut reply = reply(
                    StatusCode::OK,
                    self.page.clone(),
                    "text/html; charset=utf-8",
                );
                reply
                    .headers_mut()
                    .insert(header::CONTENT_SECURITY_POLICY, self.csp.clone());
                reply.headers_mut().insert(
                    header::X_FRAME_OPTIONS,
                    header::HeaderValue::from_static("DENY"),
                );
                reply
            }
            (false, "/sessions") => match self.media.sessions().await {
                Ok(data) => json_response(StatusCode::OK, &data),
                Err(error) => media_error(error, "Windows media sessions unavailable."),
            },
            (false, "/now-playing" | "/track") => match self.media.now_playing(client).await {
                Ok(data) if path == "/track" => text(StatusCode::OK, data.label()),
                Ok(data) => json_response(StatusCode::OK, &data),
                Err(media::Error::Changing) => {
                    json_response(StatusCode::ACCEPTED, &json!({"changingTrack": true}))
                }
                Err(media::Error::Windows | media::Error::Timeout) if path == "/track" => {
                    text(StatusCode::OK, "")
                }
                Err(error) => media_error(error, "Windows media session unavailable."),
            },
            (true, "/previous" | "/play" | "/next") => {
                let command = match path {
                    "/previous" => media::Command::Previous,
                    "/next" => media::Command::Next,
                    _ => media::Command::Play,
                };
                match self.media.transport(client, command).await {
                    Ok(data)
                        if client.id.is_some()
                            && (command == media::Command::Play || data.changing_track) =>
                    {
                        json_response(StatusCode::OK, &data)
                    }
                    Ok(_) => no_content(),
                    Err(error) => {
                        media_error(error, "Windows could not confirm the playback command.")
                    }
                }
            }
            (true, "/select-source") if client.id.is_some() => {
                self.media
                    .clear_pause(client.id.expect("client present"))
                    .await;
                no_content()
            }
            (false, "/volume") => self.audio(audio::Command::Read, true).await,
            (false, "/audio") => self.audio(audio::Command::Read, false).await,
            (true, "/mute") => self.audio(audio::Command::Mute, false).await,
            (true, "/up") => self.audio(audio::Command::Adjust(2), true).await,
            (true, "/down") => self.audio(audio::Command::Adjust(-2), true).await,
            _ => self.parameterized(path, post, client).await,
        }
    }

    async fn parameterized(&self, path: &str, post: bool, client: Client<'_>) -> Reply {
        let mut parts = path.split('/').skip(1);
        match (post, parts.next(), parts.next()) {
            (false, Some("art"), Some(track)) if is_hex(track, 64) => {
                let id = parts.next();
                let source = parts.next();
                if id.is_none_or(|id| is_hex(id, 32))
                    && source.is_none_or(|id| is_hex(id, 32))
                    && parts.next().is_none()
                {
                    if let Ok(Some((mime, data))) = self
                        .media
                        .artwork(
                            track,
                            Client {
                                id,
                                source,
                                resume: false,
                            },
                        )
                        .await
                    {
                        let mut reply = reply(StatusCode::OK, data, mime);
                        reply.headers_mut().insert(
                            header::CACHE_CONTROL,
                            header::HeaderValue::from_static("private, max-age=300"),
                        );
                        return reply;
                    }
                    return text(StatusCode::NOT_FOUND, "Artwork unavailable.");
                }
            }
            (true, Some("seek"), Some(track)) if is_hex(track, 64) => {
                if let Some(position) = parts.next()
                    && decimal(position.strip_prefix('-').unwrap_or(position), 12)
                    && parts.next().is_none()
                    && let Ok(position) = position.parse()
                {
                    return match self.media.seek(client, track, position).await {
                        Ok(true) => no_content(),
                        Ok(false) => text(
                            StatusCode::CONFLICT,
                            "The current player cannot seek to that position.",
                        ),
                        Err(error) => media_error(error, "Windows media session unavailable."),
                    };
                }
            }
            (true, Some("volume"), Some(level)) if decimal(level, 3) && parts.next().is_none() => {
                match level.parse::<u8>() {
                    Ok(level @ 0..=100) => {
                        return self.audio(audio::Command::Set(level), false).await;
                    }
                    _ => return text(StatusCode::BAD_REQUEST, "Volume must be between 0 and 100."),
                }
            }
            _ => {}
        }
        text(StatusCode::NOT_FOUND, "Unknown command.")
    }

    async fn audio(&self, command: audio::Command, legacy: bool) -> Reply {
        let guard = self.audio.clone().lock_owned().await;
        let result = tokio::task::spawn_blocking(move || {
            let _guard = guard;
            audio::state(command)
        })
        .await;
        match result {
            Ok(Ok(audio)) if legacy => text(StatusCode::OK, audio.volume.to_string()),
            Ok(Ok(audio)) => json_response(StatusCode::OK, &audio),
            _ => text(
                StatusCode::SERVICE_UNAVAILABLE,
                "Windows audio unavailable.",
            ),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commands_require_the_socket_origin_and_single_explicit_headers() {
        let host = "127.0.0.1:8765";
        let origin = "http://127.0.0.1:8765";
        let mut headers = HeaderMap::new();
        headers.insert("host", host.parse().unwrap());
        assert!(access_headers(&headers, host, origin, false).is_ok());
        assert_eq!(
            access_headers(&headers, host, origin, true)
                .err()
                .unwrap()
                .0,
            StatusCode::FORBIDDEN
        );
        headers.insert("origin", origin.parse().unwrap());
        headers.insert("x-media-remote", "1".parse().unwrap());
        assert!(access_headers(&headers, host, origin, true).is_ok());
        headers.append("origin", origin.parse().unwrap());
        assert_eq!(
            access_headers(&headers, host, origin, true)
                .err()
                .unwrap()
                .0,
            StatusCode::FORBIDDEN
        );
        headers.remove("origin");
        headers.insert("origin", origin.parse().unwrap());
        headers.insert("content-length", "1".parse().unwrap());
        assert_eq!(
            access_headers(&headers, host, origin, true)
                .err()
                .unwrap()
                .0,
            StatusCode::BAD_REQUEST
        );
        headers.remove("content-length");
        headers.insert("x-media-source", "a".repeat(32).parse().unwrap());
        assert_eq!(
            access_headers(&headers, host, origin, true)
                .err()
                .unwrap()
                .0,
            StatusCode::BAD_REQUEST
        );
    }
}
