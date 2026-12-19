use crate::config::Config;
use crate::hardware::policy::{Action, ModelState, Policy, Snapshot, Target};
use crate::router::Router;
use crate::supervisor::{lock, sleep_unless_stopped, Shared};
use crate::{auth, hardware, http, log};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const API_TIMEOUT: Duration = Duration::from_secs(3);
const TOKEN_RETRY: Duration = Duration::from_secs(10);

struct Ready {
    models: BTreeMap<Target, ModelState>,
}

fn parse_ready(body: &str) -> Option<Ready> {
    let value: Value = serde_json::from_str(body).ok()?;
    let loaded = value.get("loaded_models")?.as_object()?;
    let idle = value.get("idle_s").and_then(Value::as_object);
    let models = Target::ALL
        .into_iter()
        .map(|target| {
            let name = target.as_str();
            let state = ModelState {
                loaded: loaded.get(name).and_then(Value::as_bool).unwrap_or(false),
                idle: idle
                    .and_then(|m| m.get(name))
                    .and_then(Value::as_f64)
                    .map(Duration::from_secs_f64),
            };
            (target, state)
        })
        .collect();
    Some(Ready { models })
}

enum Outcome {
    Applied(String),
    Failed(String),
    Unauthorized,
}

fn apply(cfg: &Config, token: &str, action: &Action) -> Outcome {
    let (path, body, label) = match action {
        Action::Evict { targets, reason } => {
            let names: Vec<&str> = targets.iter().map(|t| t.as_str()).collect();
            (
                "/runtime/evict",
                json!({ "targets": names, "reason": reason.as_str() }),
                format!("evict {names:?} ({})", reason.as_str()),
            )
        }
        Action::Throttle(level) => (
            "/runtime/throttle",
            json!({ "thermal_level": level.as_str() }),
            format!("throttle {}", level.as_str()),
        ),
    };
    match http::tcp(
        cfg.port,
        "POST",
        path,
        Some(token),
        Some(&body.to_string()),
        API_TIMEOUT,
    ) {
        Ok((200, _)) => Outcome::Applied(format!("{label} -> ok")),
        Ok((409, _)) => Outcome::Applied(format!("{label} -> busy")),
        Ok((401, _)) => Outcome::Unauthorized,
        Ok((code, _)) => Outcome::Failed(format!("{label} -> HTTP {code}")),
        Err(err) => Outcome::Failed(format!("{label} -> {err}")),
    }
}

/// Applies the router-owned half of an action (worker eviction, thermal hints); it works even if Python is down.
fn apply_to_router(router: &Router, action: &Action, shared: &Shared) {
    match action {
        Action::Evict { targets, .. } => {
            let results = router.evict_targets(targets);
            if !results.is_empty() {
                let entry = format!("router evict {results:?}");
                log!("{entry}");
                lock(shared).record_action(entry);
            }
        }
        Action::Throttle(level) => router.set_thermal(*level),
    }
}

/// Polls hardware signals and the server's model state, then applies the policy's actions.
pub fn run(cfg: &Config, shared: &Shared, stop: &AtomicBool, router: Option<&Router>) {
    hardware::start();
    let mut policy = Policy::new(cfg.limits.clone());
    let mut token: Option<String> = None;
    let mut next_token_try = Instant::now();
    let mut seen_generation = 0u64;

    while !stop.load(Ordering::Relaxed) {
        let (pid, generation) = {
            let status = lock(shared);
            (status.orchestration.pid, status.orchestration.generation)
        };
        if generation != seen_generation {
            seen_generation = generation;
            policy.reset_applied();
        }
        if token.is_none() && Instant::now() >= next_token_try {
            token = auth::load_token();
            next_token_try = Instant::now() + TOKEN_RETRY;
        }

        let ready = match (pid, token.as_deref()) {
            (Some(_), Some(t)) => http::tcp(cfg.port, "GET", "/ready", Some(t), None, API_TIMEOUT)
                .ok()
                .and_then(|(_, body)| parse_ready(&body)),
            _ => None,
        };
        let mut models = ready.map(|r| r.models).unwrap_or_default();
        if let Some(router) = router {
            // A running worker is the authoritative "loaded model", with its own idle clock.
            for (target, state) in router.model_states() {
                if state.loaded {
                    models.insert(target, state);
                }
            }
        }
        let snapshot = Snapshot {
            pressure: hardware::memory_pressure(),
            thermal: hardware::thermal_state(),
            footprint_bytes: hardware::process_tree_footprint(std::process::id()),
            models,
        };
        let actions = policy.evaluate(&snapshot, Instant::now());

        {
            let mut status = lock(shared);
            status.memory_pressure = policy.effective_pressure(&snapshot).as_str().into();
            status.thermal_level = snapshot.thermal.as_str().into();
            status.footprint_mb = snapshot
                .footprint_bytes
                .map(|b| (b as f64 / (1 << 20) as f64 * 10.0).round() / 10.0);
            status.models = snapshot
                .models
                .iter()
                .map(|(t, m)| (t.as_str().to_string(), m.loaded))
                .collect();
        }

        for action in actions {
            if let Some(router) = router {
                apply_to_router(router, &action, shared);
            }
            let outcome = match token.as_deref() {
                Some(t) if pid.is_some() => apply(cfg, t, &action),
                _ => Outcome::Failed("server or credential unavailable".into()),
            };
            match outcome {
                Outcome::Applied(entry) => {
                    log!("{entry}");
                    lock(shared).record_action(entry);
                }
                Outcome::Failed(entry) => {
                    log!("{entry}");
                    lock(shared).record_action(entry);
                    policy.reset_applied();
                }
                Outcome::Unauthorized => {
                    log!("server rejected the credential; re-reading it");
                    token = None;
                    next_token_try = Instant::now();
                    policy.reset_applied();
                }
            }
        }
        sleep_unless_stopped(cfg.poll_interval, stop);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_loaded_models_and_idle_times() {
        let body = r#"{"loaded_models":{"llm":true,"embeddings":true,"tts":false,"stt":false},
                       "idle_s":{"llm":1.5,"embeddings":200.0,"tts":null,"stt":null}}"#;
        let ready = parse_ready(body).unwrap();
        assert!(ready.models[&Target::Llm].loaded);
        assert_eq!(
            ready.models[&Target::Embeddings].idle,
            Some(Duration::from_secs(200))
        );
        assert!(!ready.models[&Target::Tts].loaded);
        assert_eq!(ready.models[&Target::Tts].idle, None);
    }

    #[test]
    fn rejects_payloads_without_model_state() {
        assert!(parse_ready(r#"{"status":"starting"}"#).is_none());
        assert!(parse_ready("not json").is_none());
    }
}
