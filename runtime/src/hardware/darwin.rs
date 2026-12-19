use super::policy::{Pressure, Thermal};
use std::os::raw::{c_int, c_void};

extern "C" {
    fn loki_hw_start();
    fn loki_memory_pressure() -> c_int;
    fn loki_thermal_state() -> c_int;
    fn proc_pid_rusage(pid: c_int, flavor: c_int, buffer: *mut c_void) -> c_int;
    fn proc_listpids(kind: u32, info: u32, buffer: *mut c_void, size: c_int) -> c_int;
}

const RUSAGE_INFO_V4: c_int = 4;
const PROC_PPID_ONLY: u32 = 6;

/// Prefix of `struct rusage_info_v4`; `_rest` pads to the full 296-byte struct the kernel writes.
#[repr(C)]
struct RusageInfo {
    uuid: [u8; 16],
    user_time: u64,
    system_time: u64,
    pkg_idle_wkups: u64,
    interrupt_wkups: u64,
    pageins: u64,
    wired_size: u64,
    resident_size: u64,
    phys_footprint: u64,
    _rest: [u64; 27],
}

pub fn start() {
    // SAFETY: idempotent shim function with no arguments.
    unsafe { loki_hw_start() }
}

pub fn memory_pressure() -> Pressure {
    // SAFETY: reads an atomic set by the dispatch source.
    match unsafe { loki_memory_pressure() } {
        2 => Pressure::Critical,
        1 => Pressure::Warn,
        _ => Pressure::Normal,
    }
}

pub fn thermal_state() -> Thermal {
    // SAFETY: shim wraps the call in an autorelease pool.
    match unsafe { loki_thermal_state() } {
        3 => Thermal::Critical,
        2 => Thermal::Serious,
        1 => Thermal::Fair,
        _ => Thermal::Nominal,
    }
}

pub fn phys_footprint(pid: u32) -> Option<u64> {
    // SAFETY: the zeroed struct is plain integers and is at least as large as rusage_info_v4.
    unsafe {
        let mut info: RusageInfo = std::mem::zeroed();
        let rc = proc_pid_rusage(
            pid as c_int,
            RUSAGE_INFO_V4,
            &mut info as *mut RusageInfo as *mut c_void,
        );
        (rc == 0).then_some(info.phys_footprint)
    }
}

pub fn child_pids(pid: u32) -> Vec<u32> {
    let mut buf = [0i32; 256];
    // SAFETY: the buffer pointer and byte length match; the kernel returns the bytes written.
    let bytes = unsafe {
        proc_listpids(
            PROC_PPID_ONLY,
            pid,
            buf.as_mut_ptr() as *mut c_void,
            std::mem::size_of_val(&buf) as c_int,
        )
    };
    if bytes <= 0 {
        return Vec::new();
    }
    let count = (bytes as usize / std::mem::size_of::<i32>()).min(buf.len());
    buf[..count]
        .iter()
        .filter(|&&p| p > 0)
        .map(|&p| p as u32)
        .collect()
}
