#!/usr/bin/env python3
"""Reliability tests for the binaural generator.

Covers the two hardening fixes:
  * rain decode: duration cap, stdout/stderr byte caps, wall-clock deadline,
    child kill/reap, and the bounded cached-PCM read;
  * live playback: writes to the player's stdin are bounded — a wedged audio
    sink is abandoned on STOP/SIGTERM or after a stall deadline, and the
    player child is always terminated/reaped.

No PipeWire is required: the audio sink is simulated with real subprocess
pipes and short, test-patched timeouts.
"""

from __future__ import annotations

import io
import os
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "binaural"
ASSET = ROOT / "assets" / "light-rain.mp3"

# The bundled asset (149.865 s) decodes to exactly this many bytes of
# 48 kHz stereo s16le. Decoding must never truncate it.
EXPECTED_RAIN_PCM_BYTES = 28_774_132
# The bundled asset's length in seconds; the ffmpeg -t cap must be >= this.
ASSET_DURATION_SEC = 149.865

# Upper bound for a STOP/SIGTERM to abandon a blocked write. Must sit below
# binaural.WRITE_STALL_SEC (4.0): a test that allows more than the stall
# deadline would still pass when the interrupt does nothing and the write is
# only abandoned by the stall timeout. Normal cleanup (run_live's finally:
# close stdin, wait, terminate/reap the player) takes about 1.5 s, so 3.5 s
# leaves room on both sides.
ABANDON_BUDGET_SEC = 3.5


def load_binaural():
    from importlib.machinery import SourceFileLoader
    return SourceFileLoader("binaural_rel_mod", str(BIN)).load_module()


B = load_binaural()


def spawn_spy(cmds: list, procs: list):
    """Wrap subprocess.Popen, recording each command and child."""
    real_popen = subprocess.Popen

    def spy(cmd, *args, **kwargs):
        cmds.append([str(c) for c in cmd])
        proc = real_popen(cmd, *args, **kwargs)
        procs.append(proc)
        return proc

    return spy


def make_executable_script(directory: str, name: str, body: str) -> str:
    path = os.path.join(directory, name)
    with open(path, "w") as fh:
        fh.write("#!/usr/bin/env python3\n" + body)
    os.chmod(path, 0o755)
    return path


# Fake ffmpeg bodies. Each is the whole decoder child: stdout/stderr caps and
# the deadline are exercised against the real Popen plumbing.
FAKE_OVERSIZE = r"""
import sys
block = b"\0" * (256 * 1024)
for _ in range(16):  # 4 MiB total; the test patches the cap down to 1 MiB
    sys.stdout.buffer.write(block)
    sys.stdout.buffer.flush()
"""

FAKE_STALL = """
import time
time.sleep(120)
"""

FAKE_CLOSE_PIPES = """
import os
import time
os.close(1)
os.close(2)
time.sleep(120)
"""

FAKE_STDERR_SPAM = """
import sys
sys.stderr.buffer.write(b"E" * (100 * 1024))
sys.stderr.flush()
sys.exit(1)
"""


