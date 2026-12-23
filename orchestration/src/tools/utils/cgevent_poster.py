from __future__ import annotations

import logging
import os
import platform
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from src.tools.utils import mac_bridge

LOGGER = logging.getLogger(__name__)

ExecutionMode = Literal["background", "drive"]

# Matches Swift KillSwitchDetector.lokiEventTag ('LOKI') so CGEventTap ignores agent events.
LOKI_EVENT_TAG = 0x4C4F4B49

# WindowServer fields required so AppKit routes CGEventPostToPid mouse events without
# moving the system pointer (kCGMouseEventWindowUnderMousePointer / ThatCanHandleThisEvent).
_FIELD_WINDOW_UNDER_POINTER = 91
_FIELD_WINDOW_THAT_CAN_HANDLE = 92

_UNICODE_CHUNK_LEN = 20

# macOS virtual keycodes (ANSI US base; character typing uses UnicodeString instead).
_KEY_CODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "`": 50,
    "return": 36, "enter": 36,
    "tab": 48,
    "space": 49,
    "delete": 51, "backspace": 51,
    "escape": 53, "esc": 53,
    "forwarddelete": 117,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}

_MOD_FLAGS: dict[str, int] = {
    "shift": 0x00020000,       # kCGEventFlagMaskShift
    "control": 0x00040000,     # kCGEventFlagMaskControl
    "ctrl": 0x00040000,
    "option": 0x00080000,      # kCGEventFlagMaskAlternate
    "alt": 0x00080000,
    "opt": 0x00080000,
    "cmd": 0x00100000,         # kCGEventFlagMaskCommand
    "command": 0x00100000,
    "meta": 0x00100000,
    "super": 0x00100000,
    "fn": 0x00800000,          # kCGEventFlagMaskSecondaryFn
}


def execution_mode() -> ExecutionMode:
    raw = os.getenv("LOKI_EXECUTION_MODE", "background").strip().lower()
    return "drive" if raw == "drive" else "background"


@dataclass(frozen=True)
class WindowEntry:
    window_id: int
    owner_pid: int
    owner_name: str
    layer: int
    x: float
    y: float
    width: float
    height: float
    alpha: float = 1.0

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < (self.x + self.width) and self.y <= py < (self.y + self.height)


@dataclass
class HeldState:
    keys: list[int] = field(default_factory=list)
    mouse_down: bool = False
    pressed_at: tuple[float, float] | None = None
    target_pid: int | None = None


@dataclass(frozen=True)
class PostResult:
    ok: bool
    via: str
    message: str = ""
    error: str = ""


def find_target_window_id(
    windows: list[WindowEntry],
    target_pid: int,
    px: float,
    py: float,
) -> int | None:
    fallback: int | None = None
    for w in windows:
        if w.owner_pid != target_pid or w.layer != 0 or w.alpha <= 0:
            continue
        if w.contains(px, py):
            return w.window_id
        if fallback is None:
            fallback = w.window_id
    return fallback


def find_blocking_window(
    windows: list[WindowEntry],
    target_pid: int,
    px: float,
    py: float,
    *,
    exclude_pids: frozenset[int] = frozenset(),
) -> WindowEntry | None:
    for w in windows:
        if w.alpha <= 0 or w.owner_pid in exclude_pids:
            continue
        if not w.contains(px, py):
            continue
        if w.owner_pid == target_pid:
            return None
        return w
    return WindowEntry(
        window_id=0,
        owner_pid=0,
        owner_name="",
        layer=0,
        x=0,
        y=0,
        width=0,
        height=0,
    )


_CHAR_KEYCODE_CACHE: dict[str, int | None] = {}


def _carbon_keycode_for_char(ch: str) -> int | None:
    if platform.system() != "Darwin" or len(ch) != 1:
        return None
    key = ch.lower()
    if key in _CHAR_KEYCODE_CACHE:
        return _CHAR_KEYCODE_CACHE[key]
    result = _carbon_keycode_for_char_uncached(key)
    _CHAR_KEYCODE_CACHE[key] = result
    return result


