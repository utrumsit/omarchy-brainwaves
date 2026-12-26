#!/usr/bin/env python3
"""Unit tests for the binaural generator (no PipeWire required)."""

from __future__ import annotations

import array
import importlib.util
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



if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
