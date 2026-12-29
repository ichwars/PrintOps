"""The PN5180 frame handshake and its reset timing (#4044).

Two waits were wrong, and both cost time on every poll:

- ``_wait_busy`` waited up to 10 ms for BUSY to go HIGH. BUSY rises while the
  frame is still being sent, so after a short command it is often LOW again
  before NSS even returns HIGH: the HIGH never comes and the poll waits the full
  10 ms for nothing. The wait is 1 ms now, and the wait for BUSY LOW covers the
  case where the command is still running.
- ``_cs_low`` started a frame without asking whether the chip was ready. The
  datasheet asks for BUSY LOW before a frame, so a frame sent during an earlier
  one is lost.

The reset kept its long sleeps (50 ms + 100 ms + 50 ms) where the datasheet asks
for 10 us of RESET_N LOW and 2.3-2.5 ms of boot time.
"""

from __future__ import annotations

import types
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def pn5180_mod():
    from daemon import pn5180

    return pn5180


class BusyLines:
    """GPIO lines of a PN5180 whose BUSY is HIGH during the given [start, end) spans, on a fake clock."""

    def __init__(self, mod, monkeypatch, busy=()):
        self.mod = mod
        self.busy = list(busy)
        self.now = 0.0
        self.nss_low_at: list[float] = []
        self.rst_at: list[tuple[float, object]] = []
        monkeypatch.setattr(mod, "time", types.SimpleNamespace(sleep=self._sleep, monotonic=lambda: self.now))

    def _sleep(self, seconds):
        self.now += seconds

    def get_value(self, pin):
        assert pin == self.mod.BUSY_PIN
        high = any(start <= self.now < end for start, end in self.busy)
        value = self.mod.gpiod.line.Value
        return value.ACTIVE if high else value.INACTIVE

    def set_value(self, pin, value):
        if pin == self.mod.NSS_PIN and value == self.mod.gpiod.line.Value.INACTIVE:
            self.nss_low_at.append(self.now)
        if pin == self.mod.RST_PIN:
            self.rst_at.append((self.now, value))

    def reader(self):
        nfc = self.mod.PN5180.__new__(self.mod.PN5180)
        nfc._lines = self
        nfc._spi = MagicMock()
        nfc._spi.xfer2 = lambda data: [0] * len(data)
        return nfc


class TestBusyHandshake:
    """BUSY LOW before a frame, and only a short wait for BUSY HIGH after a command."""

    def test_a_command_already_done_does_not_wait_10_ms(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch)

        lines.reader().write_reg(0x03, 0xFFFFFFFF)

        assert lines.now < 0.002

    def test_a_command_still_running_is_waited_for(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch, busy=[(0.0005, 0.030)])

        lines.reader().write_reg(0x03, 0xFFFFFFFF)

        assert 0.030 <= lines.now < 0.032

    def test_nss_goes_low_only_once_busy_is_low(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch, busy=[(0.0, 0.020)])

        lines.reader().write_reg(0x03, 0xFFFFFFFF)

        assert len(lines.nss_low_at) == 1
        assert lines.nss_low_at[0] >= 0.020

    def test_reading_the_response_waits_for_busy_low_too(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch, busy=[(0.0, 0.020)])

        lines.reader()._read_response(4)

        assert lines.nss_low_at[0] >= 0.020

    def test_busy_stuck_high_is_a_timeout_and_sends_nothing(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch, busy=[(0.0, float("inf"))])

        with pytest.raises(TimeoutError):
            lines.reader().write_reg(0x03, 0xFFFFFFFF)

        assert lines.nss_low_at == []


class TestReset:
    """The reset waits are short, but keep the datasheet's minimums and the wait for BUSY LOW."""

    def test_the_datasheet_times_are_kept(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch)

        lines.reader().reset()

        value = pn5180_mod.gpiod.line.Value
        (low_at, low), (high_at, high) = lines.rst_at
        assert (low, high) == (value.INACTIVE, value.ACTIVE)
        assert high_at - low_at >= 10e-6  # t_reset, Table 129
        assert lines.now - high_at >= 2.5e-3  # t_boot, Table 141

    def test_a_reader_still_booting_is_waited_for(self, pn5180_mod, monkeypatch):
        lines = BusyLines(pn5180_mod, monkeypatch, busy=[(0.0, 0.300)])

        lines.reader().reset()

        assert lines.now >= 0.300
