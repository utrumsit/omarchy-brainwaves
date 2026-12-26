#!/usr/bin/env python3
"""Unit tests for the binaural generator (no PipeWire required)."""

from __future__ import annotations

import array
import importlib.util
import io
import math
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "binaural"


def load_binaural():
    from importlib.machinery import SourceFileLoader
    return SourceFileLoader("binaural_mod", str(BIN)).load_module()


B = load_binaural()


class TestNoiseAmp(unittest.TestCase):
    def test_noise_floor_is_four_db_down(self):
        # Matches current NOISE_AMP: original 0.24-ish bed, −4 dB, then ×(80/42).
        expected = 0.25 * (10 ** (-4.0 / 20.0)) * (80 / 42)
        self.assertAlmostEqual(B.NOISE_AMP, expected, places=10)


class TestRainCommands(unittest.TestCase):
    def test_rain_wanted_and_rain_on(self):
        eng = B.Engine(110.0, 10.0, noise=False, seed=1, tones=False, rain=False)
        self.assertEqual(eng.rain_wanted, 0.0)
        B.apply_command(eng, "RAIN on")
        self.assertEqual(eng.rain_wanted, 1.0)
        B.apply_command(eng, "RAIN off")
        self.assertEqual(eng.rain_wanted, 0.0)
        B.apply_command(eng, "RAINVOL 0.5")
        self.assertAlmostEqual(eng.rain_vol_wanted, 0.5, places=6)

    def test_rain_mixes_when_wanted(self):
        # Tiny synthetic PCM: alternating left/right peaks.
        frames = 8
        pcm = bytearray()
        for i in range(frames):
            l = 16000 if (i % 2 == 0) else 0
            r = 0 if (i % 2 == 0) else 16000
            pcm += struct.pack("<hh", l, r)
        eng = B.Engine(110.0, 10.0, noise=False, seed=1, tones=False, rain=True, rain_pcm=bytes(pcm))
        eng.rain_gain = 1.0
        eng.rain_vol_gain = 1.0
        out = eng.render(4)
        self.assertEqual(len(out), 4 * 4)
        # Not all zeros — rain contributed.
        samples = struct.unpack("<" + "h" * (len(out) // 2), out)
        self.assertTrue(any(abs(s) > 0 for s in samples))


class TestApplyCommand(unittest.TestCase):
    def test_noise_tones_stop(self):
        eng = B.Engine(110.0, 10.0, noise=True, seed=1, tones=True)
        B.apply_command(eng, "NOISE off")
        self.assertEqual(eng.noise_wanted, 0.0)
        B.apply_command(eng, "TONES off")
        self.assertEqual(eng.tones_wanted, 0.0)
        B.apply_command(eng, "STOP")
        self.assertTrue(eng.stopping)
        self.assertEqual(eng.rain_wanted, 0.0)


class TestRainDecode(unittest.TestCase):
    def test_decode_and_cache(self):
        src = ROOT / "assets" / "light-rain.mp3"
        if not src.is_file():
            self.skipTest("light-rain.mp3 missing")
        with tempfile.TemporaryDirectory() as td:
            os.environ["XDG_CACHE_HOME"] = td
            asset_dir = Path(td) / "assets"
            asset_dir.mkdir()
            link = asset_dir / "light-rain.mp3"
            link.write_bytes(src.read_bytes())
            pcm = B.decode_rain_pcm(str(link))
            self.assertGreater(len(pcm), B.RATE)  # >1s worth of bytes roughly
            cache = Path(B.rain_cache_path(str(link)))
            self.assertTrue(cache.is_file())
            # Cache lives under XDG, not beside the asset.
            self.assertTrue(str(cache).startswith(td))
            self.assertNotEqual(cache.parent, asset_dir)
            # Second call hits cache
            pcm2 = B.decode_rain_pcm(str(link))
            self.assertEqual(len(pcm), len(pcm2))

    def test_cache_not_beside_asset_and_ignores_asset_dir_symlink_trap(self):
        """Predictable asset-adjacent .tmp must not be used; private cache only."""
        src = ROOT / "assets" / "light-rain.mp3"
        if not src.is_file():
            self.skipTest("light-rain.mp3 missing")
        with tempfile.TemporaryDirectory() as td:
            os.environ["XDG_CACHE_HOME"] = str(Path(td) / "xdg")
            asset_dir = Path(td) / "assets"
            asset_dir.mkdir()
            victim = Path(td) / "victim"
            victim.write_bytes(b"do-not-clobber")
            # Old vulnerable scheme wrote <asset>.{rate}.s16le.tmp beside the mp3.
            trap = asset_dir / f"light-rain.{B.RATE}.s16le.tmp"
            trap.symlink_to(victim)
            link = asset_dir / "light-rain.mp3"
            link.write_bytes(src.read_bytes())
            pcm = B.decode_rain_pcm(str(link))
            self.assertGreater(len(pcm), 0)
            # Victim untouched; no write through the predictable tmp symlink.
            self.assertEqual(victim.read_bytes(), b"do-not-clobber")
            cache = Path(B.rain_cache_path(str(link)))
            self.assertTrue(cache.is_file())
            self.assertFalse(cache.is_symlink())

    def test_final_cache_symlink_not_followed_on_read(self):
        src = ROOT / "assets" / "light-rain.mp3"
        if not src.is_file():
            self.skipTest("light-rain.mp3 missing")
        with tempfile.TemporaryDirectory() as td:
            os.environ["XDG_CACHE_HOME"] = td
            link = Path(td) / "light-rain.mp3"
            link.write_bytes(src.read_bytes())
            # Prime a real cache entry.
            pcm = B.decode_rain_pcm(str(link))
            self.assertGreater(len(pcm), 0)
            cache = Path(B.rain_cache_path(str(link)))
            self.assertTrue(cache.is_file())
            # Replace cache with a symlink to a secret; read must not follow
            # (O_NOFOLLOW) — decode falls through to ffmpeg and republishes.
            secret = Path(td) / "secret.s16le"
            secret.write_bytes(b"S" * 64)
            cache.unlink()
            cache.symlink_to(secret)
            with self.assertRaises(OSError):
                # Direct nofollow open of a symlink final component fails.
                B._open_nofollow(str(cache), os.O_RDONLY)
            pcm2 = B.decode_rain_pcm(str(link))
            self.assertGreater(len(pcm2), 64)
            # Symlink gone / replaced by a regular cache file.
            self.assertTrue(cache.is_file())
            self.assertFalse(cache.is_symlink())
            self.assertEqual(secret.read_bytes(), b"S" * 64)


class TestIdleSilent(unittest.TestCase):
    def test_idle_after_all_off(self):
        eng = B.Engine(110.0, 10.0, noise=False, seed=1, tones=False, rain=False)
        self.assertTrue(eng.is_idle_silent())
        B.apply_command(eng, "RAIN on")
        self.assertFalse(eng.is_idle_silent())



class TestCarrier(unittest.TestCase):
    def test_carrier_command_updates_engine(self):
        eng = B.Engine(110.0, 10.0, noise=False, seed=1, tones=True)
        self.assertAlmostEqual(eng.carrier, 110.0, places=6)
        B.apply_command(eng, "CARRIER 150")
        self.assertAlmostEqual(eng.carrier, 150.0, places=6)
        # Beat offset unchanged; both ears move together.
        self.assertAlmostEqual(eng.beat, 10.0, places=6)

    def test_carrier_render_keeps_stereo_beat_offset(self):
        eng = B.Engine(110.0, 10.0, noise=False, seed=1, tones=True)
        eng.tone_gain = 1.0
        eng.volume_gain = 1.0
        B.apply_command(eng, "CARRIER 150")
        # Force increments from new carrier.
        left_hz = eng.carrier
        right_hz = eng.carrier + eng.beat
        self.assertAlmostEqual(left_hz, 150.0, places=6)
        self.assertAlmostEqual(right_hz, 160.0, places=6)
        out = eng.render(64)
        self.assertEqual(len(out), 64 * 4)
        # Not silent — tones rendered at new carrier.
        import struct
        samples = struct.unpack("<" + "h" * (len(out) // 2), out)
        self.assertTrue(any(abs(s) > 100 for s in samples))


class TestSteadyBed(unittest.TestCase):
    """Beds must stay steady: no amplitude modulation at the beat rate,
    with or without tones. Everything here is measured from rendered PCM.

    Raw max/min of 1200-sample windowed RMS cannot be used for the brown
    noise bed: brown noise is an AR(1) with a ~250-sample correlation
    time, so each 1200-sample window holds only ~5 effectively independent
    samples and its own windowed RMS swings by a factor of ~4 (measured)
    with or without any AM. Instead each test measures the relative
    amplitude of the beat-rate component of the windowed-RMS series
    (Goertzel at the beat frequency, 4 windows per beat cycle). The
    removed bed AM pulsed the isolated bed envelope by ~12-13% (measured);
    the steady bed's brown-noise floor measures <=1.4%, so 5% cleanly
    separates steady from pulsing.
    """

    WINDOW = 1200            # samples; 40 windows per second at 48 kHz
    WINDOWS_PER_SEC = 40
    BEAT_HZ = 10.0
    MAX_BEAT_COMPONENT = 0.05

    def _render_lr(self, eng, seconds):
        """Render to bytes, then to plain lists of left/right int16 samples."""
        data = eng.render(int(B.RATE * seconds))
        samples = array.array("h")
        samples.frombytes(data)
        if sys.byteorder == "big":
            samples.byteswap()
        return list(samples[0::2]), list(samples[1::2])

    def _rms_windows(self, samples):
        return [
            math.sqrt(sum(s * s for s in samples[i:i + self.WINDOW]) / self.WINDOW)
            for i in range(0, len(samples) - self.WINDOW + 1, self.WINDOW)
        ]

    def _beat_rate_component(self, series):
        """Beat-rate amplitude of an RMS series, as a fraction of its mean."""
        n = len(series)
        mean = sum(series) / n
        w = -2.0 * math.pi * self.BEAT_HZ / self.WINDOWS_PER_SEC
        re = im = 0.0
        for i, v in enumerate(series):
            re += (v - mean) * math.cos(w * i)
            im += (v - mean) * math.sin(w * i)
        return 2.0 * math.hypot(re, im) / (n * mean)

    def test_no_bed_am_constant(self):
        self.assertFalse(hasattr(B, "BED_BEAT_AM_DEPTH"))

    def test_noise_bed_flat_with_tones(self):
        eng = B.Engine(200.0, 10.0, noise=True, seed=1, tones=True)
        eng.set_volume(1.0)
        eng.render(int(B.RATE * 0.5))  # warm up every gain
        left, _ = self._render_lr(eng, 4.0)
        rms = self._rms_windows(left)
        self.assertEqual(len(rms), 160)  # 4 s of 1200-sample windows, none skipped
        self.assertLess(self._beat_rate_component(rms), self.MAX_BEAT_COMPONENT)

    def test_noise_bed_flat_with_tones_off_same_level(self):
        warm = int(B.RATE * 0.5)

        # Tones + noise, and a tones-only render from identical state (same
        # seed, same warm-up) so phases line up; subtracting sample-by-sample
        # isolates the noise bed.
        eng_mix = B.Engine(200.0, 10.0, noise=True, seed=1, tones=True)
        eng_mix.set_volume(1.0)
        eng_mix.render(warm)
        mix_left, _ = self._render_lr(eng_mix, 4.0)

        eng_tones = B.Engine(200.0, 10.0, noise=False, seed=1, tones=True)
        eng_tones.set_volume(1.0)
        eng_tones.render(warm)
        tones_left, _ = self._render_lr(eng_tones, 4.0)

        bed = [m - t for m, t in zip(mix_left, tones_left)]
        rms = self._rms_windows(bed)
        self.assertLess(self._beat_rate_component(rms), self.MAX_BEAT_COMPONENT)

        # Same level as a noise-only (tones off) render.
        eng_solo = B.Engine(200.0, 10.0, noise=True, seed=1, tones=False)
        eng_solo.render(warm)
        solo_left, _ = self._render_lr(eng_solo, 4.0)
        solo_rms = self._rms_windows(solo_left)
        mean_bed = sum(rms) / len(rms)
        mean_solo = sum(solo_rms) / len(solo_rms)
        self.assertLess(abs(mean_bed - mean_solo) / mean_solo, 0.05)

    def test_rain_bed_flat_with_tones(self):
        # Deterministic synthetic rain: 2 s of stereo s16, 300 Hz at amplitude 8000.
        frames = int(B.RATE * 2.0)
        pcm_samples = array.array("h")
        for i in range(frames):
            v = int(8000 * math.sin(2.0 * math.pi * 300.0 * i / B.RATE))
            pcm_samples.append(v)
            pcm_samples.append(v)
        if sys.byteorder == "big":
            pcm_samples.byteswap()
        rain_pcm = pcm_samples.tobytes()

        warm = int(B.RATE * 0.5)
        eng_mix = B.Engine(200.0, 10.0, noise=False, seed=1, tones=True,
                           rain=True, rain_pcm=rain_pcm)
        eng_mix.set_volume(1.0)
        eng_mix.render(warm)
        mix_left, _ = self._render_lr(eng_mix, 4.0)

        eng_tones = B.Engine(200.0, 10.0, noise=False, seed=1, tones=True)
        eng_tones.set_volume(1.0)
        eng_tones.render(warm)
        tones_left, _ = self._render_lr(eng_tones, 4.0)

        bed = [m - t for m, t in zip(mix_left, tones_left)]
        rms = self._rms_windows(bed)
        self.assertLess(max(rms) / min(rms), 1.08)
        self.assertLess(self._beat_rate_component(rms), self.MAX_BEAT_COMPONENT)

    def test_gray_bed_flat_with_tones(self):
        # Slice 3: a new color must keep the bed steady under tones too.
        eng = B.Engine(200.0, 10.0, noise=True, seed=1, tones=True)
        B.apply_command(eng, "NOISECOLOR gray")
        eng.set_volume(1.0)
        eng.render(int(B.RATE * 0.5))  # warm up every gain
        left, _ = self._render_lr(eng, 4.0)
        rms = self._rms_windows(left)
        self.assertEqual(len(rms), 160)
        self.assertLess(self._beat_rate_component(rms), self.MAX_BEAT_COMPONENT)



class TestCarrierDefault(unittest.TestCase):
    def test_default_carrier_200(self):
        self.assertEqual(B.DEFAULT_CARRIER, 200.0)


class TestModeVoiceCommands(unittest.TestCase):
    def test_mode_default_and_switch(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        self.assertEqual(eng.mode, "binaural")
        self.assertEqual(eng.voice, "tones")
        B.apply_command(eng, "MODE isochronic")
        self.assertEqual(eng.mode, "isochronic")
        # Case-insensitive.
        B.apply_command(eng, "MODE binaural")
        B.apply_command(eng, "MODE ISOCHRONIC")
        self.assertEqual(eng.mode, "isochronic")

    def test_mode_invalid_values_ignored(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        B.apply_command(eng, "MODE bogus")
        self.assertEqual(eng.mode, "binaural")
        B.apply_command(eng, "MODE")
        self.assertEqual(eng.mode, "binaural")

    def test_voice_commands(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1, tones=True)
        B.apply_command(eng, "VOICE focus")
        self.assertEqual(eng.voice, "focus")
        B.apply_command(eng, "PRESET breathe")
        self.assertEqual(eng.voice, "breathe")
        B.apply_command(eng, "VOICE bogus")
        self.assertEqual(eng.voice, "breathe")
        # A numeric preset keeps its meaning and resets the voice to tones.
        B.apply_command(eng, "PRESET 16")
        self.assertAlmostEqual(eng.beat, 16.0, places=6)
        self.assertEqual(eng.voice, "tones")

    def test_mode_switch_while_audible_dips_through_zero(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1, tones=True)
        eng.tone_gain = 1.0
        B.apply_command(eng, "MODE isochronic")
        # Audible tone: the switch is deferred until the dip completes,
        # so the mode never changes mid-waveform (no click).
        self.assertEqual(eng.mode, "binaural")
        self.assertIsNotNone(eng._pending_switch)
        eng.render(int(B.RATE * 0.1))  # 40 ms dip drains tone_gain to 0
        eng.render(1)                   # next chunk boundary applies it
        self.assertEqual(eng.mode, "isochronic")
        self.assertIsNone(eng._pending_switch)

    def test_preset_switch_while_audible_changes_without_click(self):
        # A numeric preset while audible must dip (the right-ear frequency
        # would otherwise tick), and a beat + voice change requested in the
        # same window must both survive the dip.
        eng = B.Engine(200.0, 10.0, noise=False, seed=1, tones=True)
        eng.tone_gain = 1.0
        B.apply_command(eng, "PRESET focus")
        B.apply_command(eng, "PRESET 20")
        self.assertEqual(eng.voice, "tones")   # deferred, not applied yet
        self.assertAlmostEqual(eng.beat, 10.0, places=6)
        self.assertIsNotNone(eng._pending_switch)
        eng.render(int(B.RATE * 0.1))
        eng.render(1)
        # Both chained changes applied at the silent boundary; the voice
        # reset to tones wins because it was requested last.
        self.assertEqual(eng.voice, "tones")
        self.assertAlmostEqual(eng.beat, 20.0, places=6)
        self.assertIsNone(eng._pending_switch)


class _RenderMixin:
    WINDOW = 240

    def _render_lr(self, eng, seconds):
        data = eng.render(int(B.RATE * seconds))
        samples = array.array("h")
        samples.frombytes(data)
        if sys.byteorder == "big":
            samples.byteswap()
        return list(samples[0::2]), list(samples[1::2])

    def _rms_windows(self, samples, window=None):
        w = window or self.WINDOW
        return [
            math.sqrt(sum(s * s for s in samples[i:i + w]) / w)
            for i in range(0, len(samples) - w + 1, w)
        ]

    def _component(self, series, hz, rate):
        """Amplitude of `hz` in a series sampled at `rate` Hz."""
        w = -2.0 * math.pi * hz / rate
        mean = sum(series) / len(series)
        re = im = 0.0
        for i, v in enumerate(series):
            re += (v - mean) * math.cos(w * i)
            im += (v - mean) * math.sin(w * i)
        return 2.0 * math.hypot(re, im) / len(series)


class TestIsochronic(_RenderMixin, unittest.TestCase):
    def test_channels_identical_and_pulsed(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=True)
        B.apply_command(eng, "MODE isochronic")
        eng.tone_gain = 1.0
        eng.volume_gain = 1.0
        left, right = self._render_lr(eng, 2.0)
        # Same carrier, same pulse envelope in both ears.
        self.assertEqual(left, right)
        rms = self._rms_windows(left)
        mx = max(rms)
        self.assertGreater(mx, 0)
        # Pulse gaps: some windows near silent, some near max.
        self.assertTrue(any(v < 0.05 * mx for v in rms))
        self.assertTrue(any(v > 0.9 * mx for v in rms))
        # ~20 envelope peaks (10 Hz beats over 2 s): contiguous runs of
        # windows above half maximum, separated by silent gaps.
        groups = 0
        above = False
        for v in rms:
            if v > 0.5 * mx:
                if not above:
                    groups += 1
                    above = True
            else:
                above = False
        self.assertTrue(18 <= groups <= 22, f"pulse groups: {groups}")

    def test_no_clicks_after_fade_in(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=True)
        B.apply_command(eng, "MODE isochronic")
        left, _ = self._render_lr(eng, 3.0)
        # Skip the 40 ms tone fade-in plus margin; the pulse envelope is 0
        # at each cycle boundary, so no sample-to-sample jump may exceed
        # what a 200 Hz sine already produces.
        seg = left[int(B.RATE * 0.1):]
        peak = max(abs(s) for s in seg)
        self.assertGreater(peak, 1000)
        max_jump = max(abs(b - a) for a, b in zip(seg, seg[1:]))
        self.assertLess(max_jump, 0.15 * peak)


class TestBinauralStereo(_RenderMixin, unittest.TestCase):
    def test_beat_10_still_has_lr_offset(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=True)
        eng.tone_gain = 1.0
        eng.volume_gain = 1.0
        left, right = self._render_lr(eng, 1.0)
        diff = sum(1 for a, b in zip(left, right) if a != b)
        self.assertGreater(diff, len(left) // 2)


class TestGamma(_RenderMixin, unittest.TestCase):
    WINDOW = 100  # 480 windows/s at 48 kHz

    def test_gamma_40_am_in_both_ears(self):
        eng = B.Engine(200.0, 40.0, noise=False, seed=7, tones=True)
        B.apply_command(eng, "PRESET 40")
        self.assertEqual(eng.mode, "binaural")
        self.assertAlmostEqual(eng.beat, 40.0, places=6)
        eng.tone_gain = 1.0
        eng.volume_gain = 1.0
        left, right = self._render_lr(eng, 4.0)
        # Binaural beats stop fusing above ~30 Hz: both ears get the same
        # carrier with full-depth sinusoidal AM at the beat rate.
        self.assertEqual(left, right)
        rms = self._rms_windows(left[int(B.RATE * 0.25):])
        rate = B.RATE / self.WINDOW
        g40 = self._component(rms, 40.0, rate)
        g10 = self._component(rms, 10.0, rate)
        mean = sum(rms) / len(rms)
        self.assertGreater(g40, 0.3 * mean)
        self.assertGreater(g40, 10.0 * max(g10, 1e-9))
        # Full-depth AM: the envelope dips near zero each cycle.
        self.assertLess(min(rms), 0.15 * max(rms))


class TestFocusVoice(_RenderMixin, unittest.TestCase):
    WINDOW = 100

    def test_focus_16hz_modulation(self):
        eng = B.Engine(200.0, 16.0, noise=False, seed=7, tones=True)
        B.apply_command(eng, "PRESET focus")
        self.assertEqual(eng.voice, "focus")
        eng.tone_gain = 1.0
        eng.volume_gain = 1.0
        left, right = self._render_lr(eng, 8.0)
        # The voice is the same signal in both ears.
        self.assertEqual(left, right)
        rms = self._rms_windows(left[int(B.RATE * 0.25):])
        rate = B.RATE / self.WINDOW
        g16 = self._component(rms, 16.0, rate)
        g8 = self._component(rms, 8.0, rate)
        g32 = self._component(rms, 32.0, rate)
        self.assertGreater(g16, 3.0 * g8)
        self.assertGreater(g16, 3.0 * g32)

    def test_focus_level_matches_brown_bed(self):
        # Within ~3 dB of the brown bed at the same volume setting.
        eng_f = B.Engine(200.0, 16.0, noise=False, seed=7, tones=True)
        B.apply_command(eng_f, "PRESET focus")
        eng_f.tone_gain = 1.0
        eng_f.volume_gain = 1.0
        left, _ = self._render_lr(eng_f, 10.0)
        rf = math.sqrt(sum(s * s for s in left) / len(left))
        eng_n = B.Engine(200.0, 10.0, noise=True, seed=7, tones=False)
        bed, _ = self._render_lr(eng_n, 10.0)
        rn = math.sqrt(sum(s * s for s in bed) / len(bed))
        ratio = rf / rn
        self.assertGreater(ratio, 1.0 / 1.41)
        self.assertLess(ratio, 1.41)

    def test_focus_does_not_modulate_rain(self):
        # Deterministic synthetic rain: rain never consumes the RNG, while
        # the focus voice does. Rendering (focus + rain) and (focus only)
        # from identical initial state and subtracting isolates the rain
        # bed — if the voice touched the bed, the residual would pulse.
        frames = int(B.RATE * 2.0)
        pcm = bytearray()
        for i in range(frames):
            v = int(8000 * math.sin(2.0 * math.pi * 300.0 * i / B.RATE))
            pcm += struct.pack("<hh", v, v)
        rain_pcm = bytes(pcm)
        warm = int(B.RATE * 0.5)

        eng_mix = B.Engine(200.0, 16.0, noise=False, seed=7, tones=True,
                           rain=True, rain_pcm=rain_pcm)
        B.apply_command(eng_mix, "PRESET focus")
        eng_mix.render(warm)
        mix, _ = self._render_lr(eng_mix, 4.0)

        eng_only = B.Engine(200.0, 16.0, noise=False, seed=7, tones=True)
        B.apply_command(eng_only, "PRESET focus")
        eng_only.render(warm)
        only, _ = self._render_lr(eng_only, 4.0)

        bed = [m - o for m, o in zip(mix, only)]
        w = int(B.RATE * 0.25)
        rms = self._rms_windows(bed, w)
        self.assertLess(max(rms) / min(rms), 1.10)
        mean = sum(rms) / len(rms)
        self.assertLess(self._component(rms, 16.0, B.RATE / w), 0.05 * mean)


class TestBreatheVoice(_RenderMixin, unittest.TestCase):
    WINDOW = B.RATE // 4  # 0.25 s windows

    def _smoothed(self, ser, half=2):
        return [
            sum(ser[max(0, i - half):i + half + 1]) / len(ser[max(0, i - half):i + half + 1])
            for i in range(len(ser))
        ]

    def test_breathe_envelope_period_shape_and_level(self):
        eng = B.Engine(200.0, 0.1, noise=False, seed=7, tones=True)
        B.apply_command(eng, "PRESET breathe")
        self.assertEqual(eng.voice, "breathe")
        eng.tone_gain = 1.0
        eng.volume_gain = 1.0
        left, _ = self._render_lr(eng, 20.0)
        ser = self._rms_windows(left)
        self.assertEqual(len(ser), 80)  # 20 s of 0.25 s windows

        # Period: autocorrelation peak near 10 s.
        n = len(ser)
        mean = sum(ser) / n
        x = [v - mean for v in ser]
        best_lag, best_val = None, -2.0
        for lag in range(24, 57):  # 6–14 s at 4 windows/s
            num = sum(x[i] * x[i + lag] for i in range(n - lag))
            den = math.sqrt(sum(v * v for v in x[:n - lag])
                            * sum(v * v for v in x[lag:])) or 1.0
            if num / den > best_val:
                best_val, best_lag = num / den, lag
        period = best_lag * 0.25
        self.assertGreater(best_val, 0.5)
        self.assertAlmostEqual(period, 10.0, delta=0.75)

        # Envelope peaks ~10 s apart (10 s cycle: peaks at 4 s and 14 s).
        sm = self._smoothed(ser)
        mx = max(sm)
        groups, cur = [], []
        for i, v in enumerate(sm):
            if v > 0.7 * mx:
                cur.append(i)
            elif cur:
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        self.assertGreaterEqual(len(groups), 2)
        centers = [sum(g) / len(g) for g in groups]
        for a, b in zip(centers, centers[1:]):
            self.assertAlmostEqual((b - a) * 0.25, 10.0, delta=0.75)

        # Rise: from the floor trough into the first peak (~4 s).
        c0 = centers[0]
        hi = int(c0 - 6)
        trough0 = min(range(0, hi), key=lambda k: sm[k])
        rise = (c0 - trough0) * 0.25
        self.assertAlmostEqual(rise, 4.0, delta=0.75)

        # Fall: from each peak to the next trough (~6 s).
        for c in centers:
            lo = int(c + 8)
            hi = min(len(sm) - 1, int(c + 30))
            if hi <= lo:
                continue
            trough = lo + min(range(hi - lo + 1), key=lambda k: sm[lo + k])
            fall = (trough - c) * 0.25
            self.assertAlmostEqual(fall, 6.0, delta=0.75)

        # Level within ~3 dB of the brown bed at the same volume setting.
        eng_b = B.Engine(200.0, 0.1, noise=False, seed=7, tones=True)
        B.apply_command(eng_b, "PRESET breathe")
        eng_b.tone_gain = 1.0
        eng_b.volume_gain = 1.0
        lb, _ = self._render_lr(eng_b, 10.0)
        rb = math.sqrt(sum(s * s for s in lb) / len(lb))
        eng_n = B.Engine(200.0, 10.0, noise=True, seed=7, tones=False)
        bed, _ = self._render_lr(eng_n, 10.0)
        rn = math.sqrt(sum(s * s for s in bed) / len(bed))
        ratio = rb / rn
        self.assertGreater(ratio, 1.0 / 1.41)
        self.assertLess(ratio, 1.41)


# --- Slice 3: noise colors, mask/notch, fade-out timer -------------------

_OCT_CENTERS = [125, 250, 500, 1000, 2000, 4000, 8000]
_BAND_CACHE: dict = {}
_SPECTRAL_CACHE: dict = {}


def _bed_left(eng, color, seconds=4.0, warm=0.3):
    """Render the noise bed (tones off) and return the left channel."""
    B.apply_command(eng, "NOISE on")
    if color:
        B.apply_command(eng, "NOISECOLOR " + color)
    if warm > 0:
        eng.render(int(B.RATE * warm))
    data = eng.render(int(B.RATE * seconds))
    s = array.array("h")
    s.frombytes(data)
    return list(s[0::2])


def _band_power_db(x, hz, rate, win=4096):
    """Hann-windowed power at `hz`, averaged over non-overlapping windows.

    Cosine/sine tables are cached per (hz, rate, win) so the octave-band
    sweep stays quick enough for unittest runs.
    """
    key = (hz, rate, win)
    if key not in _SPECTRAL_CACHE:
        c = []
        s = []
        sw = 0.0
        for i in range(win):
            w = 0.5 - 0.5 * math.cos(2.0 * math.pi * i / (win - 1))
            c.append(math.cos(2.0 * math.pi * hz * i / rate) * w)
            s.append(math.sin(2.0 * math.pi * hz * i / rate) * w)
            sw += w * w
        _SPECTRAL_CACHE[key] = (c, s, sw)
    c, s, sw = _SPECTRAL_CACHE[key]
    n = len(x) // win
    total = 0.0
    for s0 in range(0, n * win, win):
        re = 0.0
        im = 0.0
        for i in range(win):
            v = x[s0 + i]
            re += v * c[i]
            im -= v * s[i]
        total += (re * re + im * im) / sw
    return 10.0 * math.log10(total / n + 1e-30)


def _bed_bands(color, hzs, seconds=4.0, mask_freq=None):
    """Cached octave-band power table for one noise color."""
    key = (color, tuple(hzs), seconds, mask_freq)
    if key in _BAND_CACHE:
        return _BAND_CACHE[key]
    eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=False)
    if mask_freq is not None:
        B.apply_command(eng, f"MASKFREQ {mask_freq}")
    left = _bed_left(eng, color, seconds=seconds)
    pw = {f: _band_power_db(left, f, B.RATE) for f in hzs}
    _BAND_CACHE[key] = pw
    return pw


def _slope_db_per_oct(pw, centers):
    xs = [math.log2(f) for f in centers]
    mx = sum(xs) / len(xs)
    my = sum(pw) / len(pw)
    num = sum((a - mx) * (b - my) for a, b in zip(xs, pw))
    den = sum((a - mx) ** 2 for a in xs)
    return num / den


class TestNoiseColors(unittest.TestCase):
    def test_engine_defaults(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        self.assertEqual(eng.noise_color, "brown")
        self.assertAlmostEqual(eng.mask_freq, 6000.0, places=6)

    def test_loudness_match_within_1db(self):
        # Beds only, tones off: every color's RMS must land within ~1 dB
        # of the brown bed so switching colors never jumps in volume.
        base = None
        for color in B.NOISE_COLORS:
            eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=False)
            left = _bed_left(eng, color, seconds=4.0)
            rms = math.sqrt(sum(v * v for v in left) / len(left))
            if base is None:
                base = rms
            db = 20.0 * math.log10(rms / base)
            self.assertLess(abs(db), 1.0, f"{color} is {db:+.2f} dB vs brown")

    def test_noise_color_command_parsing(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        for color in B.NOISE_COLORS:
            B.apply_command(eng, "NOISECOLOR " + color)
            self.assertEqual(eng.noise_color, color)
        # Case-insensitive.
        B.apply_command(eng, "NOISECOLOR PINK")
        self.assertEqual(eng.noise_color, "pink")
        # Unknown / malformed values are ignored.
        B.apply_command(eng, "NOISECOLOR bogus")
        self.assertEqual(eng.noise_color, "pink")
        B.apply_command(eng, "NOISECOLOR")
        self.assertEqual(eng.noise_color, "pink")

    def test_mask_freq_clamp_and_parse(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        self.assertAlmostEqual(eng.mask_freq, 6000.0, places=6)
        B.apply_command(eng, "MASKFREQ 3000")
        self.assertAlmostEqual(eng.mask_freq, 3000.0, places=6)
        B.apply_command(eng, "MASKFREQ 500")
        self.assertAlmostEqual(eng.mask_freq, 2000.0, places=6)
        B.apply_command(eng, "MASKFREQ 99999")
        self.assertAlmostEqual(eng.mask_freq, 12000.0, places=6)
        # Non-numeric / missing are ignored.
        B.apply_command(eng, "MASKFREQ abc")
        self.assertAlmostEqual(eng.mask_freq, 12000.0, places=6)
        B.apply_command(eng, "MASKFREQ")
        self.assertAlmostEqual(eng.mask_freq, 12000.0, places=6)

    def test_color_switch_does_not_click(self):
        # The max sample jump around a switch must not be much larger than
        # the destination color's own normal jump — the ~50 ms crossfade
        # between loudness-matched beds adds no click.
        for target in ("pink", "white", "gray", "mask", "notch"):
            solo_eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=False)
            solo = _bed_left(solo_eng, target, seconds=1.5)
            solo_jump = max(abs(b - a) for a, b in zip(solo, solo[1:]))

            sw_eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=False)
            B.apply_command(sw_eng, "NOISE on")
            sw_eng.render(int(B.RATE * 0.3))
            B.apply_command(sw_eng, "NOISECOLOR " + target)
            seg = _bed_left(sw_eng, None, seconds=1.5, warm=0.0)
            sw_jump = max(abs(b - a) for a, b in zip(seg, seg[1:]))
            self.assertLessEqual(
                sw_jump, solo_jump * 1.5 + 64,
                f"brown->{target}: jump {sw_jump} vs solo {solo_jump}")

    def test_color_switch_crossfades_then_releases_old_bed(self):
        # Regression: the crossfade counter must start at the full ramp
        # length, otherwise the switch is instant and the outgoing bed is
        # never released.
        eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=False)
        B.apply_command(eng, "NOISE on")
        eng.render(int(B.RATE * 0.3))
        B.apply_command(eng, "NOISECOLOR pink")
        self.assertIsNotNone(eng.noise_old_l)
        self.assertEqual(eng.xfade_left, eng.xfade_frames)
        self.assertGreater(eng.xfade_frames, int(B.RATE * 0.03))
        eng.render(int(B.RATE * 0.02))  # ~20 ms in: still crossfading
        self.assertIsNotNone(eng.noise_old_l)
        self.assertGreater(eng.xfade_left, 0)
        eng.render(int(B.RATE * 0.1))  # past ~50 ms: outgoing bed dropped
        self.assertIsNone(eng.noise_old_l)
        self.assertEqual(eng.xfade_left, 0)

    def test_bed_channels_decorrelated(self):
        # Each ear runs its own generator instance, like the brown bed.
        for color in ("brown", "pink", "white", "gray"):
            eng = B.Engine(200.0, 10.0, noise=False, seed=7, tones=False)
            B.apply_command(eng, "NOISE on")
            B.apply_command(eng, "NOISECOLOR " + color)
            eng.render(int(B.RATE * 0.3))
            data = eng.render(int(B.RATE * 6.0))
            s = array.array("h")
            s.frombytes(data)
            left = list(s[0::2])
            right = list(s[1::2])
            n = len(left)
            ml = sum(left) / n
            mr = sum(right) / n
            cov = sum((a - ml) * (b - mr) for a, b in zip(left, right))
            vl = math.sqrt(sum((a - ml) ** 2 for a in left))
            vr = math.sqrt(sum((b - mr) ** 2 for b in right))
            corr = cov / (vl * vr)
            # Brown's long correlation time leaves ~±0.04 of chance slack
            # even over 6 s; 0.1 still separates decorrelated ears from a
            # shared generator (which would correlate at ~1.0).
            self.assertLess(abs(corr), 0.1, f"{color} ears correlated: {corr:.3f}")


class TestSpectralSlope(unittest.TestCase):
    def test_white_roughly_flat(self):
        pw = _bed_bands("white", _OCT_CENTERS)
        slope = _slope_db_per_oct([pw[f] for f in _OCT_CENTERS], _OCT_CENTERS)
        self.assertLess(abs(slope), 1.5)

    def test_pink_minus_3db_per_oct(self):
        pw = _bed_bands("pink", _OCT_CENTERS)
        slope = _slope_db_per_oct([pw[f] for f in _OCT_CENTERS], _OCT_CENTERS)
        self.assertLess(abs(slope + 3.0), 1.5)

    def test_brown_minus_6db_per_oct(self):
        pw = _bed_bands("brown", _OCT_CENTERS)
        slope = _slope_db_per_oct([pw[f] for f in _OCT_CENTERS], _OCT_CENTERS)
        self.assertLess(abs(slope + 6.0), 2.0)

    def test_gray_dips_where_the_ear_is_sensitive(self):
        # Gray shapes white toward the inverse ISO-226 contour: relatively
        # less energy around 2–5 kHz (normalized at low frequency), and
        # relatively more up high (the 8–12 kHz lift).
        gray = _bed_bands("gray", [250, 3000, 8000])
        white = _bed_bands("white", [250, 3000, 8000])
        r250 = gray[250] - white[250]
        r3k = gray[3000] - white[3000]
        r8k = gray[8000] - white[8000]
        self.assertLess(r3k, r250 - 1.0)
        self.assertGreater(r8k, r250)


class TestMaskNotch(unittest.TestCase):
    def test_mask_peaks_near_center(self):
        pw = _bed_bands("mask", [1000, 6000, 12000])
        self.assertGreater(pw[6000] - pw[1000], 15.0)
        self.assertGreater(pw[6000] - pw[12000], 15.0)

    def test_maskfreq_moves_the_peak(self):
        pw = _bed_bands("mask", [1000, 3000, 6000, 12000], mask_freq=3000)
        self.assertGreater(pw[3000] - pw[6000], 15.0)
        self.assertGreater(pw[3000] - pw[12000], 15.0)
        self.assertGreater(pw[3000] - pw[1000], 15.0)

    def test_notch_attenuates_at_mask_freq(self):
        pink = _bed_bands("pink", [1000, 6000])
        notch = _bed_bands("notch", [1000, 6000])
        # Relative to the 1 kHz reference, the notch's 6 kHz sits at least
        # ~10 dB deeper than pink's.
        depth = (pink[6000] - pink[1000]) - (notch[6000] - notch[1000])
        self.assertGreater(depth, 10.0)


class TestFadeTimer(unittest.TestCase):
    def test_timer_fades_out_and_finishes(self):
        # TIMER 0.01 = 0.6 s; shorter than 30 s, so the fade covers the
        # whole duration. The level declines to ~0 and the engine finishes
        # at about 0.6 s (+ the 40 ms stop fade).
        eng = B.Engine(200.0, 10.0, noise=True, seed=7, tones=True)
        B.apply_command(eng, "TIMER 0.01")
        frames = 0

        def render(n):
            nonlocal frames
            data = eng.render(n)
            frames += n
            return data

        def rms_of(data):
            s = array.array("h")
            s.frombytes(data)
            return math.sqrt(sum(v * v for v in s) / len(s))

        mid = rms_of(render(int(B.RATE * 0.55)))
        tail = rms_of(render(int(B.RATE * 0.05)))
        self.assertGreater(mid, 100)
        self.assertLess(tail, 0.05 * mid)
        while not eng.finished() and frames < int(B.RATE * 2.0):
            render(256)
        self.assertTrue(eng.finished())
        self.assertTrue(eng.timer_done)
        self.assertGreaterEqual(frames / B.RATE, 0.55)
        self.assertLessEqual(frames / B.RATE, 0.75)

    def test_timer_off_cancels_mid_fade(self):
        eng = B.Engine(200.0, 10.0, noise=True, seed=7, tones=True)
        B.apply_command(eng, "NOISE on")
        B.apply_command(eng, "TIMER 0.01")
        eng.render(int(B.RATE * 0.55))
        self.assertLess(eng.master_env, 0.5)  # mid-fade
        B.apply_command(eng, "TIMER off")
        self.assertIsNone(eng.timer_dur)
        eng.render(int(B.RATE * 0.5))
        # The fade is restored smoothly to full level.
        self.assertAlmostEqual(eng.master_env, 1.0, places=3)
        self.assertFalse(eng.timer_done)
        self.assertFalse(eng.finished())

    def test_timer_invalid_values_ignored(self):
        eng = B.Engine(200.0, 10.0, noise=False, seed=1)
        B.apply_command(eng, "TIMER bogus")
        self.assertIsNone(eng.timer_dur)
        B.apply_command(eng, "TIMER -5")
        self.assertIsNone(eng.timer_dur)
        B.apply_command(eng, "TIMER")
        self.assertIsNone(eng.timer_dur)
        B.apply_command(eng, "TIMER 0.01")
        self.assertIsNotNone(eng.timer_dur)
        B.apply_command(eng, "TIMER 0")
        self.assertIsNone(eng.timer_dur)

    def test_timer_replaces_previous(self):
        eng = B.Engine(200.0, 10.0, noise=True, seed=7, tones=True)
        B.apply_command(eng, "TIMER 30")
        first = eng.timer_dur_frames
        B.apply_command(eng, "TIMER 1")
        self.assertAlmostEqual(eng.timer_dur, 60.0, places=3)
        self.assertNotEqual(eng.timer_dur_frames, first)

    def test_raw_run_exits_with_timer_code(self):
        eng = B.Engine(200.0, 10.0, noise=True, seed=7, tones=False)
        B.apply_command(eng, "TIMER 0.01")
        code = B.run_raw(eng, 0.0, io.BytesIO())
        self.assertEqual(B.EXIT_TIMER, 3)
        self.assertEqual(code, B.EXIT_TIMER)


if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
