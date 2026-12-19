use loki_runtime::config::Config;
use loki_runtime::control_api::bind_unix;
use loki_runtime::http;
use loki_runtime::router::Router;
use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const FAKE_LLAMA_SERVER: &str = r#"#!/usr/bin/env python3
import http.server, json, os, socketserver, sys, time

args = sys.argv[1:]
if "--help" in args:
    print("-fa, --flash-attn [on|off|auto]  set Flash Attention use")
    sys.exit(0)
host = args[args.index("--host") + 1]
assert host.endswith(".sock"), "workers must listen on a unix socket"
embedding = "--embeddings" in args


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def address_string(self):
        return "uds"

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404, {"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if embedding and self.path == "/v1/embeddings":
            self.reply(200, {"data": [{"index": i, "embedding": [3.0, 4.0]} for i, _ in enumerate(body["input"])]})
        elif not embedding and self.path == "/v1/chat/completions":
            text = body["messages"][-1]["content"]
            if text == "crash":
                os._exit(1)
            if text == "slow":
                time.sleep(1.0)
            self.reply(200, {
                "choices": [{"message": {"role": "assistant", "content": "echo:" + text}, "finish_reason": "stop"}],
                "timings": {"prompt_ms": 12.5, "predicted_ms": 30.0, "cache_n": 7, "prompt_n": 3},
                "seen": {"grammar": body.get("grammar"), "cache_prompt": body.get("cache_prompt"), "stream": body.get("stream")},
                "args": args,
            })
        else:
            self.reply(404, {})


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("uds", 0)


if os.path.exists(host):
    os.unlink(host)
Server(host, Handler).serve_forever()
"#;

struct Env {
    dir: PathBuf,
    router_sock: PathBuf,
    model: PathBuf,
}

impl Drop for Env {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn python3_available() -> bool {
    std::process::Command::new("python3")
        .arg("--version")
        .output()
        .is_ok()
}

fn setup(name: &str) -> (Env, Config) {
    let dir = PathBuf::from("/tmp").join(format!("loki-rt-{name}-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let binary = dir.join("llama-server");
    std::fs::write(&binary, FAKE_LLAMA_SERVER).unwrap();
    std::fs::set_permissions(&binary, std::fs::Permissions::from_mode(0o755)).unwrap();
    let model = dir.join("model.gguf");
    std::fs::write(&model, b"GGUF").unwrap();

    let mut cfg = Config::new(0, dir.clone(), vec![], dir.join("runtime.sock"), false);
    cfg.llama_server = Some(binary);
    cfg.worker_startup_timeout = Duration::from_secs(20);
    let router_sock = cfg.infer_sock.clone();
    (
        Env {
            dir,
            router_sock,
            model,
        },
        cfg,
    )
}

fn call(env: &Env, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
    let text = body.map(|b| b.to_string());
    let (code, raw) = http::unix_json(
        &env.router_sock,
        method,
        path,
        text.as_deref(),
        Duration::from_secs(30),
    )
    .expect("router reachable");
    (code, serde_json::from_str(&raw).unwrap_or(Value::Null))
}

fn chat(env: &Env, content: &str) -> (u16, Value) {
    call(
        env,
        "POST",
        "/v1/chat/completions",
        Some(json!({
            "messages": [{"role": "user", "content": content}],
            "grammar": "root ::= \"ok\"",
            "loki_worker": {"model_path": env.model, "n_ctx": 2048, "n_batch": 256},
        })),
    )
}

fn pid_alive(pid: u64) -> bool {
    // SAFETY: signal 0 only checks that the process exists.
    unsafe { libc::kill(pid as libc::pid_t, 0) == 0 }
}

fn worker_state(env: &Env, name: &str) -> Value {
    call(env, "GET", "/v1/status", None).1["workers"][name].clone()
}

fn run_router(cfg: &Config, check: impl FnOnce(&Router)) {
    let router = Router::new(cfg);
    let listener = bind_unix(&cfg.infer_sock).unwrap();
    let stop = AtomicBool::new(false);
    std::thread::scope(|scope| {
        scope.spawn(|| router.serve(listener, &stop));
        struct Stop<'a>(&'a AtomicBool);
        impl Drop for Stop<'_> {
            fn drop(&mut self) {
                self.0.store(true, Ordering::SeqCst);
            }
        }
        let _guard = Stop(&stop);
        check(&router);
    });
}

fn wait_for(timeout: Duration, mut done: impl FnMut() -> bool) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if done() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    false
}

#[test]
fn chat_starts_the_worker_lazily_and_reports_telemetry() {
    if !python3_available() {
        return;
    }
    let (env, cfg) = setup("chat");
    run_router(&cfg, |_| {
        assert_eq!(worker_state(&env, "llm")["state"], "sleeping");

        let (code, body) = chat(&env, "hello");
        assert_eq!(code, 200, "{body}");
        assert_eq!(body["choices"][0]["message"]["content"], "echo:hello");
        assert_eq!(
            body["telemetry"],
            json!({"prompt_eval_ms": 12.5, "eval_ms": 30.0, "tokens_cached": 7, "tokens_evaluated": 3})
        );
        assert_eq!(body["seen"]["grammar"], "root ::= \"ok\"");
        assert_eq!(body["seen"]["cache_prompt"], true);
        assert_eq!(body["seen"]["stream"], false);
        let args = body["args"].to_string();
        assert!(args.contains("--cache-type-k") && args.contains("q8_0") && args.contains("-ngl"));
        assert!(args.contains("llm.sock") && args.contains("--flash-attn"));

        let state = worker_state(&env, "llm");
        assert_eq!(
            (state["state"].as_str(), state["in_flight"].as_u64()),
            (Some("ready"), Some(0))
        );
        let sock = env.dir.join("llm.sock");
        let mode = std::fs::metadata(&sock).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
    });
}

#[test]
fn embeddings_use_their_own_worker_and_evict_returns_the_process() {
    if !python3_available() {
        return;
    }
    let (env, cfg) = setup("embed");
    run_router(&cfg, |router| {
        let (code, body) = call(
            &env,
            "POST",
            "/v1/embeddings",
            Some(json!({
                "input": ["a", "b"],
                "loki_worker": {"model_path": env.model, "n_ctx": 512, "n_batch": 512},
            })),
        );
        assert_eq!(code, 200, "{body}");
        assert_eq!(body["data"].as_array().unwrap().len(), 2);
        assert_eq!(worker_state(&env, "llm")["state"], "sleeping");

        let pid = worker_state(&env, "embeddings")["pid"].as_u64().unwrap();
        assert!(pid_alive(pid));
        assert!(router.model_states()[&loki_runtime::hardware::policy::Target::Embeddings].loaded);

        let (code, body) = call(
            &env,
            "POST",
            "/v1/evict",
            Some(json!({"targets": ["embeddings"]})),
        );
        assert_eq!(
            (code, &body["results"]["embeddings"]),
            (200, &json!("evicted"))
        );
        assert!(
            wait_for(Duration::from_secs(5), || !pid_alive(pid)),
            "worker process should exit"
        );
        assert_eq!(worker_state(&env, "embeddings")["state"], "sleeping");
        assert!(!Path::new(&env.dir.join("embed.sock")).exists());

        let (_, again) = call(
            &env,
            "POST",
            "/v1/evict",
            Some(json!({"targets": ["embeddings"]})),
        );
        assert_eq!(again["results"]["embeddings"], "not_running");
    });
}

#[test]
fn a_crashed_worker_is_reported_and_restarted_on_the_next_request() {
    if !python3_available() {
        return;
    }
    let (env, cfg) = setup("crash");
    run_router(&cfg, |_| {
        assert_eq!(chat(&env, "hello").0, 200);
        let first_pid = worker_state(&env, "llm")["pid"].as_u64().unwrap();

        assert_eq!(chat(&env, "crash").0, 502);
        // Status reaps the dead child, so poll it rather than the (zombie) pid.
        assert!(wait_for(Duration::from_secs(5), || {
            worker_state(&env, "llm")["state"] == "restarting"
        }));
        assert!(!pid_alive(first_pid));

        let (code, body) = chat(&env, "again");
        assert_eq!(code, 200, "{body}");
        let state = worker_state(&env, "llm");
        assert_eq!(state["state"], "ready");
        assert_eq!(state["restarts"], 1);
        assert_ne!(state["pid"].as_u64().unwrap(), first_pid);
    });
}

#[test]
fn evicting_a_busy_worker_is_refused() {
    if !python3_available() {
        return;
    }
    let (env, cfg) = setup("busy");
    run_router(&cfg, |_| {
        assert_eq!(chat(&env, "warm").0, 200);
        std::thread::scope(|scope| {
            let slow = scope.spawn(|| chat(&env, "slow"));
            assert!(wait_for(Duration::from_secs(5), || worker_state(
                &env, "llm"
            )["in_flight"]
                == 1));
            let (code, body) = call(&env, "POST", "/v1/evict", Some(json!({"targets": ["llm"]})));
            assert_eq!((code, body["status"].as_str()), (409, Some("busy")));
            assert_eq!(slow.join().unwrap().0, 200);
        });
        let (code, _) = call(&env, "POST", "/v1/evict", Some(json!({"targets": ["llm"]})));
        assert_eq!(code, 200);
    });
}

#[test]
fn invalid_requests_are_rejected_without_starting_a_worker() {
    if !python3_available() {
        return;
    }
    let (env, cfg) = setup("invalid");
    run_router(&cfg, |_| {
        let bad_model = json!({"messages": [], "loki_worker": {"model_path": "/etc/passwd"}});
        assert_eq!(
            call(&env, "POST", "/v1/chat/completions", Some(bad_model)).0,
            400
        );
        let missing_spec = json!({"messages": []});
        assert_eq!(
            call(&env, "POST", "/v1/chat/completions", Some(missing_spec)).0,
            400
        );
        assert_eq!(
            call(&env, "POST", "/v1/evict", Some(json!({"targets": ["tts"]}))).0,
            400
        );
        assert_eq!(call(&env, "GET", "/nope", None).0, 404);
        assert_eq!(worker_state(&env, "llm")["state"], "sleeping");
    });
}

#[test]
fn a_missing_llama_server_is_a_clear_503() {
    let (env, mut cfg) = setup("nobin");
    cfg.llama_server = Some(env.dir.join("does-not-exist"));
    run_router(&cfg, |_| {
        let (code, body) = chat(&env, "hello");
        assert_eq!(
            (code, body["code"].as_str()),
            (503, Some("llama_server_missing"))
        );
    });
}
