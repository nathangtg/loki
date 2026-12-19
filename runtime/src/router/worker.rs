use crate::hardware;
use crate::hardware::policy::{ModelState, Target};
use crate::http;
use crate::supervisor::terminate_group;
use serde::{Deserialize, Serialize};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

const REQUEST_TIMEOUT: Duration = Duration::from_secs(300);
const HEALTH_TIMEOUT: Duration = Duration::from_secs(1);

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Kind {
    Llm,
    Embeddings,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Llm => "llm",
            Kind::Embeddings => "embeddings",
        }
    }

    pub fn from_target(target: Target) -> Option<Kind> {
        match target {
            Target::Llm => Some(Kind::Llm),
            Target::Embeddings => Some(Kind::Embeddings),
            _ => None,
        }
    }

    pub fn from_name(name: &str) -> Option<Kind> {
        [Kind::Llm, Kind::Embeddings]
            .into_iter()
            .find(|k| k.name() == name)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum WorkerState {
    Sleeping,
    Starting,
    Ready,
    Restarting,
}

#[derive(Debug)]
pub enum WorkerError {
    Busy,
    NoBinary,
    StartFailed(String),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EvictResult {
    Evicted,
    NotRunning,
    Busy,
}

impl EvictResult {
    pub fn as_str(self) -> &'static str {
        match self {
            EvictResult::Evicted => "evicted",
            EvictResult::NotRunning => "not_running",
            EvictResult::Busy => "busy",
        }
    }
}

fn d_ctx() -> u32 {
    4096
}
fn d_ngl() -> i32 {
    -1
}
fn d_batch() -> u32 {
    512
}
fn d_kv() -> u32 {
    8
}

/// Everything needed to start a worker. Python verifies the GGUF (strict offline) before sending it.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct WorkerSpec {
    pub model_path: PathBuf,
    #[serde(default = "d_ctx")]
    pub n_ctx: u32,
    #[serde(default = "d_ngl")]
    pub n_gpu_layers: i32,
    #[serde(default = "d_batch")]
    pub n_batch: u32,
    #[serde(default = "d_kv")]
    pub kv_type: u32,
    #[serde(default)]
    pub mlock: bool,
}

pub fn kv_name(kv_type: u32) -> Option<&'static str> {
    Some(match kv_type {
        0 => "f32",
        1 => "f16",
        2 => "q4_0",
        3 => "q4_1",
        6 => "q5_0",
        7 => "q5_1",
        8 => "q8_0",
        _ => return None,
    })
}

impl WorkerSpec {
    pub fn validate(&self) -> Result<(), String> {
        let is_gguf = self
            .model_path
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("gguf"));
        if !self.model_path.is_absolute() || !is_gguf {
            return Err("model_path must be an absolute .gguf path".into());
        }
        if !self.model_path.is_file() {
            return Err("model_path does not exist".into());
        }
        if !(128..=131_072).contains(&self.n_ctx) {
            return Err("n_ctx is out of range".into());
        }
        if !(32..=8192).contains(&self.n_batch) {
            return Err("n_batch is out of range".into());
        }
        if !(-1..=999).contains(&self.n_gpu_layers) {
            return Err("n_gpu_layers is out of range".into());
        }
        if kv_name(self.kv_type).is_none() {
            return Err("kv_type is not supported".into());
        }
        Ok(())
    }
}

/// Per-start settings resolved by the router: binary, flash-attention flags and thermal throttling.
#[derive(Debug, Clone)]
pub struct SpawnEnv {
    pub binary: PathBuf,
    pub flash: Vec<String>,
    pub threads: Option<usize>,
    pub batch_divisor: u32,
    pub startup_timeout: Duration,
}

