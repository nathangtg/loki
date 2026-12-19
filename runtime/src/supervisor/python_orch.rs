use super::{lock, sleep_unless_stopped, terminate_group, Shared};
use crate::config::Config;
use crate::{http, log};
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const STARTUP_HEALTH_INTERVAL: Duration = Duration::from_millis(100);
const HEALTH_TIMEOUT: Duration = Duration::from_secs(1);
const STABLE_RUN: Duration = Duration::from_secs(30);

pub struct Orchestrator<'a> {
    cfg: &'a Config,
    shared: &'a Shared,
}

impl<'a> Orchestrator<'a> {
    pub fn new(cfg: &'a Config, shared: &'a Shared) -> Self {
        Self { cfg, shared }
    }

    fn set_state(&self, state: &str, pid: Option<u32>) {
        let mut status = lock(self.shared);
        status.orchestration.state = state.into();
        status.orchestration.pid = pid;
    }

    fn spawn(&self) -> std::io::Result<Child> {
        let (program, args) = self.cfg.orch_cmd.split_first().ok_or_else(|| {
            std::io::Error::new(
                std::io::ErrorKind::InvalidInput,
                "empty orchestration command",
            )
        })?;
        Command::new(program)
            .args(args)
            .current_dir(&self.cfg.orch_dir)
            .stdin(Stdio::null())
            .process_group(0)
            .spawn()
    }

    fn healthy(&self) -> bool {
        matches!(
            http::tcp(self.cfg.port, "GET", "/health", None, None, HEALTH_TIMEOUT),
            Ok((200, _))
        )
    }

    /// Runs the server until `stop` is set, restarting it with capped exponential backoff.
    pub fn run(&self, stop: &AtomicBool) {
        let mut backoff_step = 0usize;
        while !stop.load(Ordering::Relaxed) {
            let mut child = match self.spawn() {
                Ok(child) => child,
                Err(err) => {
                    log!("failed to start orchestration: {err}");
                    self.set_state("backoff", None);
                    self.wait_backoff(&mut backoff_step, stop);
                    continue;
                }
            };
            let pid = child.id();
            {
                let mut status = lock(self.shared);
                status.orchestration.generation += 1;
                status.orchestration.state = "starting".into();
                status.orchestration.pid = Some(pid);
            }
            log!("orchestration started (pid {pid})");

            let started = Instant::now();
            let mut healthy_since: Option<Instant> = None;
            let mut misses = 0u32;
            let mut next_check = Instant::now();
            let exit = loop {
                if stop.load(Ordering::Relaxed) {
                    terminate_group(&mut child);
                    self.set_state("stopped", None);
                    return;
                }
                match child.try_wait() {
                    Ok(Some(status)) => break format!("exited with {status}"),
                    Ok(None) => {}
                    Err(err) => break format!("wait failed: {err}"),
                }
                if Instant::now() >= next_check {
                    next_check = Instant::now()
                        + if healthy_since.is_some() {
                            self.cfg.health_interval
                        } else {
                            STARTUP_HEALTH_INTERVAL
                        };
                    if self.healthy() {
                        misses = 0;
                        if healthy_since.is_none() {
                            healthy_since = Some(Instant::now());
                            self.set_state("healthy", Some(pid));
                        }
                    } else if healthy_since.is_some() || started.elapsed() > self.cfg.startup_grace
                    {
                        misses += 1;
                        if misses >= self.cfg.health_failures {
                            terminate_group(&mut child);
                            break "stopped answering /health".to_string();
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(25));
            };

            // SAFETY: clears any group members (uv's python child, workers) that outlived the leader.
            unsafe { libc::killpg(pid as libc::pid_t, libc::SIGKILL) };
            let _ = child.wait();
            log!("orchestration {exit}");
            {
                let mut status = lock(self.shared);
                status.orchestration.state = "backoff".into();
                status.orchestration.pid = None;
                status.orchestration.restarts += 1;
                status.orchestration.last_exit = Some(exit);
            }
            if healthy_since.is_some_and(|t| t.elapsed() >= STABLE_RUN) {
                backoff_step = 0;
            }
            self.wait_backoff(&mut backoff_step, stop);
        }
        self.set_state("stopped", None);
    }

    fn wait_backoff(&self, step: &mut usize, stop: &AtomicBool) {
        let delay = self.cfg.backoff[(*step).min(self.cfg.backoff.len() - 1)];
        *step += 1;
        sleep_unless_stopped(delay, stop);
    }
}
