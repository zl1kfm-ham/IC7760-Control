# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""CI-V command scheduler.

Why: firing commands at the radio as fast as they are generated causes three
problems - the radio's input overruns, replies can't be matched to requests,
and a poll reply that was already on its way can overwrite something the user
just changed (a late "PTT off" status after a newer "PTT on", or the dial
jumping back after a tune).

Rules:
* One command in flight at a time; the next is sent when the radio answers
  (FB/FA for a set, the matching frame for a read) or after a timeout.
* Priorities: PTT > user settings > reads > background polling.
* Coalescing: a set with the same key as one still queued replaces its value
  (spinning the dial sends only the latest frequency); a read already queued
  isn't queued twice.
* Stale-reply rejection: every set bumps a generation number for its key; a
  read reply is dropped if a newer set for that key was issued after the read
  was sent.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Hashable

from . import civ

PRIO_PTT, PRIO_SET, PRIO_READ, PRIO_POLL = 0, 1, 2, 3


@dataclass
class Command:
    cmd: int
    payload: tuple
    prio: int
    key: Hashable | None
    is_read: bool
    expect_sub: int | None = None
    gen: int = 0
    sent_at: float = 0.0
    done: bool = field(default=False, repr=False)


class CivScheduler:
    def __init__(self, write: Callable[[Command], None], timeout: float = 0.25,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._write = write
        self.timeout = timeout
        self._clock = clock
        self._queues: list[deque[Command]] = [deque() for _ in range(4)]
        self._pending: dict[Hashable, Command] = {}
        self._gen: dict[Hashable, int] = {}
        self.in_flight: Command | None = None
        self._pumping = False
        self._again = False
        self.stats = {"sent": 0, "replies": 0, "timeouts": 0, "stale": 0, "ng": 0, "coalesced": 0}
        self.rtt_ms: float | None = None   # smoothed command round-trip time
        self.on_problem: Callable[[str, Command], None] = lambda _what, _c: None

    # ------------------------------------------------------------ submit
    def submit_set(self, cmd: int, *payload, key: Hashable | None = None, prio: int = PRIO_SET) -> None:
        if key is not None:
            self._gen[key] = self._gen.get(key, 0) + 1
            old = self._pending.get(("set", key))
            if old is not None and not old.done:
                old.cmd, old.payload = cmd, payload
                self.stats["coalesced"] += 1
                return
        c = Command(cmd, payload, prio, key, False)
        if key is not None:
            self._pending[("set", key)] = c
        self._queues[prio].append(c)

    def submit_read(self, cmd: int, *payload, key: Hashable | None = None, prio: int = PRIO_POLL) -> None:
        pk = ("read", key if key is not None else (cmd, payload))
        old = self._pending.get(pk)
        if old is not None and not old.done:
            return
        sub = payload[0] if payload and isinstance(payload[0], int) else None
        c = Command(cmd, payload, prio, key, True, expect_sub=sub)
        self._pending[pk] = c
        self._queues[prio].append(c)

    def drain_sets(self) -> list[Command]:
        """Remove and return every queued set command, highest priority first (reads dropped)."""
        out = [c for q in self._queues for c in q if not c.is_read]
        self.clear()
        return out

    def clear(self) -> None:
        for q in self._queues:
            q.clear()
        self._pending.clear()
        self.in_flight = None

    @property
    def depth(self) -> int:
        return sum(len(q) for q in self._queues)

    # ------------------------------------------------------------ replies
    def on_frame(self, f: civ.Frame) -> bool:
        """Match a frame from the radio to the in-flight command.
        Returns False if the frame is a stale read reply that must be ignored."""
        c = self.in_flight
        if c is None:
            return True
        if f.cmd in (civ.OK, civ.NG):
            if f.cmd == civ.NG:
                self.stats["ng"] += 1
                self.on_problem("rejected (NG)", c)
            self._complete()
            return True
        if c.is_read and self._matches(c, f):
            self._complete()
            if c.key is not None and c.gen != self._gen.get(c.key, 0):
                self.stats["stale"] += 1
                return False
        return True

    @staticmethod
    def _matches(c: Command, f: civ.Frame) -> bool:
        if c.cmd == civ.CMD_RX and len(c.payload) >= 2:
            # 29 <rx> <cmd> [sub]: the radio may answer with or without the 29 wrapper
            rx, inner = c.payload[0], c.payload[1]
            isub = c.payload[2] if len(c.payload) > 2 and isinstance(c.payload[2], int) else None
            b = f.body
            if f.cmd == civ.CMD_RX:
                return len(b) >= 2 and b[0] == rx and b[1] == inner and (isub is None or (len(b) > 2 and b[2] == isub))
            return f.cmd == inner and (isub is None or (b and b[0] == isub))
        return f.cmd == c.cmd and (c.expect_sub is None or bool(f.body and f.body[0] == c.expect_sub))

    def _complete(self) -> None:
        c = self.in_flight
        if c is not None:
            c.done = True
            self.stats["replies"] += 1
            rtt = (self._clock() - c.sent_at) * 1000
            self.rtt_ms = rtt if self.rtt_ms is None else self.rtt_ms * 0.9 + rtt * 0.1
        self.in_flight = None

    # ------------------------------------------------------------ sending
    def pump(self) -> None:
        if self._pumping:          # re-entered from a synchronous reply: let the outer loop continue
            self._again = True
            return
        self._pumping = True
        try:
            while True:
                self._again = False
                self._pump_once()
                if not self._again:
                    break
        finally:
            self._pumping = False

    def _pump_once(self) -> None:
        now = self._clock()
        if self.in_flight is not None:
            if now - self.in_flight.sent_at < self.timeout:
                return
            self.stats["timeouts"] += 1
            self.on_problem("no reply (timeout)", self.in_flight)
            self.in_flight.done = True
            self.in_flight = None
        for q in self._queues:
            if q:
                c = q.popleft()
                break
        else:
            return
        if c.is_read and c.key is not None:
            c.gen = self._gen.get(c.key, 0)
        c.sent_at = now
        self.in_flight = c
        # forget the coalescing slot so new submits queue a fresh command
        for pk in (("set", c.key), ("read", c.key if c.key is not None else (c.cmd, c.payload))):
            if self._pending.get(pk) is c:
                del self._pending[pk]
        self.stats["sent"] += 1
        self._write(c)