pub fn build_args(kind: Kind, spec: &WorkerSpec, sock: &Path, env: &SpawnEnv) -> Vec<String> {
    // An embedding model must fit its whole input in one ubatch, so it is never throttled.
    let batch = match kind {
        Kind::Llm => (spec.n_batch / env.batch_divisor.max(1)).max(32),
        Kind::Embeddings => spec.n_batch,
    };
    let mut args: Vec<String> = [
        "-m",
        &spec.model_path.display().to_string(),
        "-c",
        &spec.n_ctx.to_string(),
        "-ngl",
        &spec.n_gpu_layers.to_string(),
        "-b",
        &batch.to_string(),
        "-np",
        "1",
        "--host",
        &sock.display().to_string(),
    ]
    .map(String::from)
    .to_vec();
    match kind {
        Kind::Llm => {
            let kv = kv_name(spec.kv_type).unwrap_or("q8_0");
            args.extend(
                [
                    "--jinja",
                    "--no-webui",
                    "--cache-type-k",
                    kv,
                    "--cache-type-v",
                    kv,
                ]
                .map(String::from),
            );
            args.extend(env.flash.iter().cloned());
        }
        Kind::Embeddings => {
            args.extend(["--embeddings", "-ub", &batch.to_string()].map(String::from));
        }
    }
    if spec.mlock {
        args.push("--mlock".into());
    }
    if let Some(threads) = env.threads {
        args.extend(["-t".to_string(), threads.to_string()]);
    }
    args
}

struct Inner {
    state: WorkerState,
    child: Option<Child>,
    spec: Option<WorkerSpec>,
    last_used: Option<Instant>,
    in_flight: u32,
    restarts: u64,
    last_exit: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct WorkerSnapshot {
    pub state: WorkerState,
    pub pid: Option<u32>,
    pub footprint_mb: Option<f64>,
    pub in_flight: u32,
    pub restarts: u64,
    pub idle_s: Option<f64>,
    pub last_exit: Option<String>,
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

/// Marks a worker that died on its own as `Restarting`; the next request starts it again.
fn reap(g: &mut Inner) {
    let exit = match g.child.as_mut().map(|c| c.try_wait()) {
        Some(Ok(Some(status))) => format!("exited with {status}"),
        Some(Err(err)) => format!("wait failed: {err}"),
        _ => return,
    };
    g.child = None;
    g.spec = None;
    g.state = WorkerState::Restarting;
    g.restarts += 1;
    g.last_exit = Some(exit);
}

pub struct Worker {
    kind: Kind,
    sock: PathBuf,
    // Held while starting or stopping so requests never race a half-started worker. Order: start_lock, then inner.
    start_lock: Mutex<()>,
    inner: Mutex<Inner>,
}

pub struct Lease<'a> {
    worker: &'a Worker,
}

impl Lease<'_> {
    pub fn request(&self, method: &str, path: &str, body: &str) -> std::io::Result<(u16, String)> {
        http::unix_json(&self.worker.sock, method, path, Some(body), REQUEST_TIMEOUT)
    }
}

impl Drop for Lease<'_> {
    fn drop(&mut self) {
        let mut g = lock(&self.worker.inner);
        g.in_flight = g.in_flight.saturating_sub(1);
        g.last_used = Some(Instant::now());
    }
}

impl Worker {
    pub fn new(kind: Kind, sock: PathBuf) -> Self {
        Worker {
            kind,
            sock,
            start_lock: Mutex::new(()),
            inner: Mutex::new(Inner {
                state: WorkerState::Sleeping,
                child: None,
                spec: None,
                last_used: None,
                in_flight: 0,
                restarts: 0,
                last_exit: None,
            }),
        }
    }

    /// Returns a lease on a ready worker running `spec`, starting or replacing the process as needed.
    pub fn acquire(&self, spec: &WorkerSpec, env: &SpawnEnv) -> Result<Lease<'_>, WorkerError> {
        let _start = lock(&self.start_lock);
        let stale: Option<Child> = {
            let mut g = lock(&self.inner);
            reap(&mut g);
            if g.child.is_some() {
                if g.spec.as_ref() == Some(spec) {
                    g.in_flight += 1;
                    return Ok(Lease { worker: self });
                }
                if g.in_flight > 0 {
                    return Err(WorkerError::Busy);
                }
                g.state = WorkerState::Sleeping;
                g.spec = None;
                g.child.take()
            } else {
                None
            }
        };
        if let Some(mut child) = stale {
            terminate_group(&mut child);
        }

