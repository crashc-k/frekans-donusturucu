"""Testler: python -B test_donusturucu.py

Gerçek ffmpeg ile çalışır; geçici klasör dışında dosya yazmaz.
"""

import array
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter
import unittest
from unittest import mock

import arayuz
import cekirdek as core
import derle_kur
import surukle

SR = 44100
SECONDS = 8
NOTES = []


def ffmpeg(tools, *args):
    done = subprocess.run([tools.ffmpeg, "-v", "error", "-y", *args],
                          capture_output=True, check=True)
    return done.stdout


def decode(tools, path):
    data = array.array("d")
    data.frombytes(ffmpeg(tools, "-i", path, "-f", "f64le", "-ac", "1", "-"))
    return data


def power(x, freq, sr):
    """Hann pencereli tek frekans gücü (Goertzel)."""
    coeff = 2 * math.cos(2 * math.pi * freq / sr)
    step = 2 * math.pi / (len(x) - 1)
    s1 = s2 = 0.0
    for i, v in enumerate(x):
        s1, s2 = v * (0.5 - 0.5 * math.cos(step * i)) + coeff * s1 - s2, s1
    return s1 * s1 + s2 * s2 - coeff * s1 * s2


def dominant(x, sr, around, span=0.6):
    low, high = around - span, around + span
    for _ in range(22):
        a, b = low + (high - low) / 3, high - (high - low) / 3
        if power(x, a, sr) < power(x, b, sr):
            low = a
        else:
            high = b
    return (low + high) / 2


def residual_db(x, freq, sr, block=4410):
    """En iyi sinüs çıkarıldıktan sonra kalan (gürültü + bozulma), dB."""
    w = 2 * math.pi * freq / sr
    cos = [math.cos(w * i) for i in range(block)]
    sin = [math.sin(w * i) for i in range(block)]
    cc = sum(v * v for v in cos)
    ss = sum(v * v for v in sin)
    cs = sum(a * b for a, b in zip(cos, sin))
    det = cc * ss - cs * cs
    total = rest = 0.0
    for start in range(0, len(x) - block + 1, block):
        seg = x[start:start + block]
        xc = sum(a * b for a, b in zip(seg, cos))
        xs = sum(a * b for a, b in zip(seg, sin))
        a, b = (xc * ss - xs * cs) / det, (xs * cc - xc * cs) / det
        for v, c, s in zip(seg, cos, sin):
            model = a * c + b * s
            total += model * model
            rest += (v - model) ** 2
    return 10 * math.log10(rest / total + 1e-30)


class TuningTest(unittest.TestCase):
    def test_432(self):
        t = core.tuning(432, 440)
        self.assertAlmostEqual(t.ratio, 432 / 440)
        self.assertAlmostEqual(t.a4, 432)
        self.assertTrue(t.note.startswith("A4"))

    def test_528_and_963(self):
        t = core.tuning(528)
        self.assertTrue(t.note.startswith("C5"), t.note)
        self.assertAlmostEqual(t.a4, 443.993, places=2)
        t = core.tuning(963)
        self.assertTrue(t.note.startswith("B5"), t.note)
        self.assertAlmostEqual(t.ratio, 963 / 987.7666, places=5)

    def test_all_presets_shift_under_half_semitone(self):
        for target in core.PRESETS:
            self.assertLessEqual(abs(core.tuning(target).cents), 50, target)

    def test_asetrate_error_is_inaudible(self):
        for sr in (8000, 22050, 44100, 48000, 96000, 192000):
            for target in core.PRESETS:
                ratio = core.tuning(target).ratio
                got = core.effective_ratio(sr, ratio, core.MODE_CLEAN)
                self.assertLess(abs(1200 * math.log2(got / ratio)), 0.02)


class DropTest(unittest.TestCase):
    def test_collect_files_folders_and_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "Müzik klasörü'm ığ")
            os.makedirs(os.path.join(folder, "alt klasör"))
            os.mkdir(os.path.join(tmp, "boş"))
            names = ("Şarkı 1.MP3", os.path.join("alt klasör", "2'nci.wav"),
                     "not.txt")
            paths = [os.path.join(folder, n) for n in names]
            loose = os.path.join(tmp, "resim.jpg")
            for path in paths + [loose]:
                open(path, "wb").close()
            found, skipped, problems = surukle.collect(
                [folder, loose, os.path.join(tmp, "boş"),
                 os.path.join(tmp, "yok.mp3")])
            self.assertEqual(found, paths[:2])
            self.assertEqual(skipped, [paths[2], loose])
            self.assertEqual(len(problems), 2, problems)
            found, _skipped, problems = surukle.collect([folder], limit=1)
            self.assertEqual(len(found), 1)
            self.assertTrue(problems)