def _carbon_keycode_for_char_uncached(ch: str) -> int | None:
    try:
        import ctypes
        import ctypes.util

        carbon_path = ctypes.util.find_library("Carbon")
        cf_path = ctypes.util.find_library("CoreFoundation")
        if not carbon_path or not cf_path:
            return None

        carbon = ctypes.CDLL(carbon_path)
        cf = ctypes.CDLL(cf_path)

        carbon.TISCopyCurrentKeyboardLayoutInputSource.restype = ctypes.c_void_p
        carbon.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        carbon.TISGetInputSourceProperty.restype = ctypes.c_void_p
        cf.CFDataGetBytePtr.argtypes = [ctypes.c_void_p]
        cf.CFDataGetBytePtr.restype = ctypes.c_void_p
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        source = carbon.TISCopyCurrentKeyboardLayoutInputSource()
        if not source:
            return None
        try:
            key_ptr = ctypes.c_void_p.in_dll(carbon, "kTISPropertyUnicodeKeyLayoutData")
            layout_data = carbon.TISGetInputSourceProperty(source, key_ptr)
            if not layout_data:
                return None
            layout_ptr = cf.CFDataGetBytePtr(layout_data)
            if not layout_ptr:
                return None

            carbon.LMGetKbdType.restype = ctypes.c_uint32
            kbd_type = carbon.LMGetKbdType()
            carbon.UCKeyTranslate.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint16,
                ctypes.c_uint16,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_size_t),
                ctypes.POINTER(ctypes.c_uint16),
            ]
            carbon.UCKeyTranslate.restype = ctypes.c_int32

            target = ch.lower()
            chars_buf = (ctypes.c_uint16 * 4)()
            for code in range(128):
                dead_state = ctypes.c_uint32(0)
                actual_len = ctypes.c_size_t(0)
                status = carbon.UCKeyTranslate(
                    layout_ptr,
                    code,
                    0,  # kUCKeyActionDown
                    0,  # no modifiers
                    kbd_type,
                    1,  # kUCKeyTranslateNoDeadKeysBit
                    ctypes.byref(dead_state),
                    4,
                    ctypes.byref(actual_len),
                    chars_buf,
                )
                if status == 0 and actual_len.value == 1:
                    if chr(chars_buf[0]).lower() == target:
                        return code
            return None
        finally:
            cf.CFRelease(source)
    except Exception:
        return None


def resolve_key_combo(combo: str, *, use_layout: bool = True) -> tuple[int | None, int]:
    parts = [p.strip().lower() for p in re.split(r"[+\s]+", combo or "") if p.strip()]
    flags = 0
    keycode: int | None = None
    for part in parts:
        if part in _MOD_FLAGS:
            flags |= _MOD_FLAGS[part]
        elif len(part) == 1 and use_layout:
            mapped = _carbon_keycode_for_char(part)
            keycode = mapped if mapped is not None else _KEY_CODES.get(part)
        elif part in _KEY_CODES:
            keycode = _KEY_CODES[part]
    return keycode, flags


def ax_select_all_focused(pid: int) -> tuple[bool, str]:
    # Background apps often ignore synthetic Cmd+A; AXSelectedTextRange readback verifies selection.
    if platform.system() != "Darwin" or not pid:
        return False, "unsupported"
    try:
        import ApplicationServices as _AS
        from CoreFoundation import CFRange

        ax_app = _AS.AXUIElementCreateApplication(int(pid))
        if ax_app is None:
            return False, "no_app"
        err, focused = _AS.AXUIElementCopyAttributeValue(ax_app, "AXFocusedUIElement", None)
        if err != 0 or focused is None:
            return False, "no_focused_element"

        err_r, role = _AS.AXUIElementCopyAttributeValue(focused, "AXRole", None)
        err_sr, subrole = _AS.AXUIElementCopyAttributeValue(focused, "AXSubrole", None)
        if (err_r == 0 and role == "AXSecureTextField") or (err_sr == 0 and subrole == "AXSecureTextField"):
            return False, "secure_field"
        if role not in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"):
            return False, "not_text_field"

        err_v, val = _AS.AXUIElementCopyAttributeValue(focused, "AXValue", None)
        if err_v != 0 or not isinstance(val, str):
            return False, "unreadable_value"

        utf16_len = len(val.encode("utf-16-le")) // 2
        desired = CFRange(0, utf16_len)
        ax_range = _AS.AXValueCreate(_AS.kAXValueCFRangeType, desired)
        if ax_range is None:
            return False, "range_create_failed"
        set_err = _AS.AXUIElementSetAttributeValue(focused, "AXSelectedTextRange", ax_range)
        if set_err != 0:
            return False, "range_not_settable"

        err_chk, live_range_val = _AS.AXUIElementCopyAttributeValue(focused, "AXSelectedTextRange", None)
        if err_chk != 0 or live_range_val is None:
            return False, "selection_unverified"
        ok_extract, live_range = _AS.AXValueGetValue(live_range_val, _AS.kAXValueCFRangeType, None)
        if not ok_extract or live_range.location != 0 or live_range.length != utf16_len:
            return False, "selection_unverified"
        return True, "ax-select-all"
    except Exception as exc:
        return False, str(exc)