        let _ = std::fs::remove_file(&self.sock);
        let child = Command::new(&env.binary)
            .args(build_args(self.kind, spec, &self.sock, env))
            .stdin(Stdio::null())
            .process_group(0)
            .spawn()
            .map_err(|e| WorkerError::StartFailed(format!("cannot start llama-server: {e}")))?;
        {
            let mut g = lock(&self.inner);
            g.child = Some(child);
            g.spec = Some(spec.clone());
            g.state = WorkerState::Starting;
        }

        let deadline = Instant::now() + env.startup_timeout;
        let outcome: Result<(), String> = loop {
            {
                let mut g = lock(&self.inner);
                if let Some(Ok(Some(status))) = g.child.as_mut().map(|c| c.try_wait()) {
                    break Err(format!("llama-server exited during startup ({status})"));
                }
            }
            if matches!(
                http::unix_json(&self.sock, "GET", "/health", None, HEALTH_TIMEOUT),
                Ok((200, _))
            ) {
                break Ok(());
            }
            if Instant::now() >= deadline {
                break Err("timed out waiting for llama-server to load the model".into());
            }
            std::thread::sleep(Duration::from_millis(100));
        };

        match outcome {
            Ok(()) => {
                let _ =
                    std::fs::set_permissions(&self.sock, std::fs::Permissions::from_mode(0o600));
                let mut g = lock(&self.inner);
                g.state = WorkerState::Ready;
                g.last_used = Some(Instant::now());
                g.in_flight = 1;
                Ok(Lease { worker: self })
            }
            Err(message) => {
                let child = {
                    let mut g = lock(&self.inner);
                    g.state = WorkerState::Sleeping;
                    g.spec = None;
                    g.last_exit = Some(message.clone());
                    g.child.take()
                };
                if let Some(mut child) = child {
                    terminate_group(&mut child);
                }
                Err(WorkerError::StartFailed(message))
            }
        }
    }

    /// Stops the worker if it is idle, returning its memory to the OS.
    pub fn evict(&self) -> EvictResult {
        let _start = lock(&self.start_lock);
        let child = {
            let mut g = lock(&self.inner);
            reap(&mut g);
            if g.child.is_none() {
                g.state = WorkerState::Sleeping;
                return EvictResult::NotRunning;
            }
            if g.in_flight > 0 {
                return EvictResult::Busy;
            }
            g.state = WorkerState::Sleeping;
            g.spec = None;
            g.child.take()
        };
        if let Some(mut child) = child {
            terminate_group(&mut child);
        }
        let _ = std::fs::remove_file(&self.sock);
        EvictResult::Evicted
    }

    pub fn snapshot(&self) -> WorkerSnapshot {
        let mut g = lock(&self.inner);
        reap(&mut g);
        let pid = g.child.as_ref().map(|c| c.id());
        WorkerSnapshot {
            state: g.state,
            pid,
            footprint_mb: pid
                .and_then(hardware::phys_footprint)
                .map(|b| (b as f64 / (1 << 20) as f64 * 10.0).round() / 10.0),
            in_flight: g.in_flight,
            restarts: g.restarts,
            idle_s: idle(&g),
            last_exit: g.last_exit.clone(),
        }
    }

    pub fn model_state(&self) -> ModelState {
        let mut g = lock(&self.inner);
        reap(&mut g);
        ModelState {
            loaded: matches!(g.state, WorkerState::Starting | WorkerState::Ready),
            idle: idle(&g).map(Duration::from_secs_f64),
        }
    }
}

