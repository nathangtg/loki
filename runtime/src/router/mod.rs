pub mod protocol;
pub mod worker;

use crate::config::Config;
use crate::hardware::{self, policy::ModelState, policy::Target, policy::Thermal};
use crate::log;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::io;
use std::os::unix::net::UnixListener;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::sync::Mutex;
use std::time::Duration;
use worker::{EvictResult, Kind, Lease, SpawnEnv, Worker, WorkerError, WorkerSpec};

const FALLBACK_BINARY: &str = "/opt/homebrew/bin/llama-server";

/// Finds `llama-server`: an explicit path wins, then `PATH`, then the Homebrew location.
pub fn resolve_llama_server(explicit: Option<&Path>, path_var: Option<&OsStr>) -> Option<PathBuf> {
    if let Some(path) = explicit {
        return path.is_file().then(|| path.to_path_buf());
    }
    path_var
        .into_iter()
        .flat_map(std::env::split_paths)
        .map(|dir| dir.join("llama-server"))
        .chain([PathBuf::from(FALLBACK_BINARY)])
        .find(|candidate| candidate.is_file())
}

/// Builds the flash-attention flag for the installed build: newer ones take `on|off|auto`, older ones are bare.
pub fn flash_args_from_help(help: &str) -> Vec<String> {
    if !help.contains("--flash-attn") {
        Vec::new()
    } else if help.contains("on|off|auto") {
        vec!["--flash-attn".into(), "on".into()]
    } else {
        vec!["--flash-attn".into()]
    }
}

fn detect_flash_args(binary: &Path) -> Vec<String> {
    match Command::new(binary).arg("--help").output() {
        Ok(out) => flash_args_from_help(&format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        )),
        Err(_) => Vec::new(),
    }
}

pub struct Router {
    cfg: Config,
    llm: Worker,
    embed: Worker,
    thermal: AtomicU8,
    flash: Mutex<Option<(PathBuf, Vec<String>)>>,
}

impl Router {
    pub fn new(cfg: &Config) -> Self {
        let dir = cfg.infer_sock.parent().unwrap_or(Path::new("."));
        Router {
            cfg: cfg.clone(),
            llm: Worker::new(Kind::Llm, dir.join("llm.sock")),
            embed: Worker::new(Kind::Embeddings, dir.join("embed.sock")),
            thermal: AtomicU8::new(Thermal::Nominal as u8),
            flash: Mutex::new(None),
        }
    }

    fn worker(&self, kind: Kind) -> &Worker {
        match kind {
            Kind::Llm => &self.llm,
            Kind::Embeddings => &self.embed,
        }
    }

    fn binary(&self) -> Option<PathBuf> {
        resolve_llama_server(
            self.cfg.llama_server.as_deref(),
            std::env::var_os("PATH").as_deref(),
        )
    }

    pub fn thermal(&self) -> Thermal {
        match self.thermal.load(Ordering::Relaxed) {
            3 => Thermal::Critical,
            2 => Thermal::Serious,
            1 => Thermal::Fair,
            _ => Thermal::Nominal,
        }
    }

    /// Takes effect on the next worker start, as already-loaded models keep their settings.
    pub fn set_thermal(&self, level: Thermal) {
        self.thermal.store(level as u8, Ordering::Relaxed);
    }

    fn spawn_env(&self) -> Result<SpawnEnv, WorkerError> {
        let binary = self.binary().ok_or(WorkerError::NoBinary)?;
        let flash = {
            let mut cache = self.flash.lock().unwrap_or_else(|p| p.into_inner());
            match cache.as_ref() {
                Some((path, args)) if *path == binary => args.clone(),
                _ => {
                    let args = detect_flash_args(&binary);
                    *cache = Some((binary.clone(), args.clone()));
                    args
                }
            }
        };
        let cores = std::thread::available_parallelism().map_or(4, |n| n.get());
        let (threads, batch_divisor) = match self.thermal() {
            Thermal::Serious => (Some((cores / 2).max(1)), 2),
            Thermal::Critical => (Some((cores / 4).max(1)), 4),
            _ => (None, 1),
        };
        Ok(SpawnEnv {
            binary,
            flash,
            threads,
            batch_divisor,
            startup_timeout: self.cfg.worker_startup_timeout,
        })
    }

    pub fn acquire(&self, kind: Kind, spec: &WorkerSpec) -> Result<Lease<'_>, WorkerError> {
        let env = self.spawn_env()?;
        self.worker(kind).acquire(spec, &env)
    }

    pub fn evict(&self, kinds: &[Kind]) -> BTreeMap<&'static str, &'static str> {
        kinds
            .iter()
            .map(|&kind| (kind.name(), self.worker(kind).evict().as_str()))
            .collect()
    }

    pub fn evict_targets(&self, targets: &[Target]) -> BTreeMap<&'static str, &'static str> {
        let kinds: Vec<Kind> = targets
            .iter()
            .filter_map(|&t| Kind::from_target(t))
            .collect();
        self.evict(&kinds)
    }

    /// Worker view for the memory policy: a running worker counts as a loaded model.
    pub fn model_states(&self) -> BTreeMap<Target, ModelState> {
        BTreeMap::from([
            (Target::Llm, self.llm.model_state()),
            (Target::Embeddings, self.embed.model_state()),
        ])
    }

    pub fn status(&self) -> Value {
        json!({
            "llama_server": self.binary().map(|p| p.display().to_string()),
            "thermal_level": self.thermal().as_str(),
            "memory_pressure": hardware::memory_pressure().as_str(),
            "workers": {
                "llm": self.llm.snapshot(),
                "embeddings": self.embed.snapshot(),
            },
        })
    }

    pub fn serve(&self, listener: UnixListener, stop: &AtomicBool) {
        std::thread::scope(|scope| {
            while !stop.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        scope.spawn(move || {
                            if let Err(err) = protocol::handle(self, stream) {
                                log!("inference connection failed: {err}");
                            }
                        });
                    }
                    Err(err) if err.kind() == io::ErrorKind::WouldBlock => {
                        std::thread::sleep(Duration::from_millis(20))
                    }
                    Err(err) => {
                        log!("inference socket accept failed: {err}");
                        std::thread::sleep(Duration::from_millis(200));
                    }
                }
            }
        });
        self.evict(&[Kind::Llm, Kind::Embeddings]);
        let _ = std::fs::remove_file(&self.cfg.infer_sock);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn flash_flag_follows_the_installed_build() {
        assert!(flash_args_from_help("usage: ...").is_empty());
        assert_eq!(
            flash_args_from_help("-fa, --flash-attn [on|off|auto] set Flash Attention use"),
            ["--flash-attn", "on"]
        );
        assert_eq!(
            flash_args_from_help("-fa, --flash-attn  enable Flash Attention"),
            ["--flash-attn"]
        );
    }

    #[test]
    fn binary_resolution_prefers_the_explicit_path_then_path() {
        let dir = std::env::temp_dir().join(format!("loki-bin-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let bin = dir.join("llama-server");
        std::fs::write(&bin, b"#!/bin/sh\n").unwrap();

        assert_eq!(resolve_llama_server(Some(&bin), None), Some(bin.clone()));
        assert_eq!(
            resolve_llama_server(Some(&dir.join("missing")), Some(dir.as_os_str())),
            None
        );
        assert_eq!(resolve_llama_server(None, Some(dir.as_os_str())), Some(bin));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
