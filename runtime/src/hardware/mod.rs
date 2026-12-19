pub mod policy;

#[cfg(target_os = "macos")]
mod darwin;
#[cfg(target_os = "macos")]
use darwin as platform;

#[cfg(not(target_os = "macos"))]
mod platform {
    use super::policy::{Pressure, Thermal};

    pub fn start() {}
    pub fn memory_pressure() -> Pressure {
        Pressure::Normal
    }
    pub fn thermal_state() -> Thermal {
        Thermal::Nominal
    }
    pub fn phys_footprint(_pid: u32) -> Option<u64> {
        None
    }
    pub fn child_pids(_pid: u32) -> Vec<u32> {
        Vec::new()
    }
}

use policy::{Pressure, Thermal};

/// Subscribes to OS memory-pressure events; call once before polling.
pub fn start() {
    platform::start()
}

pub fn memory_pressure() -> Pressure {
    platform::memory_pressure()
}

pub fn thermal_state() -> Thermal {
    platform::thermal_state()
}

pub fn phys_footprint(pid: u32) -> Option<u64> {
    platform::phys_footprint(pid)
}

pub fn total_memory_bytes() -> u64 {
    // SAFETY: sysconf has no preconditions.
    let (pages, size) = unsafe {
        (
            libc::sysconf(libc::_SC_PHYS_PAGES),
            libc::sysconf(libc::_SC_PAGESIZE),
        )
    };
    if pages > 0 && size > 0 {
        pages as u64 * size as u64
    } else {
        0
    }
}

/// Summed physical footprint of `root` and all of its descendants (server, uv wrapper, future workers).
pub fn process_tree_footprint(root: u32) -> Option<u64> {
    let mut seen = vec![root];
    let mut queue = vec![root];
    while let Some(pid) = queue.pop() {
        for child in platform::child_pids(pid) {
            if seen.len() < 128 && !seen.contains(&child) {
                seen.push(child);
                queue.push(child);
            }
        }
    }
    let readings: Vec<u64> = seen
        .into_iter()
        .filter_map(platform::phys_footprint)
        .collect();
    (!readings.is_empty()).then(|| readings.iter().sum())
}
