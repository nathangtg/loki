use loki_runtime::config::{self, Config};
use loki_runtime::router::Router;
use loki_runtime::supervisor::{new_shared, python_orch::Orchestrator};
use loki_runtime::{control_api, http, log, monitor};
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

static SIGNALLED: AtomicBool = AtomicBool::new(false);

extern "C" fn on_signal(_: libc::c_int) {
    SIGNALLED.store(true, Ordering::SeqCst);
}

fn serve() -> ExitCode {
    let cfg = match Config::from_env() {
        Ok(cfg) => cfg,
        Err(err) => {
            log!("configuration error: {err}");
            return ExitCode::from(2);
        }
    };
    let listener = match control_api::bind(&cfg) {
        Ok(listener) => listener,
        Err(err) => {
            log!("cannot open {}: {err}", cfg.sock_path.display());
            return ExitCode::FAILURE;
        }
    };
    let infer_listener = match control_api::bind_unix(&cfg.infer_sock) {
        Ok(listener) => listener,
        Err(err) => {
            log!("cannot open {}: {err}", cfg.infer_sock.display());
            return ExitCode::FAILURE;
        }
    };
    let handler = on_signal as extern "C" fn(libc::c_int) as libc::sighandler_t;
    // SAFETY: the handler only stores to an atomic, which is async-signal-safe.
    unsafe {
        libc::signal(libc::SIGTERM, handler);
        libc::signal(libc::SIGINT, handler);
    }

    let shared = new_shared();
    let stop = AtomicBool::new(false);
    let router = Router::new(&cfg);
    log!(
        "supervising orchestration on 127.0.0.1:{} (status socket {}, inference socket {})",
        cfg.port,
        cfg.sock_path.display(),
        cfg.infer_sock.display()
    );
    std::thread::scope(|scope| {
        scope.spawn(|| control_api::serve(listener, &cfg, &shared, &stop));
        scope.spawn(|| router.serve(infer_listener, &stop));
        scope.spawn(|| monitor::run(&cfg, &shared, &stop, Some(&router)));
        scope.spawn(|| Orchestrator::new(&cfg, &shared).run(&stop));
        while !SIGNALLED.load(Ordering::SeqCst) {
            std::thread::sleep(Duration::from_millis(100));
        }
        log!("shutting down");
        stop.store(true, Ordering::SeqCst);
    });
    ExitCode::SUCCESS
}

fn status() -> ExitCode {
    let sock = match config::sock_path_from_env() {
        Ok(path) => path,
        Err(err) => return fail(&err),
    };
    match http::unix(&sock, "GET", "/status", Duration::from_secs(2)) {
        Ok((200, body)) => {
            let pretty = serde_json::from_str::<serde_json::Value>(&body)
                .and_then(|v| serde_json::to_string_pretty(&v))
                .unwrap_or(body);
            println!("{pretty}");
            ExitCode::SUCCESS
        }
        Ok((code, _)) => fail(&format!("unexpected HTTP {code}")),
        Err(_) => fail("loki-runtime is not running"),
    }
}

fn fail(message: &str) -> ExitCode {
    eprintln!("{message}");
    ExitCode::FAILURE
}

fn main() -> ExitCode {
    match std::env::args().nth(1).as_deref() {
        Some("serve") => serve(),
        Some("status") => status(),
        _ => {
            eprintln!("usage: loki-runtime <serve|status>");
            ExitCode::from(2)
        }
    }
}