def list_on_screen_windows() -> list[WindowEntry]:
    if platform.system() != "Darwin":
        return []
    ok, raw_bridge = mac_bridge.try_call("input.list_windows", timeout=2.0)
    if ok and isinstance(raw_bridge, list):
        return [
            WindowEntry(
                window_id=int(w.get("window_id", 0)),
                owner_pid=int(w.get("owner_pid", 0)),
                owner_name=str(w.get("owner_name", "") or ""),
                layer=int(w.get("layer", 0)),
                x=float(w.get("x", 0.0)),
                y=float(w.get("y", 0.0)),
                width=float(w.get("width", 0.0)),
                height=float(w.get("height", 0.0)),
                alpha=float(w.get("alpha", 1.0)),
            )
            for w in raw_bridge
            if isinstance(w, dict)
        ]
    try:
        import Quartz

        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        raw = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
        out: list[WindowEntry] = []
        for w in raw:
            bounds = w.get("kCGWindowBounds") or {}
            out.append(
                WindowEntry(
                    window_id=int(w.get("kCGWindowNumber", 0)),
                    owner_pid=int(w.get("kCGWindowOwnerPID", 0)),
                    owner_name=str(w.get("kCGWindowOwnerName", "") or ""),
                    layer=int(w.get("kCGWindowLayer", 0)),
                    x=float(bounds.get("X", 0.0)),
                    y=float(bounds.get("Y", 0.0)),
                    width=float(bounds.get("Width", 0.0)),
                    height=float(bounds.get("Height", 0.0)),
                    alpha=float(w.get("kCGWindowAlpha", 1.0)),
                )
            )
        return out
    except Exception as exc:
        LOGGER.debug("cgevent_poster: CGWindowListCopyWindowInfo failed: %s", exc)
        return []