class TestRainDecodeCaps(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.tmp / "cache")})
        patcher.start()
        self.addCleanup(patcher.stop)
        # Dummy source file; the fake ffmpeg ignores its contents.
        self.src = self.tmp / "fake.mp3"
        self.src.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\0" * 56)

    def _run_decode(self, fake_ffmpeg, *, pcm_cap=None, timeout=None):
        """Run decode_rain_pcm against a fake ffmpeg; return (data, procs, log)."""
        cmds: list = []
        procs: list = []
        err = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                B.shutil, "which",
                new=lambda name: fake_ffmpeg if name == "ffmpeg" else None))
            stack.enter_context(mock.patch.object(
                B.subprocess, "Popen", new=spawn_spy(cmds, procs)))
            stack.enter_context(redirect_stderr(err))
            if pcm_cap is not None:
                stack.enter_context(mock.patch.object(B, "MAX_RAIN_PCM_BYTES", pcm_cap))
            if timeout is not None:
                stack.enter_context(mock.patch.object(B, "RAIN_DECODE_TIMEOUT_SEC", timeout))
            t0 = time.monotonic()
            data = B.decode_rain_pcm(str(self.src))
            elapsed = time.monotonic() - t0
        return data, cmds, procs, err.getvalue(), elapsed

    def test_constants(self):
        self.assertEqual(B.MAX_RAIN_PCM_BYTES,
                         B.MAX_RAIN_DURATION_SEC * B.RATE * B.CHANNELS * 2)
        # The cap must cover the bundled asset (~149.865 s) with margin.
        self.assertGreaterEqual(B.MAX_RAIN_DURATION_SEC, ASSET_DURATION_SEC)
        self.assertEqual(B.MAX_RAIN_STDERR_BYTES, 16 * 1024)

    def test_bundled_rain_fully_decoded_and_duration_cap_passed(self):
        if not ASSET.is_file():
            self.skipTest("light-rain.mp3 missing")
        cmds: list = []
        procs: list = []
        with mock.patch.object(B.subprocess, "Popen", new=spawn_spy(cmds, procs)):
            pcm = B.decode_rain_pcm(str(ASSET))
        # Fully decoded — never truncated by the caps.
        self.assertEqual(len(pcm), EXPECTED_RAIN_PCM_BYTES)
        self.assertEqual(len(procs), 1)
        proc = procs[0]
        proc.wait(timeout=10)  # already exited; just confirm it is reaped
        self.assertEqual(proc.returncode, 0)
        # The duration cap goes to ffmpeg and covers the asset.
        self.assertEqual(len(cmds), 1)
        cmd = cmds[0]
        self.assertIn("-t", cmd)
        cap_sec = float(cmd[cmd.index("-t") + 1])
        self.assertGreaterEqual(cap_sec, ASSET_DURATION_SEC)
        self.assertEqual(cap_sec, float(B.MAX_RAIN_DURATION_SEC))
        # The decoded PCM is cached under XDG and a second call hits it.
        cache = Path(B.rain_cache_path(str(ASSET)))
        self.assertTrue(cache.is_file())
        self.assertEqual(cache.stat().st_size, EXPECTED_RAIN_PCM_BYTES)
        pcm2 = B.decode_rain_pcm(str(ASSET))
        self.assertEqual(len(pcm2), EXPECTED_RAIN_PCM_BYTES)

    def test_oversized_stdout_is_killed_not_cached(self):
        fake = make_executable_script(
            str(self.tmp), "fake-ffmpeg", FAKE_OVERSIZE)
        data, cmds, procs, log, elapsed = self._run_decode(
            fake, pcm_cap=1024 * 1024)
        self.assertEqual(data, b"")
        self.assertLess(elapsed, 20.0)
        self.assertEqual(len(procs), 1)
        proc = procs[0]
        # Killed and reaped, pipes closed — nothing left behind.
        self.assertIsNotNone(proc.poll())
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertTrue(proc.stdout.closed)
        self.assertTrue(proc.stderr.closed)
        self.assertIn("size cap", log)
        # Failed output is never cached.
        self.assertFalse(Path(B.rain_cache_path(str(self.src))).exists())

    def test_stalled_decode_is_killed_at_deadline(self):
        fake = make_executable_script(str(self.tmp), "fake-ffmpeg", FAKE_STALL)
        data, cmds, procs, log, elapsed = self._run_decode(fake, timeout=0.5)
        self.assertEqual(data, b"")
        # The deadline fires long before the fake's 120 s sleep.
        self.assertLess(elapsed, 10.0)
        proc = procs[0]
        self.assertIsNotNone(proc.poll())
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertTrue(proc.stdout.closed)
        self.assertTrue(proc.stderr.closed)
        self.assertIn("timed out", log)

    def test_deadline_covers_child_that_closes_pipes_but_hangs(self):
        fake = make_executable_script(
            str(self.tmp), "fake-ffmpeg", FAKE_CLOSE_PIPES)
        data, cmds, procs, log, elapsed = self._run_decode(fake, timeout=0.5)
        self.assertEqual(data, b"")
        self.assertLess(elapsed, 10.0)
        proc = procs[0]
        self.assertIsNotNone(proc.poll())
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertTrue(proc.stdout.closed)
        self.assertTrue(proc.stderr.closed)
        self.assertIn("did not exit", log)

    def test_stderr_is_capped(self):
        fake = make_executable_script(
            str(self.tmp), "fake-ffmpeg", FAKE_STDERR_SPAM)
        data, cmds, procs, log, elapsed = self._run_decode(fake)
        self.assertEqual(data, b"")
        proc = procs[0]
        self.assertIsNotNone(proc.poll())
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.closed)
        self.assertTrue(proc.stderr.closed)
        # The logged error embeds at most 16 KiB of stderr, not all 100 KiB.
        self.assertLess(len(log), B.MAX_RAIN_STDERR_BYTES + 256)
        self.assertIn("E" * 64, log)

    def test_oversized_cache_rejected_and_republished(self):
        if not ASSET.is_file():
            self.skipTest("light-rain.mp3 missing")
        # Pre-seed an oversized cache entry with a fresh mtime: it must be
        # rejected (bounded read) and replaced by a good decode.
        cache = Path(B.rain_cache_path(str(ASSET)))
        cache.parent.mkdir(parents=True, exist_ok=True)
        with open(cache, "wb") as fh:
            fh.truncate(B.MAX_RAIN_PCM_BYTES + 1)  # sparse, instant
        os.utime(cache, None)
        pcm = B.decode_rain_pcm(str(ASSET))
        self.assertEqual(len(pcm), EXPECTED_RAIN_PCM_BYTES)
        self.assertEqual(cache.stat().st_size, EXPECTED_RAIN_PCM_BYTES)


