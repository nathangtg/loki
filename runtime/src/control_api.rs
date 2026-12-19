use crate::config::Config;
use crate::supervisor::{lock, Shared};
use crate::{http, log};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

const MAX_REQUEST_HEAD_BYTES: usize = 4096;
const IO_TIMEOUT: Duration = Duration::from_secs(2);

/// Binds the 0600 status socket, refusing to start if another instance already owns it.
pub fn bind(cfg: &Config) -> io::Result<UnixListener> {
    bind_unix(&cfg.sock_path)
}

/// Binds a non-blocking 0600 Unix socket in a 0700 directory, replacing a stale file but never a live one.
pub fn bind_unix(path: &Path) -> io::Result<UnixListener> {
    if let Some(parent) = path.parent() {
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(parent)?;
    }
    if path.exists() {
        if http::unix(path, "GET", "/health", IO_TIMEOUT).is_ok() {
            return Err(io::Error::new(
                io::ErrorKind::AddrInUse,
                "loki-runtime is already running",
            ));
        }
        std::fs::remove_file(path)?;
    }
    let listener = UnixListener::bind(path)?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    listener.set_nonblocking(true)?;
    Ok(listener)
}

pub fn serve(listener: UnixListener, cfg: &Config, shared: &Shared, stop: &AtomicBool) {
    std::thread::scope(|scope| {
        while !stop.load(Ordering::Relaxed) {
            match listener.accept() {
                Ok((stream, _)) => {
                    scope.spawn(move || {
                        if let Err(err) = handle(stream, shared) {
                            log!("control connection failed: {err}");
                        }
                    });
                }
                Err(err) if err.kind() == io::ErrorKind::WouldBlock => {
                    std::thread::sleep(Duration::from_millis(50))
                }
                Err(err) => {
                    log!("control socket accept failed: {err}");
                    std::thread::sleep(Duration::from_millis(200));
                }
            }
        }
    });
    let _ = std::fs::remove_file(&cfg.sock_path);
}

fn respond(stream: &mut UnixStream, code: u16, reason: &str, body: &str) -> io::Result<()> {
    write!(
        stream,
        "HTTP/1.1 {code} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

fn handle(mut stream: UnixStream, shared: &Shared) -> io::Result<()> {
    stream.set_nonblocking(false)?;
    stream.set_read_timeout(Some(IO_TIMEOUT))?;
    stream.set_write_timeout(Some(IO_TIMEOUT))?;

    let mut head = Vec::new();
    let mut chunk = [0u8; 512];
    while !head.windows(4).any(|w| w == b"\r\n\r\n") && head.len() < MAX_REQUEST_HEAD_BYTES {
        let n = stream.read(&mut chunk)?;
        if n == 0 {
            break;
        }
        head.extend_from_slice(&chunk[..n]);
    }
    let text = String::from_utf8_lossy(&head);
    let mut parts = text.lines().next().unwrap_or("").split_whitespace();
    match (parts.next(), parts.next()) {
        (Some("GET"), Some("/health")) => respond(&mut stream, 200, "OK", r#"{"status":"ok"}"#),
        (Some("GET"), Some("/status")) => {
            let body = serde_json::to_string(&*lock(shared)).unwrap_or_else(|_| "{}".into());
            respond(&mut stream, 200, "OK", &body)
        }
        _ => respond(
            &mut stream,
            404,
            "Not Found",
            r#"{"status":"error","message":"Not found"}"#,
        ),
    }
}
