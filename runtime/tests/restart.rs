use loki_runtime::config::Config;
use loki_runtime::http;
use loki_runtime::supervisor::{lock, new_shared, python_orch::Orchestrator};
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const FAKE_SERVER: &str = r#"
import http.server, sys

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
"#;

struct StopOnDrop<'a>(&'a AtomicBool);

impl Drop for StopOnDrop<'_> {
    fn drop(&mut self) {
        self.0.store(true, Ordering::SeqCst);
    }
}

fn python3_available() -> bool {
    std::process::Command::new("python3")
        .arg("--version")
        .output()
        .is_ok()
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

fn wait_until(timeout: Duration, mut done: impl FnMut() -> bool) -> Option<Duration> {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if done() {
            return Some(start.elapsed());
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    None
}

#[test]
fn killed_server_is_restarted_and_healthy_again_quickly() {
    if !python3_available() {
        eprintln!("python3 not available; skipping");
        return;
    }
    let dir = std::env::temp_dir().join(format!("loki-runtime-test-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("fake_server.py"), FAKE_SERVER).unwrap();

    let port = free_port();
    let cmd = vec![
        "python3".to_string(),
        "fake_server.py".to_string(),
        port.to_string(),
    ];
    let cfg = Config::new(port, dir.clone(), cmd, dir.join("runtime.sock"), false);
    let shared = new_shared();
    let stop = AtomicBool::new(false);

    std::thread::scope(|scope| {
        scope.spawn(|| Orchestrator::new(&cfg, &shared).run(&stop));
        let _stop_on_exit = StopOnDrop(&stop);

        let healthy = |generation: u64| {
            let status = lock(&shared);
            status.orchestration.state == "healthy" && status.orchestration.generation == generation
        };
        assert!(
            wait_until(Duration::from_secs(15), || healthy(1)).is_some(),
            "server never became healthy"
        );
        let pid = lock(&shared).orchestration.pid.expect("pid while healthy");

        // SAFETY: SIGKILL to the fake server this test spawned.
        unsafe { libc::kill(pid as libc::pid_t, libc::SIGKILL) };
        let recovered = wait_until(Duration::from_secs(10), || {
            healthy(2)
                && matches!(
                    http::tcp(port, "GET", "/health", None, None, Duration::from_secs(1)),
                    Ok((200, _))
                )
        });
        let elapsed = recovered.expect("server was not restarted");
        assert!(elapsed < Duration::from_secs(3), "restart took {elapsed:?}");
        assert_eq!(lock(&shared).orchestration.restarts, 1);
    });

    assert!(
        http::tcp(
            port,
            "GET",
            "/health",
            None,
            None,
            Duration::from_millis(300)
        )
        .is_err(),
        "server left running"
    );
    let _ = std::fs::remove_dir_all(&dir);
}