class TestBoundedCacheRead(unittest.TestCase):
    def test_limit_accepts_at_cap_and_rejects_over(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "f")
            with open(path, "wb") as fh:
                fh.write(b"x" * 100)
            # At the limit: fully read via the bounded (limit + 1) read.
            self.assertEqual(B._read_regular_nofollow(path, limit=100), b"x" * 100)
            # One byte over: rejected.
            with open(path, "wb") as fh:
                fh.write(b"x" * 101)
            self.assertEqual(B._read_regular_nofollow(path, limit=100), b"")
            # Without a limit: everything.
            self.assertEqual(len(B._read_regular_nofollow(path)), 101)

    def test_symlink_still_not_followed(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, "target")
            with open(target, "wb") as fh:
                fh.write(b"secret")
            link = os.path.join(td, "link")
            os.symlink(target, link)
            # The no-follow protection raises rather than reading through
            # the link; decode_rain_pcm catches the OSError and falls
            # through to decoding.
            with self.assertRaises(OSError):
                B._read_regular_nofollow(link, limit=100)
            self.assertEqual(Path(target).read_bytes(), b"secret")


class TestBoundedWrite(unittest.TestCase):
    """write_stdin_bounded against real pipes and a real wedged child."""

    def _wedged_child(self):
        """A real child process that never reads its stdin pipe."""
        proc = subprocess.Popen(
            ["sleep", "60"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self._force_reap, proc)
        return proc

    @staticmethod
    def _force_reap(proc):
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)

    def _fill_pipe(self, proc):
        """Shrink the pipe and fill it so further writes would block.

        The fd is left non-blocking, mirroring run_live's setup.
        """
        B.shrink_pipe(proc.stdin.fileno())
        fd = proc.stdin.fileno()
        os.set_blocking(fd, False)
        try:
            while True:
                os.write(fd, b"\0" * 65536)
        except BlockingIOError:
            pass  # full — exactly what the test wants

    def test_stall_deadline_returns_false_and_child_is_reapable(self):
        proc = self._wedged_child()
        self._fill_pipe(proc)
        fd = proc.stdin.fileno()
        t0 = time.monotonic()
        ok = B.write_stdin_bounded(
            fd, b"\0" * 16384,
            should_stop=lambda: False,
            player_gone=lambda: proc.poll() is not None,
            drain=lambda: None,
            stall_sec=0.3, poll_sec=0.02,
        )
        elapsed = time.monotonic() - t0
        self.assertFalse(ok)
        # Waited out the (patched) stall deadline, not the child's 60 s.
        self.assertGreater(elapsed, 0.1)
        self.assertLess(elapsed, 5.0)
        # The child is still alive; the caller can now clean it up and reap.
        self.assertIsNone(proc.poll())
        proc.kill()
        proc.wait(timeout=5)
        self.assertIsNotNone(proc.returncode)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        proc.stdin.close()

    def test_stop_applied_while_blocked_abandons_write_promptly(self):
        proc = self._wedged_child()
        self._fill_pipe(proc)
        fd = proc.stdin.fileno()
        state = {"drains": 0, "stop": False}

        def drain():
            # Simulates the stdin queue: a STOP command is applied while the
            # write is blocked, and must take effect immediately.
            state["drains"] += 1
            if state["drains"] >= 3:
                state["stop"] = True

        t0 = time.monotonic()
        ok = B.write_stdin_bounded(
            fd, b"\0" * 16384,
            should_stop=lambda: state["stop"],
            player_gone=lambda: proc.poll() is not None,
            drain=drain,
            stall_sec=5.0, poll_sec=0.02,
        )
        elapsed = time.monotonic() - t0
        self.assertFalse(ok)
        # Prompt: far below the 5 s stall deadline.
        self.assertLess(elapsed, 2.0)
        # Commands were drained (and applied) while the sink was blocked.
        self.assertGreaterEqual(state["drains"], 3)
        proc.kill()
        proc.wait(timeout=5)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        proc.stdin.close()

    def test_sigterm_while_blocked_abandons_write_promptly(self):
        proc = self._wedged_child()
        self._fill_pipe(proc)
        fd = proc.stdin.fileno()
        state = {"stop": False}

        def handler(_signum, _frame):
            state["stop"] = True

        old_handler = signal.signal(signal.SIGTERM, handler)
        try:
            sender = threading.Timer(0.15, lambda: os.kill(os.getpid(), signal.SIGTERM))
            sender.start()
            try:
                t0 = time.monotonic()
                ok = B.write_stdin_bounded(
                    fd, b"\0" * 16384,
                    should_stop=lambda: state["stop"],
                    player_gone=lambda: proc.poll() is not None,
                    drain=lambda: None,
                    stall_sec=5.0, poll_sec=0.02,
                )
                elapsed = time.monotonic() - t0
            finally:
                sender.cancel()
                sender.join(timeout=2)
        finally:
            signal.signal(signal.SIGTERM, old_handler)
        self.assertFalse(ok)
        self.assertLess(elapsed, 2.0)
        proc.kill()
        proc.wait(timeout=5)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        proc.stdin.close()

    def test_player_gone_returns_false_without_writing(self):
        proc = self._wedged_child()
        ok = B.write_stdin_bounded(
            proc.stdin.fileno(), b"\0" * 16,
            should_stop=lambda: False,
            player_gone=lambda: True,
            drain=lambda: None,
            stall_sec=0.3, poll_sec=0.02,
        )
        self.assertFalse(ok)

    def test_broken_pipe_returns_false(self):
        # Reader end closed: the write must fail cleanly, not raise or hang.
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            ok = B.write_stdin_bounded(
                write_fd, b"\0" * 16,
                should_stop=lambda: False,
                player_gone=lambda: False,
                drain=lambda: None,
                stall_sec=0.3, poll_sec=0.02,
            )
            self.assertFalse(ok)
        finally:
            os.close(write_fd)

    def test_partial_writes_complete_when_reader_drains(self):
        # A slow-but-alive reader: partial writes (EAGAIN) must resume and
        # the whole buffer must arrive. The payload is larger than the pipe
        # capacity and the fd is non-blocking, so EAGAIN is guaranteed.
        read_fd, write_fd = os.pipe()
        payload = b"R" * (128 * 1024)
        os.set_blocking(write_fd, False)
        received = bytearray()

        def reader():
            try:
                while len(received) < len(payload):
                    chunk = os.read(read_fd, 4096)
                    if not chunk:
                        break
                    received.extend(chunk)
                    time.sleep(0.001)
            finally:
                try:
                    os.close(read_fd)
                except OSError:
                    pass

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            ok = B.write_stdin_bounded(
                write_fd, payload,
                should_stop=lambda: False,
                player_gone=lambda: False,
                drain=lambda: None,
                stall_sec=2.0, poll_sec=0.01,
            )
            self.assertTrue(ok)
            thread.join(timeout=5)
            self.assertEqual(bytes(received), payload)
        finally:
            os.close(write_fd)


