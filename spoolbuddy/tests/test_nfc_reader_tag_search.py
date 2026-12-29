"""The tag search survives one missed answer and one reader error (#4044).

Two situations are covered, both of which the reader used to get wrong:

- A tag that lies on the reader and misses one answer was reported as removed
  after three misses, because only the idle path reset the PN5180 that a missed
  ``activate_type_a`` leaves corrupted. The tries that followed could not see the
  tag, so the misses kept counting.
- A single reader error set ``ok`` to False, and ``nfc_poll_loop`` skipped every
  poll while ``ok`` was False: the search stopped until the service restarted.
  A reader that stays broken is now polled on with a growing wait, and the log
  keeps the first error and every tenth after it instead of one line per poll.
"""

from __future__ import annotations

import asyncio
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from daemon import nfc_reader
from daemon.config import Config
from daemon.main import nfc_poll_loop
from daemon.nfc_reader import MISS_THRESHOLD, NFCReader, NFCState


class DeafReader:
    """A PN5180 that, after a try without an answer, hears nothing until it is reset."""

    UID = bytes.fromhex("04A1B2C3D4E5F6")

    def __init__(self, misses=(), errors=(), removed_at=None):
        self.misses = misses  # numbers of the tries the tag on the reader does not answer
        self.errors = errors  # numbers of the tries that raise
        self.removed_at = removed_at  # number of the first try without a tag
        self.tries = 0
        self.resets = 0
        self.deaf = False

    def reset(self):
        self.resets += 1
        self.deaf = False

    def load_rf_config(self, _tx, _rx):
        pass

    def rf_on(self):
        pass

    def rf_off(self):
        pass

    def set_transceive_mode(self):
        pass

    def read_bambu_tag(self, _uid):  # a Mifare Classic tag without data
        return None

    def activate_type_a(self):
        self.tries += 1
        if self.tries in self.errors:
            raise TimeoutError("BUSY timeout")
        gone = self.removed_at is not None and self.tries >= self.removed_at
        if self.deaf or gone or self.tries in self.misses:
            self.deaf = True
            return None
        return self.UID, 0x08


def _polling(nfc: DeafReader, monkeypatch) -> NFCReader:
    monkeypatch.setattr(nfc_reader, "time", types.SimpleNamespace(sleep=lambda _s: None, monotonic=lambda: 0.0))
    reader = NFCReader()  # no hardware in the tests, so it starts without a reader
    reader._nfc = nfc
    reader._ok = True
    return reader


class TestMissWithTagPresent:
    """One missed answer must not report a tag as removed that still lies on the reader."""

    def test_a_single_miss_keeps_the_tag(self, monkeypatch):
        reader = _polling(DeafReader(misses=(3,)), monkeypatch)

        events = [reader.poll()[0] for _ in range(10)]

        assert events == ["tag_detected"] + ["none"] * 9
        assert reader.state == NFCState.TAG_PRESENT

    def test_the_reader_is_reset_only_after_a_miss(self, monkeypatch):
        nfc = DeafReader(misses=(3,))
        reader = _polling(nfc, monkeypatch)

        resets = []
        for _ in range(5):
            reader.poll()
            resets.append(nfc.resets)

        # Try 1 finds the tag (idle poll), try 3 misses, so only try 4 starts with a reset
        assert resets == [1, 1, 1, 2, 2]

    def test_a_removed_tag_is_still_reported_after_the_same_number_of_misses(self, monkeypatch):
        reader = _polling(DeafReader(removed_at=2), monkeypatch)

        events = [reader.poll()[0] for _ in range(1 + MISS_THRESHOLD)]

        assert events == ["tag_detected"] + ["none"] * (MISS_THRESHOLD - 1) + ["tag_removed"]
        assert reader.state == NFCState.IDLE

    def test_a_failed_reset_after_a_miss_does_not_escape_poll(self, monkeypatch):
        nfc = DeafReader(misses=(2,))
        reader = _polling(nfc, monkeypatch)
        reader.poll()
        reader.poll()
        nfc.reset = MagicMock(side_effect=TimeoutError("BUSY timeout"))

        assert reader.poll() == ("none", None)


