# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
from ic9700ctl import civ
from ic9700ctl.scheduler import PRIO_POLL, PRIO_PTT, PRIO_READ, PRIO_SET, CivScheduler


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def make():
    sent = []
    clk = Clock()
    s = CivScheduler(sent.append, timeout=0.25, clock=clk)
    return s, sent, clk


def frame(cmd, *body):
    return civ.Frame(0xE0, 0xB2, cmd, bytes(body))


OK = frame(civ.OK)


def test_one_in_flight_and_priority():
    s, sent, _ = make()
    s.submit_read(civ.CMD_METER, civ.MTR_S, key="s", prio=PRIO_POLL)
    s.submit_set(civ.CMD_SEL_FREQ, 0, b"\x00", key=("freq", 0), prio=PRIO_SET)
    s.submit_set(civ.CMD_TX, 0x00, 0x01, key="ptt", prio=PRIO_PTT)
    s.pump()
    assert [c.cmd for c in sent] == [civ.CMD_TX]          # PTT first, only one in flight
    s.on_frame(OK); s.pump()
    assert sent[-1].cmd == civ.CMD_SEL_FREQ
    s.on_frame(OK); s.pump()
    assert sent[-1].cmd == civ.CMD_METER


def test_set_coalescing_sends_latest_value_only():
    s, sent, _ = make()
    s.submit_set(civ.CMD_METER, 0x99, key="blocker")       # occupies the line
    s.pump()
    for hz in (1, 2, 3):
        s.submit_set(civ.CMD_SEL_FREQ, 0, hz, key=("freq", 0))
    s.on_frame(OK); s.pump()
    freq_cmds = [c for c in sent if c.cmd == civ.CMD_SEL_FREQ]
    assert len(freq_cmds) == 1 and freq_cmds[0].payload == (0, 3)
    assert s.stats["coalesced"] == 2


def test_duplicate_reads_not_queued_twice():
    s, sent, _ = make()
    for _ in range(5):
        s.submit_read(civ.CMD_METER, civ.MTR_S, key="s")
    assert s.depth == 1


def test_stale_read_reply_is_dropped():
    s, sent, _ = make()
    s.submit_read(civ.CMD_SEL_FREQ, 0, key=("freq", 0), prio=PRIO_READ)
    s.pump()                                                # read in flight
    s.submit_set(civ.CMD_SEL_FREQ, 0, 9, key=("freq", 0))   # user tunes meanwhile
    reply = frame(civ.CMD_SEL_FREQ, 0, 0, 0, 0, 7, 0)       # old frequency from the radio
    assert s.on_frame(reply) is False                       # must not overwrite the new tune
    assert s.stats["stale"] == 1


def test_late_ptt_status_cannot_undo_newer_ptt():
    s, sent, _ = make()
    s.submit_read(civ.CMD_TX, 0x00, key="ptt", prio=PRIO_READ)
    s.pump()                                                # TX status read in flight (radio: RX)
    s.submit_set(civ.CMD_TX, 0x00, 0x01, key="ptt", prio=PRIO_PTT)
    assert s.on_frame(frame(civ.CMD_TX, 0x00, 0x00)) is False


def test_fresh_read_reply_accepted():
    s, sent, _ = make()
    s.submit_read(civ.CMD_SEL_FREQ, 0, key=("freq", 0))
    s.pump()
    assert s.on_frame(frame(civ.CMD_SEL_FREQ, 0, 0, 0, 0, 7, 0)) is True


def test_timeout_moves_on():
    s, sent, clk = make()
    s.submit_read(civ.CMD_METER, 1, key="a")
    s.submit_read(civ.CMD_METER, 2, key="b")
    s.pump()
    clk.t = 0.1; s.pump()
    assert len(sent) == 1
    clk.t = 0.3; s.pump()
    assert len(sent) == 2 and s.stats["timeouts"] == 1


def test_unrelated_frames_do_not_complete_read():
    s, sent, _ = make()
    s.submit_read(civ.CMD_METER, civ.MTR_S, key="s")
    s.pump()
    s.on_frame(frame(civ.CMD_SCOPE, 0x00, 0x00, 0x01, 0x15))   # scope data arriving meanwhile
    assert s.in_flight is not None
    s.on_frame(frame(civ.CMD_METER, civ.MTR_S, 0x01, 0x20))
    assert s.in_flight is None