class TestLiveStalledSinkEndToEnd(unittest.TestCase):
    """run_live against a fake wedged pw-play: stall → exit 1 with the
    player terminated/reaped; STOP and SIGTERM abandon promptly with exit 0.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.pidfile = self.tmp / "player.pid"
        self.player = make_executable_script(
            str(self.tmp), "pw-play",
            f"import os, sys, time\n"
            f"with open({str(self.pidfile)!r}, 'w') as fh:\n"
            f"    fh.write(str(os.getpid()))\n"
            f"    fh.flush()\n"
            f"time.sleep(300)\n",
        )
        env = dict(os.environ)
        env["PATH"] = str(self.tmp) + os.pathsep + env.get("PATH", "")
        env["XDG_CACHE_HOME"] = str(self.tmp / "cache")
        self.env = env

    def _run_generator(self, *, feed_stop=None, send_sigterm=False):
        """Start the generator with a held-open stdin; return the Popen."""
        proc = subprocess.Popen(
            ["python3", str(BIN), "--carrier", "200", "--beat", "10",
             "--noise", "--duration", "0"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self.env,
        )
        try:
            # The fake player records its pid as it starts, so waiting for
            # it proves the wedged sink exists before STOP/SIGTERM is sent
            # (a blind sleep could fire before the player was up).
            self._player_pid()
            if feed_stop:
                # Then let the generator fill the shrunken pipe and block in
                # the bounded write, so the interrupt really has something
                # to interrupt.
                time.sleep(feed_stop)
                assert proc.stdin is not None
                proc.stdin.write(b"STOP\n")
                proc.stdin.flush()
            if send_sigterm:
                time.sleep(0.5)
                proc.send_signal(signal.SIGTERM)
            # Hold stdin open (no STOP) until the generator exits.
            try:
                return proc.wait(timeout=20)
            finally:
                if proc.stdin:
                    proc.stdin.close()
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            raise

    def _player_pid(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.pidfile.exists():
                try:
                    return int(self.pidfile.read_text().strip())
                except ValueError:
                    pass
            time.sleep(0.02)
        self.fail("fake player never started")

    def _assert_player_gone(self):
        pid = self._player_pid()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return  # gone and reaped by the generator
            time.sleep(0.02)
        self.fail(f"fake player pid {pid} was not cleaned up")

    def test_stalled_sink_exits_nonzero_and_cleans_up_player(self):
        code = self._run_generator()
        self.assertEqual(code, 1)  # wedged sink → nonzero so the shell retries
        self._assert_player_gone()

    def test_stop_command_abandons_blocked_write_promptly(self):
        t0 = time.monotonic()
        code = self._run_generator(feed_stop=0.5)
        elapsed = time.monotonic() - t0
        self.assertEqual(code, 0)
        # Prompt: the ~1 s cleanup wait in run_live's finally, not the
        # WRITE_STALL_SEC (4.0) stall deadline — a STOP that failed to
        # interrupt the blocked write would land past this bound.
        self.assertLess(elapsed, ABANDON_BUDGET_SEC)
        self.assertLess(ABANDON_BUDGET_SEC, B.WRITE_STALL_SEC)
        self._assert_player_gone()

    def test_sigterm_abandons_blocked_write_promptly(self):
        t0 = time.monotonic()
        code = self._run_generator(send_sigterm=True)
        elapsed = time.monotonic() - t0
        self.assertEqual(code, 0)
        # Same bound as the STOP case: SIGTERM must abandon the blocked
        # write inside the stall deadline, not be swallowed by it.
        self.assertLess(elapsed, ABANDON_BUDGET_SEC)
        self._assert_player_gone()


class TestTimerCap(unittest.TestCase):
    """M1: fade-out timers are capped at MAX_TIMER_MINUTES (24 h) in the
    engine; huge/inf/nan/negative input never crashes or half-mutates
    timer state, and cancellation still works."""

    def _engine(self):
        return B.Engine(200.0, 10.0, noise=False, seed=1)

    def _timer_state(self, eng):
        return (eng.timer_dur, eng.timer_dur_frames, eng.timer_start)

    def test_cap_constant_is_24_hours(self):
        self.assertEqual(B.MAX_TIMER_MINUTES, 1440)

    def test_huge_timer_clamped_to_cap(self):
        eng = self._engine()
        self.assertTrue(eng.set_timer(10 ** 6))
        self.assertAlmostEqual(eng.timer_dur, B.MAX_TIMER_MINUTES * 60.0)
        # The frame count stays finite and int()-safe at the cap.
        self.assertEqual(eng.timer_dur_frames,
                         int(B.MAX_TIMER_MINUTES * 60.0 * B.RATE))

    def test_boundary_values(self):
        eng = self._engine()
        eng.set_timer(1440)      # exactly at the cap: kept
        self.assertAlmostEqual(eng.timer_dur, 1440 * 60.0)
        eng.set_timer(1440.5)    # just over: clamped
        self.assertAlmostEqual(eng.timer_dur, 1440 * 60.0)
        eng.set_timer(1439.5)    # just under: kept
        self.assertAlmostEqual(eng.timer_dur, 1439.5 * 60.0)

    def test_fractional_positive_timers_preserved(self):
        eng = self._engine()
        self.assertTrue(eng.set_timer(0.5))
        self.assertAlmostEqual(eng.timer_dur, 30.0)
        self.assertTrue(eng.set_timer(0.01))
        self.assertAlmostEqual(eng.timer_dur, 0.6)

    def test_huge_integer_input_does_not_crash(self):
        eng = self._engine()
        eng.set_timer(30)
        before = self._timer_state(eng)
        # float(10 ** 400) raises OverflowError — must be ignored cleanly.
        self.assertFalse(eng.set_timer(10 ** 400))
        self.assertEqual(self._timer_state(eng), before)

    def test_nonfinite_and_negative_leave_timer_unchanged(self):
        eng = self._engine()
        eng.set_timer(30)
        before = self._timer_state(eng)
        for bad in (float("inf"), float("-inf"), float("nan"), -1.0, -0.5):
            self.assertFalse(eng.set_timer(bad))
            self.assertEqual(self._timer_state(eng), before)

    def test_cancellation_still_works(self):
        eng = self._engine()
        eng.set_timer(30)
        self.assertIsNotNone(eng.timer_dur)
        self.assertTrue(eng.set_timer(0.0))
        self.assertIsNone(eng.timer_dur)
        self.assertEqual(eng.timer_dur_frames, 0)

    def test_apply_command_timer_guards_and_cancellation(self):
        eng = self._engine()
        B.apply_command(eng, "TIMER 30")
        before = self._timer_state(eng)
        # Malformed / huge / non-finite commands: ignored, no crash, no
        # partial mutation of timer state.
        for line in ("TIMER bogus", "TIMER " + "9" * 400, "TIMER 1e400",
                     "TIMER inf", "TIMER nan", "TIMER -5"):
            B.apply_command(eng, line)
            self.assertEqual(self._timer_state(eng), before)
        # A huge-but-finite value clamps to the cap instead of arming an
        # unbounded timer.
        B.apply_command(eng, "TIMER 999999999")
        self.assertAlmostEqual(eng.timer_dur, B.MAX_TIMER_MINUTES * 60.0)
        # Cancellation spellings still clear the timer.
        for line in ("TIMER 0", "TIMER off", "TIMER none", "TIMER OFF",
                     "TIMER None"):
            eng.set_timer(30)
            B.apply_command(eng, line)
            self.assertIsNone(eng.timer_dur)


class TestDurationValidation(unittest.TestCase):
    """L4: --duration is validated in main() (and at the start of
    run_live()) before the player is spawned; invalid values exit 2 with
    a short stderr message and no traceback."""

    def _run_main(self, duration_arg):
        err = io.StringIO()
        with mock.patch.object(B.subprocess, "Popen") as popen, \
             mock.patch.object(B, "run_live", return_value=0) as run_live, \
             mock.patch.object(B, "run_raw", return_value=0) as run_raw:
            with redirect_stderr(err):
                # `--duration=` form so argparse also accepts values that
                # start with a dash (e.g. -inf) as option arguments.
                rc = B.main(["--carrier", "200", "--beat", "10",
                             "--duration=" + duration_arg])
        return rc, err.getvalue(), popen, run_live, run_raw

    def test_invalid_durations_rejected_before_spawning(self):
        for bad in ("inf", "-inf", "nan", "NaN", "-1", "-0.5",
                    "1e308", "1e400"):
            with self.subTest(duration=bad):
                rc, err, popen, run_live, run_raw = self._run_main(bad)
                self.assertEqual(rc, 2)
                popen.assert_not_called()
                run_live.assert_not_called()
                run_raw.assert_not_called()
                # Short message on stderr, no traceback.
                self.assertIn("--duration", err)
                self.assertNotIn("Traceback", err)
                self.assertLess(len(err), 200)

    def test_valid_durations_reach_the_runner(self):
        for good, expected in (("0", 0.0), ("0.5", 0.5), ("1", 1.0),
                               ("123.456", 123.456), ("3600", 3600.0),
                               ("1e300", 1e300)):
            with self.subTest(duration=good):
                rc, err, popen, run_live, run_raw = self._run_main(good)
                self.assertEqual(rc, 0)
                self.assertEqual(err, "")
                run_live.assert_called_once()
                self.assertEqual(run_live.call_args[0][1], expected)
                run_raw.assert_not_called()
                popen.assert_not_called()

    def test_run_live_rejects_invalid_duration_before_spawning(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        for bad in (float("inf"), float("nan"), -1.0, 1e308):
            with self.subTest(duration=bad):
                err = io.StringIO()
                with mock.patch.object(B.subprocess, "Popen") as popen:
                    with redirect_stderr(err):
                        rc = B.run_live(eng, bad)
                self.assertEqual(rc, 2)
                popen.assert_not_called()
                self.assertIn("--duration", err.getvalue())


if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()