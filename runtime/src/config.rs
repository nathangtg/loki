use crate::hardware::policy::Limits;
use crate::hardware::total_memory_bytes;
use std::path::PathBuf;
use std::str::FromStr;
use std::time::Duration;

const MB: u64 = 1 << 20;
const SMALL_MACHINE_BYTES: u64 = 8 << 30;

#[derive(Debug, Clone)]
pub struct Config {
    pub port: u16,
    pub orch_dir: PathBuf,
    pub orch_cmd: Vec<String>,
    pub sock_path: PathBuf,
    pub infer_sock: PathBuf,
    pub llama_server: Option<PathBuf>,
    pub worker_startup_timeout: Duration,
    pub limits: Limits,
    pub poll_interval: Duration,
    pub health_interval: Duration,
    pub startup_grace: Duration,
    pub health_failures: u32,
    pub backoff: Vec<Duration>,
}

fn env_parse<T: FromStr>(name: &str, default: T) -> Result<T, String> {
    match std::env::var(name) {
        Ok(raw) => raw
            .trim()
            .parse()
            .map_err(|_| format!("{name}={raw:?} is not valid")),
        Err(_) => Ok(default),
    }
}

fn seconds(name: &str, default: Option<u64>) -> Result<Option<Duration>, String> {
    let value = env_parse(name, default.unwrap_or(0))?;
    Ok((value > 0).then(|| Duration::from_secs(value)))
}

impl Config {
    /// Defaults for a given server command; env overrides are layered on by `from_env`.
    pub fn new(
        port: u16,
        orch_dir: PathBuf,
        orch_cmd: Vec<String>,
        sock_path: PathBuf,
        constrained: bool,
    ) -> Self {
        let total = total_memory_bytes();
        let (warn, critical) = if constrained || (total > 0 && total <= SMALL_MACHINE_BYTES) {
            (3800 * MB, 4300 * MB)
        } else {
            (total / 2, total / 10 * 6)
        };
        Config {
            port,
            orch_dir,
            orch_cmd,
            infer_sock: sock_path.with_file_name("infer.sock"),
            sock_path,
            llama_server: None,
            worker_startup_timeout: Duration::from_secs(120),
            limits: Limits {
                warn_bytes: warn,
                critical_bytes: critical,
                embeddings_idle: constrained.then(|| Duration::from_secs(180)),
                tts_idle: constrained.then(|| Duration::from_secs(300)),
                cooldown: Duration::from_secs(30),
            },
            poll_interval: Duration::from_secs(2),
            health_interval: Duration::from_secs(1),
            startup_grace: Duration::from_secs(120),
            health_failures: 3,
            backoff: [500, 1000, 2000, 5000].map(Duration::from_millis).to_vec(),
        }
    }

    pub fn from_env() -> Result<Self, String> {
        let port: u16 = env_parse("LOKI_PORT", 9820)?;
        let constrained = match std::env::var("LOKI_MEMORY_PROFILE")
            .unwrap_or_default()
            .trim()
            .to_lowercase()
            .as_str()
        {
            "8gb" => true,
            "standard" => false,
            _ => (1..=SMALL_MACHINE_BYTES).contains(&total_memory_bytes()),
        };
        let orch_dir = find_orchestration_dir()?;
        let orch_cmd = match std::env::var("LOKI_ORCH_CMD") {
            Ok(raw) if !raw.trim().is_empty() => raw.split_whitespace().map(String::from).collect(),
            _ => ["uv", "run", "--frozen", "python", "server.py", "--port"]
                .iter()
                .map(|s| s.to_string())
                .chain([port.to_string()])
                .collect(),
        };
        let mut cfg = Config::new(port, orch_dir, orch_cmd, sock_path_from_env()?, constrained);
        if let Some(path) = std::env::var_os("LOKI_INFER_SOCK") {
            cfg.infer_sock = PathBuf::from(path);
        }
        cfg.llama_server = std::env::var_os("LOKI_LLAMA_SERVER_PATH").map(PathBuf::from);
        cfg.limits.warn_bytes = env_parse("LOKI_MEM_WARN_MB", cfg.limits.warn_bytes / MB)? * MB;
        cfg.limits.critical_bytes =
            env_parse("LOKI_MEM_CRITICAL_MB", cfg.limits.critical_bytes / MB)? * MB;
        cfg.limits.embeddings_idle = seconds(
            "LOKI_EMBED_IDLE_S",
            cfg.limits.embeddings_idle.map(|d| d.as_secs()),
        )?;
        cfg.limits.tts_idle = seconds("LOKI_TTS_IDLE_S", cfg.limits.tts_idle.map(|d| d.as_secs()))?;
        if cfg.limits.warn_bytes >= cfg.limits.critical_bytes {
            return Err("LOKI_MEM_WARN_MB must be below LOKI_MEM_CRITICAL_MB".into());
        }
        Ok(cfg)
    }
}

pub fn sock_path_from_env() -> Result<PathBuf, String> {
    match std::env::var_os("LOKI_RUNTIME_SOCK") {
        Some(path) => Ok(PathBuf::from(path)),
        None => Ok(
            PathBuf::from(std::env::var_os("HOME").ok_or("HOME is not set")?)
                .join(".loki/run/runtime.sock"),
        ),
    }
}

fn find_orchestration_dir() -> Result<PathBuf, String> {
    if let Some(dir) = std::env::var_os("LOKI_ORCH_DIR") {
        return Ok(PathBuf::from(dir));
    }
    let cwd = std::env::current_dir().map_err(|e| e.to_string())?;
    [
        cwd.join("orchestration"),
        cwd.join("../orchestration"),
        cwd.clone(),
    ]
    .into_iter()
    .find(|dir| dir.join("server.py").is_file())
    .ok_or_else(|| "Could not find orchestration/server.py; set LOKI_ORCH_DIR".to_string())
}
