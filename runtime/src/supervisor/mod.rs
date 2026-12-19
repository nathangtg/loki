pub mod python_orch;

use serde::Serialize;
use std::collections::BTreeMap;
use std::process::Child;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

const MAX_RECENT_ACTIONS: usize = 20;
const TERM_GRACE: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Serialize)]
pub struct OrchStatus {
    pub state: String,
    pub pid: Option<u32>,
    pub generation: u64,
    pub restarts: u64,
    pub last_exit: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Status {
    pub orchestration: OrchStatus,
    pub memory_pressure: String,
    pub thermal_level: String,
    pub footprint_mb: Option<f64>,
    pub models: BTreeMap<String, bool>,
    pub recent_actions: Vec<String>,
}

impl Default for Status {
    fn default() -> Self {
        Status {
            orchestration: OrchStatus {
                state: "stopped".into(),
                pid: None,
                generation: 0,
                restarts: 0,
                last_exit: None,
            },
            memory_pressure: "normal".into(),
            thermal_level: "nominal".into(),
            footprint_mb: None,
            models: BTreeMap::new(),
            recent_actions: Vec::new(),
        }
    }
}

impl Status {
    pub fn record_action(&mut self, entry: String) {
        self.recent_actions.push(entry);
        let excess = self.recent_actions.len().saturating_sub(MAX_RECENT_ACTIONS);
        self.recent_actions.drain(..excess);
    }
}

pub type Shared = Arc<Mutex<Status>>;

pub fn new_shared() -> Shared {
    Arc::new(Mutex::new(Status::default()))
}

pub fn lock(shared: &Shared) -> MutexGuard<'_, Status> {
    shared
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Sleeps in short slices so a shutdown request is honoured promptly.
pub fn sleep_unless_stopped(total: Duration, stop: &AtomicBool) {
    let deadline = Instant::now() + total;
    while !stop.load(Ordering::Relaxed) && Instant::now() < deadline {
        std::thread::sleep(
            Duration::from_millis(50).min(deadline.saturating_duration_since(Instant::now())),
        );
    }
}

/// SIGTERMs the child's whole process group (uv wrapper, server, workers), then SIGKILLs stragglers.
pub fn terminate_group(child: &mut Child) {
    let pgid = child.id() as libc::pid_t;
    // SAFETY: signalling a process group we created via process_group(0).
    unsafe { libc::killpg(pgid, libc::SIGTERM) };
    let deadline = Instant::now() + TERM_GRACE;
    while Instant::now() < deadline {
        if matches!(child.try_wait(), Ok(Some(_))) {
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    // SAFETY: as above; ESRCH (group already gone) is harmless.
    unsafe { libc::killpg(pgid, libc::SIGKILL) };
    let _ = child.wait();
}
