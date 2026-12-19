from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any

MAX_BUFFERED_EVENTS = 256


@dataclass(frozen=True)
class VoiceEvent:
    sequence: int
    type: str
    data: dict[str, Any] = field(default_factory=dict)


class VoiceEventLog:
    def __init__(self, max_buffered: int = MAX_BUFFERED_EVENTS):
        self._max_buffered = max_buffered
        self._events: deque[VoiceEvent] = deque()
        self._next_sequence = 1
        self._dropped = 0
        self._changed = threading.Condition()

    def emit(self, event_type: str, **data: Any) -> VoiceEvent:
        with self._changed:
            event = VoiceEvent(self._next_sequence, event_type, data)
            self._next_sequence += 1
            self._events.append(event)
            while len(self._events) > self._max_buffered:
                self._events.popleft()
                self._dropped += 1
            self._changed.notify_all()
            return event

    def wait(self, after: int, timeout: float) -> None:
        with self._changed:
            self._changed.wait_for(lambda: self._next_sequence - 1 > after, timeout)

    def poll(self, after: int = 0) -> tuple[list[VoiceEvent], int, int]:
        with self._changed:
            events = [e for e in self._events if e.sequence > after]
            latest = self._next_sequence - 1
            return events, latest, self._dropped
