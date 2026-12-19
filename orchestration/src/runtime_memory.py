from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from typing import Literal

LOGGER = logging.getLogger(__name__)

MemoryProfile = Literal["8gb", "standard"]

# Macs sold as "8 GB" report exactly 8 GiB; anything at or below that gets the constrained profile.
_SMALL_MACHINE_BYTES = 8 * 1024**3
_RUSAGE_INFO_V4 = 4


def physical_memory_bytes() -> int:
    try:
        return int(os.sysconf("SC_PHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except (ValueError, OSError, AttributeError):
        return 0


def memory_profile() -> MemoryProfile:
    raw = os.getenv("LOKI_MEMORY_PROFILE", "auto").strip().lower()
    if raw in ("8gb", "standard"):
        return raw  # type: ignore[return-value]
    if raw != "auto":
        LOGGER.warning("Unknown LOKI_MEMORY_PROFILE=%r; using auto detection", raw)
    total = physical_memory_bytes()
    return "8gb" if 0 < total <= _SMALL_MACHINE_BYTES else "standard"


def is_constrained() -> bool:
    return memory_profile() == "8gb"


class _RusageInfoV4(ctypes.Structure):
    # Mirrors struct rusage_info_v4 in <sys/resource.h>.
    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
        ("ri_child_user_time", ctypes.c_uint64),
        ("ri_child_system_time", ctypes.c_uint64),
        ("ri_child_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_child_interrupt_wkups", ctypes.c_uint64),
        ("ri_child_pageins", ctypes.c_uint64),
        ("ri_child_elapsed_abstime", ctypes.c_uint64),
        ("ri_diskio_bytesread", ctypes.c_uint64),
        ("ri_diskio_byteswritten", ctypes.c_uint64),
        ("ri_cpu_time_qos_default", ctypes.c_uint64),
        ("ri_cpu_time_qos_maintenance", ctypes.c_uint64),
        ("ri_cpu_time_qos_background", ctypes.c_uint64),
        ("ri_cpu_time_qos_utility", ctypes.c_uint64),
        ("ri_cpu_time_qos_legacy", ctypes.c_uint64),
        ("ri_cpu_time_qos_user_initiated", ctypes.c_uint64),
        ("ri_cpu_time_qos_user_interactive", ctypes.c_uint64),
        ("ri_billed_system_time", ctypes.c_uint64),
        ("ri_serviced_system_time", ctypes.c_uint64),
        ("ri_logical_writes", ctypes.c_uint64),
        ("ri_lifetime_max_phys_footprint", ctypes.c_uint64),
        ("ri_instructions", ctypes.c_uint64),
        ("ri_cycles", ctypes.c_uint64),
        ("ri_billed_energy", ctypes.c_uint64),
        ("ri_serviced_energy", ctypes.c_uint64),
        ("ri_interval_max_phys_footprint", ctypes.c_uint64),
        ("ri_runnable_time", ctypes.c_uint64),
    ]


_libproc = None


def _rusage(pid: int) -> _RusageInfoV4 | None:
    global _libproc
    if sys.platform != "darwin":
        return None
    try:
        if _libproc is None:
            _libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
            _libproc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
            _libproc.proc_pid_rusage.restype = ctypes.c_int
        info = _RusageInfoV4()
        if _libproc.proc_pid_rusage(int(pid), _RUSAGE_INFO_V4, ctypes.byref(info)) != 0:
            return None
        return info
    except OSError:
        return None


def phys_footprint(pid: int | None = None) -> int | None:
    info = _rusage(os.getpid() if pid is None else pid)
    return None if info is None else int(info.ri_phys_footprint)


def lifetime_max_phys_footprint(pid: int | None = None) -> int | None:
    info = _rusage(os.getpid() if pid is None else pid)
    return None if info is None else int(info.ri_lifetime_max_phys_footprint)


_mlx_configured = False
_mlx_lock = threading.Lock()


def mlx_cache_limit_mb() -> int:
    default = "256" if is_constrained() else "0"
    try:
        return max(0, int(os.getenv("LOKI_MLX_CACHE_MB", default)))
    except ValueError:
        return int(default)


def configure_mlx() -> None:
    """Applies process-wide MLX allocator limits once, before the first MLX model load."""
    global _mlx_configured
    if _mlx_configured:
        return
    with _mlx_lock:
        if _mlx_configured:
            return
        try:
            import mlx.core as mx
        except ImportError:
            return
        cache_mb = mlx_cache_limit_mb()
        if cache_mb > 0:
            mx.set_cache_limit(cache_mb << 20)
        if is_constrained():
            # Soft cap: MLX waits for pending work to free memory instead of growing past it.
            total = physical_memory_bytes()
            if total > 0:
                mx.set_memory_limit(int(total * 0.5))
        LOGGER.info("MLX memory configured (profile=%s, cache_limit_mb=%d)", memory_profile(), cache_mb)
        _mlx_configured = True


def release_mlx_cache() -> None:
    if not is_constrained():
        return
    try:
        import mlx.core as mx
    except ImportError:
        return
    mx.clear_cache()
