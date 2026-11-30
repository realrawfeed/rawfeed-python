"""A line-fed parser for server-sent events (the WHATWG event stream format)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional


@dataclass(frozen=True)
class ServerSentEvent:
    event: str
    data: str
    id: Optional[str]
    retry: Optional[int] = None


class SSEDecoder:
    """Feed it lines without their line endings; it returns each complete event.

    ``last_event_id`` follows the spec: an ``id:`` field sets it for the
    event it's in and every later one until another ``id:`` changes it.
    ``retry`` is the reconnection time in milliseconds the server asked for.
    """

    def __init__(self, last_event_id: Optional[str] = None) -> None:
        self.last_event_id = last_event_id
        self.retry: Optional[int] = None
        self._event = ""
        self._data: List[str] = []
        self._has_fields = False

    def feed(self, line: str) -> Optional[ServerSentEvent]:
        if line == "":
            return self._dispatch()
        if line.startswith(":"):
            return None
        name, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if name == "event":
            self._event = value
            self._has_fields = True
        elif name == "data":
            self._data.append(value)
            self._has_fields = True
        elif name == "id":
            if "\x00" not in value:
                self.last_event_id = value
            self._has_fields = True
        elif name == "retry":
            if value.isdigit():
                self.retry = int(value)
        return None

    def _dispatch(self) -> Optional[ServerSentEvent]:
        # Per the spec, a block with no data lines dispatches nothing (an
        # id: in it still updated last_event_id above).
        if not self._has_fields or not self._data:
            self._event = ""
            self._data = []
            self._has_fields = False
            return None
        event = ServerSentEvent(
            event=self._event or "message",
            data="\n".join(self._data),
            id=self.last_event_id,
            retry=self.retry,
        )
        self._event = ""
        self._data = []
        self._has_fields = False
        return event