fn idle(g: &Inner) -> Option<f64> {
    (g.state == WorkerState::Ready && g.in_flight == 0)
        .then(|| g.last_used.map(|t| t.elapsed().as_secs_f64()))
        .flatten()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spec(path: &str) -> WorkerSpec {
        WorkerSpec {
            model_path: PathBuf::from(path),
            n_ctx: 4096,
            n_gpu_layers: -1,
            n_batch: 512,
            kv_type: 8,
            mlock: false,
        }
    }

    fn env() -> SpawnEnv {
        SpawnEnv {
            binary: PathBuf::from("/bin/llama-server"),
            flash: vec!["--flash-attn".into(), "on".into()],
            threads: None,
            batch_divisor: 1,
            startup_timeout: Duration::from_secs(1),
        }
    }

    #[test]
    fn llm_args_bind_only_to_the_socket_and_quantize_the_kv_cache() {
        let args = build_args(
            Kind::Llm,
            &spec("/m/gemma.gguf"),
            Path::new("/run/llm.sock"),
            &env(),
        );
        let joined = args.join(" ");
        assert!(joined
            .starts_with("-m /m/gemma.gguf -c 4096 -ngl -1 -b 512 -np 1 --host /run/llm.sock"));
        assert!(joined.contains("--cache-type-k q8_0 --cache-type-v q8_0"));
        assert!(joined.contains("--flash-attn on") && joined.contains("--jinja"));
        assert!(!joined.contains("--embeddings") && !joined.contains("--mlock"));
    }

    #[test]
    fn thermal_throttling_shrinks_llm_batches_but_never_embedding_batches() {
        let mut hot = env();
        hot.batch_divisor = 4;
        hot.threads = Some(3);
        let llm = build_args(Kind::Llm, &spec("/m/a.gguf"), Path::new("/s.sock"), &hot).join(" ");
        assert!(llm.contains("-b 128") && llm.ends_with("-t 3"));
        let embed = build_args(
            Kind::Embeddings,
            &spec("/m/e.gguf"),
            Path::new("/s.sock"),
            &hot,
        )
        .join(" ");
        assert!(embed.contains("-b 512") && embed.contains("--embeddings -ub 512"));
        assert!(!embed.contains("--jinja"));
    }

    #[test]
    fn mlock_is_opt_in() {
        let mut s = spec("/m/a.gguf");
        s.mlock = true;
        assert!(build_args(Kind::Llm, &s, Path::new("/s.sock"), &env())
            .contains(&"--mlock".to_string()));
    }

    #[test]
    fn spec_validation_rejects_untrusted_values() {
        assert!(spec("relative.gguf").validate().is_err());
        assert!(spec("/etc/passwd").validate().is_err());
        assert!(spec("/definitely/missing.gguf").validate().is_err());
        let dir = std::env::temp_dir().join(format!("loki-spec-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let model = dir.join("m.gguf");
        std::fs::write(&model, b"gguf").unwrap();
        let good = spec(model.to_str().unwrap());
        assert!(good.validate().is_ok());
        for bad in [
            WorkerSpec {
                n_ctx: 1,
                ..good.clone()
            },
            WorkerSpec {
                n_batch: 1 << 20,
                ..good.clone()
            },
            WorkerSpec {
                n_gpu_layers: 5000,
                ..good.clone()
            },
            WorkerSpec {
                kv_type: 99,
                ..good.clone()
            },
        ] {
            assert!(bad.validate().is_err());
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn spec_defaults_match_the_python_settings() {
        let parsed: WorkerSpec = serde_json::from_str(r#"{"model_path":"/m/a.gguf"}"#).unwrap();
        assert_eq!(
            (
                parsed.n_ctx,
                parsed.n_gpu_layers,
                parsed.n_batch,
                parsed.kv_type
            ),
            (4096, -1, 512, 8)
        );
    }

    #[test]
    fn a_never_started_worker_sleeps_and_evicts_as_not_running() {
        let worker = Worker::new(Kind::Llm, PathBuf::from("/tmp/never.sock"));
        assert_eq!(worker.snapshot().state, WorkerState::Sleeping);
        assert_eq!(worker.evict(), EvictResult::NotRunning);
        assert!(!worker.model_state().loaded);
    }
}