class CGEventPoster:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held = HeldState()
        self._source: Any = None
        self._own_pid = os.getpid()

    def _get_source(self) -> Any:
        if self._source is not None:
            return self._source
        import Quartz

        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        if src is not None:
            Quartz.CGEventSourceSetUserData(src, LOKI_EVENT_TAG)
            Quartz.CGEventSourceSetLocalEventsSuppressionInterval(src, 0.0)
        self._source = src
        return src

    @staticmethod
    def _tag(ev: Any, flags: int | None = None) -> None:
        import Quartz

        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, LOKI_EVENT_TAG)
        if flags is not None:
            Quartz.CGEventSetFlags(ev, flags)

    @staticmethod
    def _deliver(ev: Any, target_pid: int | None, mode: ExecutionMode) -> str:
        import Quartz

        if mode == "background" and target_pid:
            Quartz.CGEventPostToPid(int(target_pid), ev)
            return "pid-events"
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return "hid-events"

    @staticmethod
    def _bridge_post(op: str, params: dict[str, Any], *, timeout: float = 5.0) -> PostResult | None:
        ok_b, res_b = mac_bridge.try_call(op, params, timeout=timeout)
        if ok_b and isinstance(res_b, dict):
            return PostResult(
                bool(res_b.get("ok")),
                str(res_b.get("via", "none")),
                message=str(res_b.get("message", "")),
                error=str(res_b.get("error", "")),
            )
        return None

    def click(
        self,
        x: float,
        y: float,
        *,
        target_pid: int | None = None,
        mode: ExecutionMode | None = None,
        click_count: int = 1,
    ) -> PostResult:
        if platform.system() != "Darwin":
            return PostResult(False, "none", error="CGEventPoster requires macOS")

        active_mode = mode or execution_mode()
        windows = list_on_screen_windows()

        if active_mode == "drive" and target_pid:
            blocker = find_blocking_window(
                windows,
                target_pid,
                x,
                y,
                exclude_pids=frozenset({self._own_pid}),
            )
            if blocker is not None:
                who = f" ({blocker.owner_name})" if blocker.owner_name else ""
                return PostResult(
                    False,
                    "none",
                    error=f"off_target_window: point ({int(x)},{int(y)}) is blocked by another window{who}",
                )

        window_id = (
            find_target_window_id(windows, target_pid, x, y)
            if (active_mode == "background" and target_pid)
            else None
        )

        bridged = self._bridge_post(
            "input.click",
            {
                "x": float(x),
                "y": float(y),
                "target_pid": int(target_pid) if target_pid is not None else None,
                "window_id": int(window_id) if window_id is not None else None,
                "mode": active_mode,
                "click_count": max(1, int(click_count)),
            },
        )
        if bridged is not None:
            return bridged

        try:
            import Quartz

            src = self._get_source()
            point = (float(x), float(y))
            via = "hid-events"
            with self._lock:
                self._held.mouse_down = True
                self._held.pressed_at = point
                self._held.target_pid = target_pid if active_mode == "background" else None
                try:
                    for state in range(1, max(1, click_count) + 1):
                        down = Quartz.CGEventCreateMouseEvent(
                            src, Quartz.kCGEventLeftMouseDown, point, Quartz.kCGMouseButtonLeft
                        )
                        up = Quartz.CGEventCreateMouseEvent(
                            src, Quartz.kCGEventLeftMouseUp, point, Quartz.kCGMouseButtonLeft
                        )
                        if down is None or up is None:
                            return PostResult(False, "none", error="Could not create mouse CGEvent")
                        for ev in (down, up):
                            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, state)
                            if window_id is not None:
                                Quartz.CGEventSetIntegerValueField(ev, _FIELD_WINDOW_UNDER_POINTER, window_id)
                                Quartz.CGEventSetIntegerValueField(ev, _FIELD_WINDOW_THAT_CAN_HANDLE, window_id)
                            self._tag(ev)
                        via = self._deliver(down, target_pid, active_mode)
                        time.sleep(0.01)
                        self._deliver(up, target_pid, active_mode)
                finally:
                    self._held.mouse_down = False
                    self._held.pressed_at = None
            return PostResult(True, via, message=f"Clicked ({int(x)},{int(y)}) via {via}")
        except Exception as exc:
            self.release_all()
            return PostResult(False, "none", error=str(exc))

    def type_text(
        self,
        text: str,
        *,
        target_pid: int | None = None,
        mode: ExecutionMode | None = None,
    ) -> PostResult:
        if platform.system() != "Darwin":
            return PostResult(False, "none", error="CGEventPoster requires macOS")
        if not text:
            return PostResult(False, "none", error="Empty text")

        active_mode = mode or execution_mode()
        bridged = self._bridge_post(
            "input.type_text",
            {
                "text": text,
                "target_pid": int(target_pid) if target_pid is not None else None,
                "mode": active_mode,
            },
            timeout=max(5.0, len(text) * 0.02 + 2.0),
        )
        if bridged is not None:
            return bridged
        try:
            import Quartz

            src = self._get_source()
            via = "hid-events"
            with self._lock:
                for i in range(0, len(text), _UNICODE_CHUNK_LEN):
                    chunk = text[i : i + _UNICODE_CHUNK_LEN]
                    for is_down in (True, False):
                        ev = Quartz.CGEventCreateKeyboardEvent(src, 0, is_down)
                        if ev is None:
                            return PostResult(False, "none", error="Could not create unicode CGEvent")
                        Quartz.CGEventKeyboardSetUnicodeString(ev, len(chunk), chunk)
                        self._tag(ev, flags=0)
                        via = self._deliver(ev, target_pid, active_mode)
                    time.sleep(0.005)
            return PostResult(True, via, message=f"Typed {len(text)} chars via {via}")
        except Exception as exc:
            self.release_all()
            return PostResult(False, "none", error=str(exc))

    def key_combo(
        self,
        combo: str,
        *,
        target_pid: int | None = None,
        mode: ExecutionMode | None = None,
    ) -> PostResult:
        if platform.system() != "Darwin":
            return PostResult(False, "none", error="CGEventPoster requires macOS")

        keycode, flags = resolve_key_combo(combo)
        if keycode is None:
            return PostResult(False, "none", error=f"Unsupported key combo: {combo!r}")

        active_mode = mode or execution_mode()
        if active_mode == "background" and target_pid:
            parts = {p.strip().lower() for p in re.split(r"[+\s]+", combo or "") if p.strip()}
            if parts in ({"cmd", "a"}, {"command", "a"}):
                ok_sel, via_sel = ax_select_all_focused(target_pid)
                if ok_sel:
                    return PostResult(True, via_sel, message=f"Selected all via {via_sel}")

        bridged = self._bridge_post(
            "input.key_combo",
            {
                "keycode": int(keycode),
                "flags": int(flags),
                "target_pid": int(target_pid) if target_pid is not None else None,
                "mode": active_mode,
                "combo": combo,
            },
        )
        if bridged is not None:
            return bridged

        try:
            import Quartz

            src = self._get_source()
            via = "hid-events"
            with self._lock:
                self._held.keys.append(keycode)
                self._held.target_pid = target_pid if active_mode == "background" else None
                try:
                    down = Quartz.CGEventCreateKeyboardEvent(src, keycode, True)
                    up = Quartz.CGEventCreateKeyboardEvent(src, keycode, False)
                    if down is None or up is None:
                        return PostResult(False, "none", error=f"Could not create key CGEvent for {combo!r}")
                    self._tag(down, flags=flags)
                    self._tag(up, flags=flags)
                    via = self._deliver(down, target_pid, active_mode)
                    time.sleep(0.01)
                    self._deliver(up, target_pid, active_mode)
                finally:
                    if keycode in self._held.keys:
                        self._held.keys.remove(keycode)
            return PostResult(True, via, message=f"Pressed {combo} via {via}")
        except Exception as exc:
            self.release_all()
            return PostResult(False, "none", error=str(exc))

    def scroll(
        self,
        dy: int,
        *,
        dx: int = 0,
        x: float | None = None,
        y: float | None = None,
        target_pid: int | None = None,
        mode: ExecutionMode | None = None,
    ) -> PostResult:
        if platform.system() != "Darwin":
            return PostResult(False, "none", error="CGEventPoster requires macOS")

        active_mode = mode or execution_mode()
        bridged = self._bridge_post(
            "input.scroll",
            {
                "dy": int(dy),
                "dx": int(dx),
                "x": float(x) if x is not None else None,
                "y": float(y) if y is not None else None,
                "target_pid": int(target_pid) if target_pid is not None else None,
                "mode": active_mode,
            },
        )
        if bridged is not None:
            return bridged
        try:
            import Quartz

            src = self._get_source()
            ev = Quartz.CGEventCreateScrollWheelEvent(
                src, Quartz.kCGScrollEventUnitLine, 2, int(dy), int(dx)
            )
            if ev is None:
                return PostResult(False, "none", error="Could not create scroll CGEvent")
            if x is not None and y is not None:
                Quartz.CGEventSetLocation(ev, (float(x), float(y)))
            self._tag(ev)
            via = self._deliver(ev, target_pid, active_mode)
            return PostResult(True, via, message=f"Scrolled dy={dy} via {via}")
        except Exception as exc:
            return PostResult(False, "none", error=str(exc))

    def release_all(self) -> int:
        released = 0
        if platform.system() != "Darwin":
            with self._lock:
                released = len(self._held.keys) + (1 if self._held.mouse_down else 0)
                self._held = HeldState()
            return released

        ok_b, res_b = mac_bridge.try_call("input.release_all", timeout=2.0)
        if ok_b and isinstance(res_b, dict):
            with self._lock:
                self._held = HeldState()
            return int(res_b.get("released", 0))

        try:
            import Quartz

            src = self._get_source()
            with self._lock:
                pid = self._held.target_pid
                mode: ExecutionMode = "background" if pid else "drive"
                if self._held.mouse_down:
                    pt = self._held.pressed_at or (0.0, 0.0)
                    up = Quartz.CGEventCreateMouseEvent(
                        src, Quartz.kCGEventLeftMouseUp, pt, Quartz.kCGMouseButtonLeft
                    )
                    if up is not None:
                        self._tag(up)
                        self._deliver(up, pid, mode)
                    released += 1
                for code in list(self._held.keys):
                    up = Quartz.CGEventCreateKeyboardEvent(src, code, False)
                    if up is not None:
                        self._tag(up, flags=0)
                        self._deliver(up, pid, mode)
                    released += 1
                self._held = HeldState()
        except Exception as exc:
            LOGGER.debug("cgevent_poster: release_all error: %s", exc)
        return released


_POSTER: CGEventPoster | None = None


def get_poster() -> CGEventPoster:
    global _POSTER
    if _POSTER is None:
        _POSTER = CGEventPoster()
    return _POSTER
