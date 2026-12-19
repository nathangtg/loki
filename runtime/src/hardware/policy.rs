use std::collections::BTreeMap;
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Pressure {
    Normal,
    Warn,
    Critical,
}

impl Pressure {
    pub fn as_str(self) -> &'static str {
        match self {
            Pressure::Normal => "normal",
            Pressure::Warn => "warn",
            Pressure::Critical => "critical",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Thermal {
    Nominal,
    Fair,
    Serious,
    Critical,
}

impl Thermal {
    pub fn as_str(self) -> &'static str {
        match self {
            Thermal::Nominal => "nominal",
            Thermal::Fair => "fair",
            Thermal::Serious => "serious",
            Thermal::Critical => "critical",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Target {
    Embeddings,
    Tts,
    Llm,
    Stt,
}

impl Target {
    pub const ALL: [Target; 4] = [Target::Embeddings, Target::Tts, Target::Llm, Target::Stt];

    pub fn as_str(self) -> &'static str {
        match self {
            Target::Embeddings => "embeddings",
            Target::Tts => "tts",
            Target::Llm => "llm",
            Target::Stt => "stt",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Reason {
    Idle,
    MemoryWarning,
    MemoryCritical,
}

impl Reason {
    pub fn as_str(self) -> &'static str {
        match self {
            Reason::Idle => "idle",
            Reason::MemoryWarning => "memory_warning",
            Reason::MemoryCritical => "memory_critical",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    Evict {
        targets: Vec<Target>,
        reason: Reason,
    },
    Throttle(Thermal),
}

#[derive(Debug, Clone)]
pub struct Limits {
    pub warn_bytes: u64,
    pub critical_bytes: u64,
    pub embeddings_idle: Option<Duration>,
    pub tts_idle: Option<Duration>,
    pub cooldown: Duration,
}

#[derive(Debug, Clone, Copy, Default)]
pub struct ModelState {
    pub loaded: bool,
    pub idle: Option<Duration>,
}

#[derive(Debug, Clone)]
pub struct Snapshot {
    pub pressure: Pressure,
    pub thermal: Thermal,
    pub footprint_bytes: Option<u64>,
    pub models: BTreeMap<Target, ModelState>,
}

/// Pure decision logic: no clocks, I/O or platform calls, so it runs identically on macOS and Linux CI.
pub struct Policy {
    limits: Limits,
    thermal_applied: Thermal,
    last_evict: Option<(Pressure, Instant)>,
}

impl Policy {
    pub fn new(limits: Limits) -> Self {
        Self {
            limits,
            thermal_applied: Thermal::Nominal,
            last_evict: None,
        }
    }

    /// Forget what was already applied (the server restarted or an action failed), so it is re-sent.
    pub fn reset_applied(&mut self) {
        self.thermal_applied = Thermal::Nominal;
        self.last_evict = None;
    }

    pub fn effective_pressure(&self, snap: &Snapshot) -> Pressure {
        let by_footprint = match snap.footprint_bytes {
            Some(b) if b >= self.limits.critical_bytes => Pressure::Critical,
            Some(b) if b >= self.limits.warn_bytes => Pressure::Warn,
            _ => Pressure::Normal,
        };
        snap.pressure.max(by_footprint)
    }

    pub fn evaluate(&mut self, snap: &Snapshot, now: Instant) -> Vec<Action> {
        let mut actions = Vec::new();
        if snap.thermal != self.thermal_applied {
            self.thermal_applied = snap.thermal;
            actions.push(Action::Throttle(snap.thermal));
        }

        let level = self.effective_pressure(snap);
        let loaded = |t: &Target| snap.models.get(t).is_some_and(|m| m.loaded);
        let (candidates, reason): (&[Target], Reason) = match level {
            Pressure::Critical => (
                &[Target::Embeddings, Target::Tts, Target::Stt, Target::Llm],
                Reason::MemoryCritical,
            ),
            Pressure::Warn => (&[Target::Embeddings, Target::Tts], Reason::MemoryWarning),
            Pressure::Normal => {
                self.last_evict = None;
                let targets = self.idle_targets(snap);
                if !targets.is_empty() {
                    actions.push(Action::Evict {
                        targets,
                        reason: Reason::Idle,
                    });
                }
                return actions;
            }
        };

        let targets: Vec<Target> = candidates.iter().copied().filter(|t| loaded(t)).collect();
        let due = match self.last_evict {
            Some((prev, at)) => level > prev || now.duration_since(at) >= self.limits.cooldown,
            None => true,
        };
        if !targets.is_empty() && due {
            self.last_evict = Some((level, now));
            actions.push(Action::Evict { targets, reason });
        }
        actions
    }

    fn idle_targets(&self, snap: &Snapshot) -> Vec<Target> {
        [
            (Target::Embeddings, self.limits.embeddings_idle),
            (Target::Tts, self.limits.tts_idle),
        ]
        .into_iter()
        .filter_map(|(target, ttl)| {
            let state = snap.models.get(&target)?;
            (state.loaded && state.idle? >= ttl?).then_some(target)
        })
        .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MB: u64 = 1 << 20;

    fn limits() -> Limits {
        Limits {
            warn_bytes: 3800 * MB,
            critical_bytes: 4300 * MB,
            embeddings_idle: Some(Duration::from_secs(180)),
            tts_idle: Some(Duration::from_secs(300)),
            cooldown: Duration::from_secs(30),
        }
    }

    fn snap(pressure: Pressure, loaded: &[Target]) -> Snapshot {
        let models = loaded
            .iter()
            .map(|t| {
                (
                    *t,
                    ModelState {
                        loaded: true,
                        idle: None,
                    },
                )
            })
            .collect();
        Snapshot {
            pressure,
            thermal: Thermal::Nominal,
            footprint_bytes: None,
            models,
        }
    }

    fn evict(targets: &[Target], reason: Reason) -> Action {
        Action::Evict {
            targets: targets.to_vec(),
            reason,
        }
    }

    #[test]
    fn quiet_system_does_nothing() {
        let mut p = Policy::new(limits());
        assert!(p
            .evaluate(&snap(Pressure::Normal, &Target::ALL), Instant::now())
            .is_empty());
    }

    #[test]
    fn warning_evicts_only_loaded_embeddings_and_tts() {
        let mut p = Policy::new(limits());
        let s = snap(Pressure::Warn, &[Target::Embeddings, Target::Llm]);
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![evict(&[Target::Embeddings], Reason::MemoryWarning)]
        );
    }

    #[test]
    fn critical_evicts_everything_loaded() {
        let mut p = Policy::new(limits());
        let s = snap(Pressure::Critical, &Target::ALL);
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![evict(
                &[Target::Embeddings, Target::Tts, Target::Stt, Target::Llm],
                Reason::MemoryCritical
            )]
        );
    }

    #[test]
    fn footprint_thresholds_act_without_an_os_signal() {
        let mut p = Policy::new(limits());
        let mut s = snap(Pressure::Normal, &[Target::Tts]);
        s.footprint_bytes = Some(3900 * MB);
        assert_eq!(p.effective_pressure(&s), Pressure::Warn);
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![evict(&[Target::Tts], Reason::MemoryWarning)]
        );
        s.footprint_bytes = Some(4400 * MB);
        assert_eq!(p.effective_pressure(&s), Pressure::Critical);
    }

    #[test]
    fn persistent_pressure_waits_for_the_cooldown_but_escalation_does_not() {
        let mut p = Policy::new(limits());
        let t0 = Instant::now();
        let warn = snap(Pressure::Warn, &[Target::Embeddings]);
        assert_eq!(p.evaluate(&warn, t0).len(), 1);
        assert!(p.evaluate(&warn, t0 + Duration::from_secs(5)).is_empty());
        assert_eq!(p.evaluate(&warn, t0 + Duration::from_secs(31)).len(), 1);

        let critical = snap(Pressure::Critical, &[Target::Embeddings]);
        assert_eq!(p.evaluate(&critical, t0 + Duration::from_secs(32)).len(), 1);
    }

    #[test]
    fn nothing_loaded_means_nothing_to_evict_and_no_cooldown_consumed() {
        let mut p = Policy::new(limits());
        let t0 = Instant::now();
        assert!(p.evaluate(&snap(Pressure::Critical, &[]), t0).is_empty());
        assert_eq!(
            p.evaluate(&snap(Pressure::Critical, &[Target::Llm]), t0)
                .len(),
            1
        );
    }

    #[test]
    fn idle_ttl_evicts_only_models_past_their_own_ttl() {
        let mut p = Policy::new(limits());
        let mut s = snap(Pressure::Normal, &[Target::Embeddings, Target::Tts]);
        s.models.insert(
            Target::Embeddings,
            ModelState {
                loaded: true,
                idle: Some(Duration::from_secs(181)),
            },
        );
        s.models.insert(
            Target::Tts,
            ModelState {
                loaded: true,
                idle: Some(Duration::from_secs(200)),
            },
        );
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![evict(&[Target::Embeddings], Reason::Idle)]
        );
    }

    #[test]
    fn idle_eviction_is_disabled_without_a_ttl_or_idle_reading() {
        let mut l = limits();
        l.embeddings_idle = None;
        let mut p = Policy::new(l);
        let mut s = snap(Pressure::Normal, &[Target::Embeddings, Target::Tts]);
        s.models.insert(
            Target::Embeddings,
            ModelState {
                loaded: true,
                idle: Some(Duration::from_secs(9999)),
            },
        );
        assert!(p.evaluate(&s, Instant::now()).is_empty());
    }

    #[test]
    fn thermal_changes_are_sent_once_and_resent_after_reset() {
        let mut p = Policy::new(limits());
        let mut s = snap(Pressure::Normal, &[]);
        s.thermal = Thermal::Serious;
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![Action::Throttle(Thermal::Serious)]
        );
        assert!(p.evaluate(&s, Instant::now()).is_empty());
        p.reset_applied();
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![Action::Throttle(Thermal::Serious)]
        );
        s.thermal = Thermal::Nominal;
        assert_eq!(
            p.evaluate(&s, Instant::now()),
            vec![Action::Throttle(Thermal::Nominal)]
        );
    }
}