class StartupTest(unittest.TestCase):
    """Pencere ffmpeg yoklamasını beklemeden açılır."""

    def test_window_does_not_wait_for_ffmpeg(self):
        real, release = core.Tools, threading.Event()

        def slow():
            release.wait(20)
            return real()

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ses.wav")
            ffmpeg(real(), "-f", "lavfi", "-i", "sine=d=1", path)
            core.Tools = slow
            root = tkinter.Tk()
            root.withdraw()
            try:
                app = arayuz.App(root)  # yoklama bitmeden döner
                self.assertIsNone(app.tools)
                self.assertEqual(str(app.start_button.cget("state")),
                                 "disabled")
                app.add_paths([path])
                row = next(iter(app.files))
                self.assertEqual(app.tree.set(row, "state"), "okunuyor")
                release.set()
                end = time.time() + 30
                while app.tree.set(row, "state") != "hazır":
                    self.assertLess(time.time(), end)
                    root.update()
                    time.sleep(0.02)
                self.assertEqual(str(app.start_button.cget("state")),
                                 "normal")
            finally:
                release.set()
                core.Tools = real
                if app.remove_drop:
                    app.remove_drop()
                root.destroy()


class InstallTest(unittest.TestCase):
    def test_running_app_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "kurulu")
            built = os.path.join(tmp, "yeni derleme")
            os.mkdir(target)
            os.mkdir(built)
            exe = os.path.join(target, derle_kur.NAME + ".exe")
            shutil.copy(os.path.join(os.environ["SystemRoot"], "System32",
                                     "ping.exe"), exe)
            data = os.path.join(target, "veri.txt")
            for path in (data, os.path.join(built, "yeni.txt")):
                open(path, "w").close()
            running = subprocess.Popen(
                [exe, "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL)
            try:
                self.assertTrue(derle_kur.in_use(target))
                # klasör adı değiştirmeye bel bağlanmaz: kopyalama bile başlamaz
                with mock.patch.object(derle_kur.shutil, "copytree") as copy:
                    with self.assertRaises(SystemExit):
                        derle_kur.install(built, target)
                copy.assert_not_called()
                self.assertTrue(os.path.isfile(data))
                self.assertIsNone(running.poll())
            finally:
                running.kill()  # yalnız bu testin açtığı süreç
                running.wait()
            end = time.time() + 30  # virüs tarayıcı kısa süre tutabilir
            while derle_kur.in_use(target) and time.time() < end:
                time.sleep(0.2)
            derle_kur.install(built, target)  # kapalıyken kurulur
            self.assertEqual(os.listdir(target), ["yeni.txt"])
            self.assertEqual(sorted(os.listdir(tmp)),
                             ["kurulu", "yeni derleme"])


class ConvertTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = core.Tools()
        cls.tmp = tempfile.TemporaryDirectory()
        # boşluk, kesme işareti ve Türkçe karakterli yol
        cls.dir = os.path.join(cls.tmp.name, "Şarkı klasörü Drive'ım ığüşöç")
        os.mkdir(cls.dir)
        cls.sine = os.path.join(cls.dir, "deneme 440 Hz'lik ses.wav")
        ffmpeg(cls.tools, "-f", "lavfi", "-i",
               "aevalsrc=0.5*sin(2*PI*440*t):s=%d:d=%d" % (SR, SECONDS),
               "-c:a", "pcm_s24le", cls.sine)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def analyse(self, path, expected):
        x = decode(self.tools, path)
        middle = x[SR:5 * SR]
        freq = dominant(middle, SR, expected)
        return x, freq, residual_db(middle, freq, SR)

    def test_both_modes_432(self):
        for mode, seconds in ((core.MODE_CLEAN, SECONDS * 440 / 432),
                              (core.MODE_KEEP, SECONDS)):
            result = core.convert(self.tools, self.sine,
                                  core.Settings(mode=mode))
            x, freq, noise = self.analyse(result.path, 432)
            NOTES.append("%-9s %.4f Hz  süre %.4f sn  artık %.1f dB"
                         % (mode, freq, len(x) / SR, noise))
            self.assertAlmostEqual(freq, 432, delta=0.1)
            self.assertAlmostEqual(len(x) / SR, seconds, delta=0.002)
            self.assertLess(noise, -55 if mode == core.MODE_KEEP else -75)
            info = core.probe(self.tools, result.path)
            self.assertEqual((info.sample_rate, info.channels), (SR, 1))

    def test_stereo_channels_do_not_leak(self):
        source = os.path.join(self.dir, "stereo.wav")
        ffmpeg(self.tools, "-f", "lavfi", "-i",
               "aevalsrc=0.5*sin(2*PI*440*t)|0.3*sin(2*PI*1000*t):s=48000:d=6",
               "-c:a", "pcm_s24le", source)
        result = core.convert(self.tools, source,
                              core.Settings(mode=core.MODE_KEEP))
        data = array.array("d")
        data.frombytes(ffmpeg(self.tools, "-i", result.path,
                              "-f", "f64le", "-"))
        for channel, freq in ((0, 440 * 432 / 440), (1, 1000 * 432 / 440)):
            x = data[channel::2][48000:5 * 48000]
            self.assertLess(residual_db(x, freq, 48000, 4800), -55, channel)

    def test_528_963_and_no_overwrite(self):
        for target, note_hz in ((528, 523.2511), (963, 987.7666)):
            settings = core.Settings(target_hz=target, fmt="wav")
            first = core.convert(self.tools, self.sine, settings)
            second = core.convert(self.tools, self.sine, settings)
            self.assertNotEqual(first.path, second.path)
            self.assertIn("_%dHz (2)" % target, second.path)
            expected = 440 * target / note_hz
            _x, freq, _n = self.analyse(first.path, expected)
            NOTES.append("%d: 440 -> %.4f Hz (beklenen %.4f)"
                         % (target, freq, expected))
            self.assertAlmostEqual(freq, expected, delta=0.1)
        self.assertFalse([n for n in os.listdir(self.dir) if ".part." in n])

    def test_tone(self):
        result = core.convert(self.tools, self.sine, core.Settings(
            target_hz=963, tone=True, tone_db=-30))
        x = decode(self.tools, result.path)[SR:3 * SR]
        with_tone = power(x, 963, SR)
        self.assertGreater(with_tone, power(x, 1100, SR) * 1e4)

    def test_loud_source_does_not_clip_and_tags_are_filtered(self):
        source = os.path.join(self.dir, "yüksek.flac")
        ffmpeg(self.tools, "-f", "lavfi", "-i",
               "aevalsrc=if(lt(mod(t*997\\,1)\\,0.5)\\,0.999\\,-0.999)"
               "|0.5*sin(2*PI*300*t):s=48000:d=2",
               "-metadata", "title=Şarkı", "-metadata", "comment=gizli",
               "-metadata", "location=+40.0+27.0/", source)
        for fmt in core.FORMATS:
            result = core.convert(self.tools, source,
                                  core.Settings(fmt=fmt))
            self.assertLess(result.gain_db, 0, fmt)
            self.assertTrue(any("kısıldı" in n for n in result.notes))
            peak, _count, errors = core.measure(
                self.tools, result.path, threading.Event())
            self.assertLessEqual(peak, 0.0, fmt)
            self.assertFalse(errors)
            info = core.probe(self.tools, result.path)
            self.assertEqual(info.tags, {"title": "Şarkı"}, fmt)
            self.assertEqual((info.sample_rate, info.channels), (48000, 2))
            with open(result.path, "rb") as handle:
                raw = handle.read()
            self.assertNotIn(b"gizli", raw)
            self.assertNotIn(b"+40.0", raw)

    def test_video_input_and_errors(self):
        video = os.path.join(self.dir, "görüntü.mp4")
        ffmpeg(self.tools, "-f", "lavfi", "-i", "color=s=64x64:d=2", "-f",
               "lavfi", "-i", "sine=f=440:r=44100:d=2", "-shortest", video)
        result = core.convert(self.tools, video,
                              core.Settings(fmt="m4a"))
        self.assertTrue(os.path.getsize(result.path) > 1000)

        silent_video = os.path.join(self.dir, "sessiz.mp4")
        ffmpeg(self.tools, "-f", "lavfi", "-i", "color=s=64x64:d=1",
               silent_video)
        broken = os.path.join(self.dir, "bozuk.mp3")
        with open(broken, "wb") as handle:
            handle.write(b"ses degil" * 50)
        tiny = os.path.join(self.dir, "minik.wav")
        ffmpeg(self.tools, "-f", "lavfi", "-i",
               "sine=r=44100", "-af", "atrim=end_sample=100", tiny)
        before = set(os.listdir(self.dir))
        for path, mode in ((silent_video, core.MODE_CLEAN),
                           (broken, core.MODE_CLEAN),
                           (tiny, core.MODE_KEEP)):
            with self.assertRaises(core.ConvertError, msg=path):
                core.convert(self.tools, path, core.Settings(mode=mode))
        self.assertEqual(before, set(os.listdir(self.dir)))

    def test_cancel_leaves_no_file(self):
        before = set(os.listdir(self.dir))
        cancel = threading.Event()
        with self.assertRaises(core.Cancelled):
            core.convert(self.tools, self.sine,
                         core.Settings(mode=core.MODE_KEEP), cancel,
                         lambda f: f >= 0.45 and cancel.set())
        self.assertEqual(before, set(os.listdir(self.dir)))


if __name__ == "__main__":
    program = unittest.main(exit=False, verbosity=2)
    print("\n".join(NOTES))
    raise SystemExit(not program.result.wasSuccessful())