class TestPollLoopAfterAnError:
    """One reader error must not stop the search until the service is restarted."""

    async def _run(self, nfc, until) -> AsyncMock:
        api = AsyncMock()
        config = Config(
            backend_url="http://localhost:5000",
            api_key="test-key",
            device_id="dev-1",
            hostname="test-host",
            nfc_poll_interval=0.0,
        )

        async def _inline_to_thread(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        with patch.object(asyncio, "to_thread", _inline_to_thread):
            task = asyncio.create_task(nfc_poll_loop(config, api, {"nfc": nfc, "display": MagicMock()}))
            for _ in range(50):
                await asyncio.sleep(0)
                if until(api):
                    break
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        return api

    async def test_the_tag_is_found_after_a_reader_error(self, monkeypatch):
        nfc = DeafReader(errors=(1,))
        reader = _polling(nfc, monkeypatch)
        nfc.close = MagicMock()

        api = await self._run(reader, lambda api: api.tag_scanned.await_count)

        api.tag_scanned.assert_awaited_once()
        assert api.tag_scanned.await_args.kwargs["tag_uid"] == DeafReader.UID.hex().upper()
        assert reader.ok

    def test_ok_is_false_until_a_poll_succeeds_again(self, monkeypatch):
        reader = _polling(DeafReader(errors=(1,)), monkeypatch)

        reader.poll()
        assert not reader.ok
        assert reader.available

        reader.poll()
        assert reader.ok

    def test_with_a_tag_present_the_poll_after_an_error_starts_with_a_full_reset(self, monkeypatch):
        nfc = DeafReader(errors=(3,))
        reader = _polling(nfc, monkeypatch)
        reader._init_rf = MagicMock(wraps=reader._init_rf)

        full_resets = []
        for _ in range(5):
            reader.poll()
            full_resets.append(reader._init_rf.call_count)

        # Try 1 finds the tag (idle poll), try 3 fails, so only try 4 starts with a full reset
        assert full_resets == [1, 1, 1, 2, 2]
        assert reader.state == NFCState.TAG_PRESENT

    async def test_without_a_reader_nothing_is_polled(self):
        reader = NFCReader()
        reader._nfc = None
        reader.poll = MagicMock()

        await self._run(reader, lambda api: False)

        assert not reader.available
        reader.poll.assert_not_called()


class TestBrokenReader:
    """A reader that stays broken is polled on, but rarely, and does not flood the log."""

    HOUR = 3600.0

    class Clock:
        def __init__(self):
            self.now = 1000.0

        def sleep(self, seconds):
            self.now += seconds

        def monotonic(self):
            return self.now

    BUSY_STUCK = ("reset", "activate_type_a")  # every command times out
    ACTIVATION_ONLY = ("activate_type_a",)  # the reset still works

    def _broken(self, monkeypatch, calls: tuple[str, ...], tag_present: bool):
        """A reader whose ``calls`` start to time out."""
        clock = self.Clock()
        nfc = DeafReader()
        reader = _polling(nfc, monkeypatch)
        monkeypatch.setattr(nfc_reader, "time", clock)
        if tag_present:
            assert reader.poll()[0] == "tag_detected"
        failed_at: list[float] = []

        def fail(*_args):
            clock.sleep(2.0)
            failed_at.append(clock.now)
            raise TimeoutError("BUSY timeout")

        working = {name: getattr(nfc, name) for name in calls}

        def repair():
            for name, call in working.items():
                setattr(nfc, name, call)

        for name in calls:
            setattr(nfc, name, fail)
        return clock, nfc, reader, failed_at, repair

    @staticmethod
    def _poll_for(clock, reader, seconds) -> list[str]:
        """What nfc_poll_loop does: poll, then wait the poll interval."""
        events = []
        end = clock.now + seconds
        while clock.now < end:
            events.append(reader.poll()[0])
            clock.sleep(0.3)
        return events

    @pytest.mark.parametrize("tag_present", [False, True], ids=["idle", "tag-present"])
    @pytest.mark.parametrize("calls", [BUSY_STUCK, ACTIVATION_ONLY], ids=["busy-stuck", "activation-only"])
    def test_an_hour_with_a_broken_reader_logs_little(self, monkeypatch, caplog, calls, tag_present):
        clock, _nfc, reader, failed_at, _repair = self._broken(monkeypatch, calls, tag_present)

        caplog.clear()
        with caplog.at_level("WARNING", logger="daemon.nfc_reader"):
            events = self._poll_for(clock, reader, self.HOUR)

        assert set(events) == {"none"}
        assert not reader.ok
        # Retried about every 30 s, not every 2.3 s, with a warning for the first and every 10th
        assert 100 < len(failed_at) < 130
        assert len(caplog.records) == 1 + len(failed_at) // nfc_reader.ERROR_LOG_INTERVAL

    def test_the_wait_grows_only_while_errors_keep_coming(self, monkeypatch):
        clock, _nfc, reader, failed_at, _repair = self._broken(monkeypatch, self.BUSY_STUCK, tag_present=False)

        self._poll_for(clock, reader, 300)

        waits = [later - earlier - 2.0 for earlier, later in zip(failed_at, failed_at[1:], strict=False)]
        # The first retries come at the poll interval, so a single error costs no time
        assert all(wait < 0.5 for wait in waits[: nfc_reader.ERROR_FAST_RETRIES])
        slow = waits[nfc_reader.ERROR_FAST_RETRIES :]
        for wait, expected in zip(slow, [1, 2, 4, 8, 16, 30, 30], strict=False):
            assert expected <= wait <= expected + 0.5

    def test_a_reader_that_comes_back_finds_the_tag_and_starts_over(self, monkeypatch, caplog):
        clock, nfc, reader, _failed_at, repair = self._broken(monkeypatch, self.BUSY_STUCK, tag_present=False)
        self._poll_for(clock, reader, 600)

        repair()
        assert "tag_detected" in self._poll_for(clock, reader, nfc_reader.ERROR_RETRY_MAX_S + 1)
        assert reader.ok

        # The next error is logged again and retried at the normal rate
        nfc.errors = (nfc.tries + 1,)
        with caplog.at_level("WARNING", logger="daemon.nfc_reader"):
            caplog.clear()
            reader.poll()
            assert not reader.ok
            assert [r.getMessage() for r in caplog.records] == ["NFC poll error: BUSY timeout"]
            clock.sleep(0.3)
            reader.poll()
        assert reader.ok
        assert reader.state == NFCState.TAG_PRESENT
