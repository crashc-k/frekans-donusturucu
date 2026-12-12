"""Yeni özelliklerin testleri: python -B test_ozellikler.py

Gerçek ffmpeg ile çalışır; ses ÇALMAZ, geçici klasör dışına dosya yazmaz.
"""

import array
import math
import os
import random
import tempfile
import threading
import time
import tkinter
import unittest
import wave
from unittest import mock

import algila
import arayuz
import cekirdek as core
import kanit
import onizleme
import uretici
from test_donusturucu import SR, dominant, ffmpeg, power


def samples(tools, path, channels=1):
    data = array.array("d")
    data.frombytes(ffmpeg(tools, "-i", path, "-f", "f64le", "-ac",
                          str(channels), "-"))
    return data


def rms_db(x):
    return 10 * math.log10(sum(v * v for v in x) / len(x) + 1e-30)


def music(path, a4, seconds=24, rate=22050, seed=3):
    """Gerçeğe yakın çok notalı sinyal: akorlar + bas + melodi, üst tonlar,
    vibrato, birkaç sentlik çalım hatası ve vurmalı gürültü."""
    rng = random.Random(seed)
    chords = ((-9, -5, -2), (-4, 0, 3), (-2, 2, 5), (-12, -9, -5),
              (-7, -4, 0), (-2, 1, 5))          # A4'e göre yarım sesler
    total = [0.0] * (seconds * rate)
    beat = rate // 2
    for start in range(0, len(total), beat):
        chord = chords[(start // (beat * 4)) % len(chords)]
        notes = [(n, 0.12) for n in chord]
        notes.append((chord[0] - 12, 0.18))
        notes.append((rng.choice(chord) + 12, 0.10))
        for semis, level in notes:
            f0 = a4 * 2 ** ((semis + rng.uniform(-0.04, 0.04)) / 12)
            vibrato = rng.uniform(0.002, 0.006)
            partials = [(k, level / k ** 1.3, rng.random() * 6.3)
                        for k in range(1, 7) if k * f0 < rate / 2]
            phase = 0.0
            for i in range(min(beat, len(total) - start)):
                t = i / rate
                phase += 2 * math.pi * f0 / rate * (
                    1 + vibrato * math.sin(2 * math.pi * 5.5 * t))
                envelope = min(1.0, i / 300) * math.exp(-1.5 * t)
                total[start + i] += envelope * sum(
                    a * math.sin(k * phase + p) for k, a, p in partials)
        for i in range(600):                     # vurmalı
            if start + i < len(total):
                total[start + i] += rng.uniform(-.3, .3) * math.exp(-i / 120)
    write_wav(path, total, rate)


def write_wav(path, values, rate):
    peak = max(1e-9, max(abs(v) for v in values))
    scale = 0.7 * 32767 / peak
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(array.array(
            "h", (int(v * scale) for v in values)).tobytes())


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = core.Tools()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = os.path.join(cls.tmp.name, "Deneme klasörü'm ığ")
        os.mkdir(cls.dir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make(self, name, lavfi, *extra):
        path = os.path.join(self.dir, name)
        ffmpeg(self.tools, "-f", "lavfi", "-i", lavfi, *extra, path)
        return path


class DetectTest(Base):
    def test_known_sines(self):
        for a4 in (440, 432, 444):
            path = self.make("sinus%d.wav" % a4,
                             "sine=f=%d:r=44100:d=8" % a4)
            result = algila.estimate_file(self.tools, path)
            self.assertAlmostEqual(result.a4, a4, delta=0.5, msg=result)
            self.assertEqual(result.level, algila.HIGH, result)

    def test_multi_note_music(self):
        for a4 in (440, 432, 444):
            path = os.path.join(self.dir, "muzik%d.wav" % a4)
            music(path, a4)
            result = algila.estimate_file(self.tools, path)
            print("müzik %d -> %.2f Hz, uyum %.2f, %s"
                  % (a4, result.a4, result.agreement, result.level))
            self.assertAlmostEqual(result.a4, a4, delta=1.0, msg=result)
            self.assertNotEqual(result.level, algila.LOW, result)

    def test_noise_and_silence_are_not_trusted(self):
        for name, lavfi in (("gurultu.wav", "anoisesrc=r=44100:d=12:s=5"),
                            ("sessiz.wav", "anullsrc=r=44100:d=5")):
            result = algila.estimate_file(self.tools, self.make(name, lavfi))
            self.assertTrue(result is None or result.level == algila.LOW,
                            result)
            text = algila.describe(result)
            self.assertTrue("tahmin edilemedi" in text
                            or "GÜVEN DÜŞÜK" in text, text)

    def test_cancel(self):
        path = self.make("iptal.wav", "sine=d=5")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(core.Cancelled):
            algila.estimate_file(self.tools, path, cancel)


class GeneratorTest(Base):
    def test_binaural_channel_difference(self):
        session = uretici.Session(carrier=200, beat=10, minutes=0.1,
                                  level_db=-20)
        path, seconds, notes = uretici.generate(self.tools, session, self.dir)
        info = core.probe(self.tools, path)
        self.assertEqual((info.sample_rate, info.channels), (48000, 2))
        self.assertAlmostEqual(seconds, 6.0, places=3)
        x = samples(self.tools, path, 2)
        left, right = (x[c::2][48000:5 * 48000] for c in (0, 1))
        fl = dominant(left, 48000, 195, 2)
        fr = dominant(right, 48000, 205, 2)
        print("binaural: sol %.3f sağ %.3f fark %.3f Hz" % (fl, fr, fr - fl))
        self.assertAlmostEqual(fr - fl, 10, delta=0.05)
        self.assertAlmostEqual(max(map(abs, x)), 10 ** (-20 / 20), delta=0.002)
        self.assertLess(abs(x[0]) + abs(x[-1]), 0.01)  # tıklama yok
        self.assertEqual(notes, [])

    def test_isochronic_pulses(self):
        session = uretici.Session(kind=uretici.ISOCHRONIC, carrier=250,
                                  beat=5, minutes=0.1, level_db=-20)
        path, _seconds, _notes = uretici.generate(self.tools, session,
                                                  self.dir)
        x = samples(self.tools, path, 2)
        left = x[0::2]
        self.assertEqual(left, x[1::2])
        period = 48000 // 5
        on, off = (left[period * 5 + int(period * a):
                        period * 5 + int(period * b)]
                   for a, b in ((0.1, 0.4), (0.6, 0.9)))
        self.assertAlmostEqual(rms_db(on), -23, delta=0.3)
        self.assertLess(rms_db(off), -90)

    def test_noise_fade_clipping_and_limits(self):
        session = uretici.Session(minutes=0.1, level_db=-6, noise="beyaz",
                                  noise_db=-12, fade=2, fmt="mp3")
        path, _seconds, notes = uretici.generate(self.tools, session,
                                                 self.dir)
        peak, _count, errors = core.measure(self.tools, path,
                                            threading.Event())
        self.assertLessEqual(peak, 0.0)
        self.assertFalse(errors)
        self.assertEqual(uretici.Session().level_db, -30)
        for bad in (uretici.Session(level_db=0), uretici.Session(beat=0),
                    uretici.Session(minutes=1000),
                    uretici.Session(carrier=5000)):
            with self.assertRaises(core.ConvertError):
                uretici.check(bad)

    def test_cancel_leaves_no_file(self):
        before = set(os.listdir(self.dir))
        cancel = threading.Event()
        with self.assertRaises(core.Cancelled):
            uretici.generate(self.tools, uretici.Session(minutes=1), self.dir,
                             cancel, lambda f: f > 0.4 and cancel.set())
        self.assertEqual(before, set(os.listdir(self.dir)))


class EffectTest(Base):
    def setUp(self):
        self.sine = os.path.join(self.dir, "sin.wav")
        if not os.path.isfile(self.sine):
            self.make("sin.wav", "aevalsrc=0.25*sin(2*PI*440*t):s=44100:d=8",
                      "-c:a", "pcm_s24le")

    def test_fade(self):
        result = core.convert(self.tools, self.sine, core.Settings(
            mode=core.MODE_KEEP, fade=2))
        x = samples(self.tools, result.path)
        step = SR // 10

        def level(second):
            start = int(second * SR)
            return rms_db(x[start:start + step])
        middle = level(4)
        self.assertLess(level(0), middle - 20)
        self.assertLess(level(len(x) / SR - 0.1), middle - 20)
        self.assertAlmostEqual(level(0.95), middle - 6, delta=1.0)
        self.assertAlmostEqual(level(2.5), middle, delta=0.3)
        self.assertEqual(len(x), 8 * SR)

    def test_loudness_target_and_rate(self):
        source = self.make("kisik.wav", "aevalsrc=0.03*sin(2*PI*440*t)|"
                           "0.03*sin(2*PI*660*t):s=96000:d=6",
                           "-c:a", "pcm_s24le")
        for fmt in ("flac", "mp3"):
            result = core.convert(self.tools, source, core.Settings(
                fmt=fmt, loudness=-16))
            got = core.loudness(self.tools, result.path, threading.Event())
            print("loudness %s: hedef -16 ölçülen %.1f LUFS" % (fmt, got))
            self.assertAlmostEqual(got, -16, delta=0.5)
            info = core.probe(self.tools, result.path)
            self.assertEqual(info.sample_rate, 96000 if fmt == "flac"
                             else 48000)
            self.assertTrue(any("eşitlendi" in n for n in result.notes))

    def test_loudness_never_clips(self):
        source = self.make(  # kısık zemin + seyrek yüksek tıklar
            "tepeli.wav", "aevalsrc=0.02*sin(2*PI*440*t)+"
            "0.9*lt(mod(t\\,1)\\,0.0005):s=44100:d=5", "-c:a", "pcm_s24le")
        result = core.convert(self.tools, source,
                              core.Settings(loudness=-12))
        peak, _count, _errors = core.measure(self.tools, result.path,
                                             threading.Event())
        self.assertLessEqual(peak, 0.0)
        self.assertLess(result.gain_db, 0)
        self.assertTrue(any("ulaşılamadı" in n for n in result.notes),
                        result.notes)

    def test_background_noise(self):
        stereo = self.make("st.wav", "aevalsrc=0.25*sin(2*PI*440*t)|"
                           "0.25*sin(2*PI*440*t):s=44100:d=6",
                           "-c:a", "pcm_s24le")
        plain = samples(self.tools, core.convert(
            self.tools, stereo, core.Settings(mode=core.MODE_KEEP)).path, 2)
        for kind in core.NOISES:
            result = core.convert(self.tools, stereo, core.Settings(
                mode=core.MODE_KEEP, noise=kind, noise_db=-30))
            mixed = samples(self.tools, result.path, 2)
            self.assertEqual(len(mixed), len(plain), kind)
            added = [a - b for a, b in zip(mixed, plain)]
            for channel in (0, 1):
                self.assertAlmostEqual(rms_db(added[channel::2]), -30,
                                       delta=1.5, msg=kind)

    def test_all_effects_together_on_mono(self):
        result = core.convert(self.tools, self.sine, core.Settings(
            fmt="mp3", noise="yagmur", noise_db=-30, fade=1, loudness=-18,
            tone=True))
        info = core.probe(self.tools, result.path)
        self.assertEqual((info.sample_rate, info.channels), (SR, 1))
        x = samples(self.tools, result.path)
        self.assertLess(rms_db(x[:SR // 20]), rms_db(x[3 * SR:5 * SR]) - 15)
        self.assertAlmostEqual(core.loudness(
            self.tools, result.path, threading.Event()), -18, delta=1.0)

    def test_defaults_are_off_and_bad_values_rejected(self):
        settings = core.Settings()
        self.assertEqual((settings.fade, settings.noise, settings.loudness),
                         (0.0, "", None))
        for bad in (dict(fade=-1), dict(noise="yagmur", noise_db=0),
                    dict(loudness=0)):
            with self.assertRaises(core.ConvertError):
                core.convert(self.tools, self.sine, core.Settings(**bad))

    def test_preview_clips(self):
        source = self.make("uzun.wav",
                           "aevalsrc=0.5*sin(2*PI*440*t):s=96000:d=45")
        before = set(os.listdir(self.dir))
        with tempfile.TemporaryDirectory() as folder:
            clips = onizleme.make(
                self.tools, source, core.Settings(noise="pembe", fade=1),
                10, folder, blind=True)
            self.assertEqual(sorted(os.listdir(folder)), ["a.wav", "b.wav"])
            levels = []
            for path, freq in ((clips.original, 440), (clips.converted, 432)):
                with wave.open(path) as handle:  # winsound: 16 bit PCM
                    self.assertEqual(handle.getsampwidth(), 2)
                    self.assertEqual(handle.getframerate(), 48000)
                x = samples(self.tools, path)[48000:3 * 48000]
                self.assertAlmostEqual(dominant(x, 48000, freq, 3), freq,
                                       delta=0.1)
                self.assertGreater(power(x, freq, 48000),
                                   power(x, freq + 100, 48000) * 1e6)
                levels.append(core.loudness(self.tools, path,
                                            threading.Event()))
            self.assertAlmostEqual(levels[0], levels[1], delta=0.2)
            with self.assertRaises(core.ConvertError):
                onizleme.make(self.tools, source, core.Settings(), 100, folder)
        self.assertEqual(before, set(os.listdir(self.dir)))


class EvidenceTest(unittest.TestCase):
    def test_no_health_claims(self):
        texts = [kanit.target_text(hz) for hz in (*core.PRESETS, 500)]
        texts += [kanit.beat_text(hz, iso)
                  for _n, hz in uretici.BEATS for iso in (False, True)]
        for text in texts:
            self.assertNotRegex(text.lower(), "iyileştir|tedavi")
            self.assertIn("Kanıt", text)
        self.assertIn("zayıf", kanit.target_text(432))
        self.assertIn("yok", kanit.target_text(963))


class InterfaceTest(Base):
    def pump(self, root, done, limit=60):
        end = time.time() + limit
        while not done():
            self.assertLess(time.time(), end)
            root.update()
            time.sleep(0.02)

    def test_window(self):
        source = self.make("arayüz.wav", "sine=f=432:r=44100:d=5")
        root = tkinter.Tk()
        root.withdraw()
        app = arayuz.App(root)
        # beklenmeyen bir ileti kutusu testi sonsuza dek bekletmesin
        boxes = [mock.patch.object(
            arayuz.messagebox, name,
            side_effect=AssertionError("beklenmeyen kutu: " + name))
            for name in ("showwarning", "showinfo", "showerror", "askyesno")]
        for box in boxes:
            box.start()
        try:
            self.pump(root, lambda: app.tools)
            app.add_paths([source])
            self.pump(root, lambda: all(i["info"]
                                        for i in app.files.values()))
            settings = app.settings()
            self.assertEqual((settings.fade, settings.noise,
                              settings.loudness), (0.0, "", None))
            app.noise.set("Yağmur benzeri")
            app._refresh()
            self.assertIn("AÇIK", app.options.tab(app.effects_tab, "text"))
            self.assertEqual(app.settings().noise, "yagmur")
            self.assertIn("zayıf", app.evidence.cget("text"))

            # algılama alanı yalnız onayla değiştirir
            for answer, expected in ((False, "440"), (True, "432.0")):
                with mock.patch.object(arayuz.messagebox, "askyesno",
                                       return_value=answer) as ask:
                    app.detect()
                    self.pump(root, lambda: ask.called)
                    self.assertIn("Güven: YÜKSEK", ask.call_args[0][1])
                self.assertEqual(app.a4.get(), expected)

            # önizleme: çalmadan hazırlanır, kapanınca geçici klasör silinir
            app.open_preview()
            window = app.preview
            window.prepare()
            self.pump(root, lambda: window.clips)
            folder = window.folder.name
            with mock.patch.object(onizleme, "play") as play:
                window.play(1)
            play.assert_called_once_with(window.clips.converted)
            window.close()
            self.assertFalse(os.path.exists(folder))

            # üreteç: önizleme üretilir, çalma taklit edilir
            generator = app.generator
            self.assertFalse(generator.built)
            app.tabs.select(generator)   # sekme açılınca kurulur
            self.pump(root, lambda: generator.built)
            generator.minutes.set("0.1")
            with mock.patch.object(onizleme, "play") as play:
                generator.preview()
                self.pump(root, lambda: play.called)
            folder = generator.folder.name
            app.close()
            self.pump(root, lambda: not folder_exists(folder))
        finally:
            for box in boxes:
                box.stop()
            try:
                app.generator.dispose()
                if app.remove_drop:
                    app.remove_drop()
                root.destroy()
            except tkinter.TclError:
                pass  # app.close() zaten yıktı


def folder_exists(path):
    return os.path.exists(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
