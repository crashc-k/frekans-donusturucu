"""Frekans dönüştürme çekirdeği: nota hesabı, ffmpeg komutları, doğrulama.

Arayüzden bağımsızdır; yalnızca standart kütüphane ve ffmpeg/ffprobe kullanır.
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass, field, replace

# Hazır ayarlar: hedef frekans (Hz). 432, "A4 = 432" demektir.
PRESETS = (432, 528, 174, 285, 396, 417, 639, 741, 852, 963)

FORMATS = {
    # anahtar: (görünen ad, uzantı, ffmpeg muxer, kayıpsız mı)
    "flac": ("FLAC 24 bit (kayıpsız, önerilen)", "flac", "flac", True),
    "wav": ("WAV 24 bit (kayıpsız)", "wav", "wav", True),
    "mp3": ("MP3 320 kbps", "mp3", "mp3", False),
    "m4a": ("M4A / AAC 256 kbps", "m4a", "ipod", False),
}

MODE_CLEAN = "temiz"      # asetrate + yeniden örnekleme: süre değişir
MODE_KEEP = "sure_ayni"   # rubberband: süre aynı kalır

# Ölçümle seçildi (440 Hz sinüs, çok tonlu, tıklama ve müzik benzeri sinyaller):
# transients=smooth + phase=independent, varsayılan ayarlara göre belirgin
# biçimde daha az bozulma veriyor; formant=preserved kazanç sağlamadı.
# channels=together kullanılmıyor: bir kanalı diğerine -33 dB sızdırıyor.
RUBBERBAND_OPTS = (
    "pitchq=quality:transients=smooth:phase=independent:channels=apart"
)
SOXR_OPTS = "resampler=soxr:precision=28:cutoff=0.97"
SWR_OPTS = "filter_size=256:phase_shift=16:cutoff=0.97"

CEILING_DB = -0.1
# Arka plan sesi: anahtar -> (görünen ad, tam genlikte ölçülen RMS dBFS).
# Ölçülen değer sayesinde "seviye" her renkte aynı RMS'i verir.
NOISES = {
    "yagmur": ("Yağmur benzeri", -19.3),
    "beyaz": ("Beyaz gürültü", -4.8),
    "pembe": ("Pembe gürültü", -14.3),
    "kahve": ("Kahverengi gürültü", -14.0),
}
NOISE_DB = (-50.0, -12.0)      # izin verilen seviye aralığı (RMS dBFS)
FADE_MAX = 60.0                # saniye
LOUDNESS_LUFS = (-30.0, -10.0)
LOUDNESS_MAX_BOOST = 30.0      # dB; çok kısık kayıt sınırsız yükseltilmez
TAG_KEYS = ("title", "artist", "album", "album_artist", "composer",
            "genre", "date", "track", "disc")

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_SOLFEGE = ("Do", "Do#", "Re", "Re#", "Mi", "Fa", "Fa#", "Sol", "Sol#",
            "La", "La#", "Si")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ConvertError(Exception):
    """Kullanıcıya gösterilecek, anlaşılır hata."""


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------
# Akort hesabı

@dataclass(frozen=True)
class Tuning:
    target_hz: float
    source_a4: float
    note: str          # ör. "C5 (Do)"
    note_hz: float     # kaynak akortta o notanın frekansı
    ratio: float       # perde çarpanı
    a4: float          # çıktının karşılık gelen A4 değeri
    cents: float       # perde kayması


def tuning(target_hz, source_a4=440.0, is_a4=None):
    """Hedef frekans için perde oranını hesaplar.

    432 hazır ayarı A4 = 432 demektir. Diğer değerlerde hedef, eşit
    tamperamanda kendisine en yakın notaya oturtulur (en çok yarım sesin
    yarısı kadar kayma).
    """
    if not 380.0 <= source_a4 <= 500.0:
        raise ConvertError("Kaynak A4 değeri 380 ile 500 Hz arasında olmalı.")
    if not 20.0 <= target_hz <= 20000.0:
        raise ConvertError("Hedef frekans 20 ile 20000 Hz arasında olmalı.")
    if is_a4 is None:
        is_a4 = target_hz == 432
    if is_a4:
        semis = 0
    else:
        semis = round(12 * math.log2(target_hz / source_a4))
    note_hz = source_a4 * 2 ** (semis / 12)
    ratio = target_hz / note_hz
    index = semis + 57  # A4, C0'dan 57 yarım ses yukarıda
    name = "%s%d (%s)" % (_NOTE_NAMES[index % 12], index // 12,
                          _SOLFEGE[index % 12])
    return Tuning(target_hz, source_a4, name, note_hz, ratio,
                  source_a4 * ratio, 1200 * math.log2(ratio))


def asetrate_plan(sample_rate, ratio):
    """asetrate tam sayı ister: (üst örnekleme katı, hız) döndürür.

    Yuvarlama hatası 0,01 sentin altında kalana kadar önce yukarı örneklenir.
    """
    best = None
    for k in (1, 2, 4, 8, 16):
        exact = sample_rate * k * ratio
        rate = round(exact)
        err = abs(rate / exact - 1)
        if best is None or err < best[2]:
            best = (k, rate, err)
        if err <= 5.7e-6:
            break
    return best[0], best[1]


def effective_ratio(sample_rate, ratio, mode):
    if mode == MODE_KEEP:
        return ratio
    k, rate = asetrate_plan(sample_rate, ratio)
    return rate / (sample_rate * k)


def new_duration(duration, sample_rate, ratio, mode):
    if mode == MODE_KEEP:
        return duration
    return duration / effective_ratio(sample_rate, ratio, mode)


# --------------------------------------------------------------------------
# ffmpeg bulma ve dosya bilgisi

def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def find_tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    for folder in (app_dir(), os.path.join(app_dir(), "bin")):
        candidate = os.path.join(folder, exe)
        if os.path.isfile(candidate):
            return candidate
    found = shutil.which(name)
    if found:
        return found
    candidate = os.path.join("C:\\ffmpeg\\bin", exe)
    if os.path.isfile(candidate):
        return candidate
    raise ConvertError(
        "%s bulunamadı.\n\nffmpeg'i C:\\ffmpeg\\bin içine kurun, PATH'e "
        "ekleyin ya da ffmpeg.exe ve ffprobe.exe dosyalarını uygulamanın "
        "yanına koyun." % exe)


class Tools:
    def __init__(self, ffmpeg=None, ffprobe=None):
        self.ffmpeg = ffmpeg or find_tool("ffmpeg")
        self.ffprobe = ffprobe or find_tool("ffprobe")
        probe = self._run_quiet([self.ffmpeg, "-hide_banner", "-filters"])
        names = set(re.findall(r"^\s*\S+\s+(\w+)\s", probe.stdout, re.M))
        if "asetrate" not in names:
            raise ConvertError("Bu ffmpeg çalışmıyor ya da eksik derlenmiş.")
        self.has_rubberband = "rubberband" in names
        test = self._run_quiet([
            self.ffmpeg, "-v", "error", "-f", "lavfi", "-i",
            "anullsrc=r=44100:d=0.1", "-af", "aresample=48000:" + SOXR_OPTS,
            "-f", "null", "-"])
        self.has_soxr = test.returncode == 0

    @staticmethod
    def _run_quiet(args):
        try:
            return subprocess.run(
                args, capture_output=True, encoding="utf-8", errors="replace",
                creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL)
        except OSError as exc:
            raise ConvertError("ffmpeg başlatılamadı: %s" % exc.strerror)

    @property
    def resample_opts(self):
        return SOXR_OPTS if self.has_soxr else SWR_OPTS


@dataclass
class Info:
    sample_rate: int
    channels: int
    duration: float    # bilinmiyorsa 0
    codec: str
    tags: dict = field(default_factory=dict)


def probe(tools, path):
    if not os.path.isfile(path):
        raise ConvertError("Dosya bulunamadı.")
    result = tools._run_quiet([
        tools.ffprobe, "-v", "error", "-of", "json", "-show_format",
        "-show_streams", "-select_streams", "a:0", "file:" + path])
    if result.returncode != 0:
        raise ConvertError("Dosya okunamadı (bozuk ya da desteklenmiyor).")
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise ConvertError("Dosyada ses kanalı yok.")
    stream = streams[0]
    fmt = data.get("format") or {}
    sample_rate = int(stream.get("sample_rate") or 0)
    channels = int(stream.get("channels") or 0)
    if sample_rate <= 0 or channels <= 0:
        raise ConvertError("Ses bilgisi okunamadı.")
    duration = 0.0
    for value in (stream.get("duration"), fmt.get("duration")):
        try:
            duration = float(value)
            break
        except (TypeError, ValueError):
            pass
    tags = {}
    for source in (stream.get("tags") or {}, fmt.get("tags") or {}):
        for key, value in source.items():
            if key.lower() in TAG_KEYS:
                tags[key.lower()] = str(value)
    return Info(sample_rate, channels, duration,
                stream.get("codec_name", ""), tags)


# --------------------------------------------------------------------------
# Dönüştürme

@dataclass
class Settings:
    target_hz: float = 432.0
    source_a4: float = 440.0
    mode: str = MODE_CLEAN
    fmt: str = "flac"
    out_dir: str = ""          # boşsa kaynağın yanı
    tone: bool = False
    tone_db: float = -40.0
    keep_tags: bool = True
    fade: float = 0.0          # giriş/çıkış süresi (sn); 0 kapalı
    noise: str = ""            # NOISES anahtarı; boş kapalı
    noise_db: float = -30.0
    loudness: float = None     # hedef LUFS; None kapalı


@dataclass
class Result:
    path: str
    duration_in: float
    duration_out: float
    gain_db: float
    notes: list


def output_rate(sample_rate, channels, fmt):
    """Biçimin izin verdiği en yakın örnekleme hızı."""
    if fmt == "mp3":
        if channels > 2:
            raise ConvertError(
                "MP3 en fazla 2 kanal destekler; FLAC ya da WAV seçin.")
        allowed = (8000, 11025, 12000, 16000, 22050, 24000, 32000,
                   44100, 48000)
    elif fmt == "m4a":
        allowed = (7350, 8000, 11025, 12000, 16000, 22050, 24000, 32000,
                   44100, 48000, 64000, 88200, 96000)
    else:
        return sample_rate
    if sample_rate in allowed:
        return sample_rate
    if sample_rate > allowed[-1]:
        family = [r for r in allowed
                  if r % 11025 == 0] if sample_rate % 11025 == 0 else allowed
        return family[-1]
    return next(r for r in allowed if r > sample_rate)


def noise_filter(kind, level_db, sample_rate, channels):
    """Sesin üstüne arka plan sesi karıştıran tek süzgeç öğesi.

    Gürültü ffmpeg içinde sabit tohumla üretilir: ölçüm ve yazma geçişleri
    aynı sesi görür.
    """
    if kind not in NOISES:
        raise ConvertError("Bilinmeyen arka plan sesi.")
    level = min(max(level_db, NOISE_DB[0]), NOISE_DB[1])
    gain = level - NOISES[kind][1]
    base = "anoisesrc=r=48000:a=1:c=%s:s=%d"
    if kind == "yagmur":
        # sürekli hışırtı (pembe) + seyrek damlalar (beyazın en uçları)
        graph = (base % ("pink", 7) + ",highpass=f=400,lowpass=f=7000[rb];"
                 + base % ("white", 11)
                 + r",aeval=if(gt(abs(val(0))\,0.998)\,val(0)\,0),"
                   "highpass=f=1200,lowpass=f=6000[rd];"
                   "[rb][rd]amix=inputs=2:normalize=0")
    else:
        color = {"beyaz": "white", "pembe": "pink", "kahve": "brown"}[kind]
        graph = base % (color, 7)
    copies = "|".join("c%d=c0" % i for i in range(channels))
    return ("anull[prog];%s,volume=%.4fdB:precision=double,aresample=%d,"
            "pan=%dc|%s[noise];[prog][noise]amix=inputs=2:duration=first:"
            "normalize=0,aformat=sample_fmts=dbl"
            % (graph, gain, sample_rate, channels, copies))


def fade_filters(seconds, sample_rate, count):
    """Giriş ve çıkış yumuşatması (örnek hassasiyetinde).

    Kısa seste süre yarıya indirilir; giriş ve çıkış üst üste binmez.
    """
    length = min(int(round(seconds * sample_rate)), count // 2)
    if length <= 0:
        return []
    return ["asetpts=N/SR/TB", "afade=t=in:ss=0:ns=%d" % length,
            "afade=t=out:ss=%d:ns=%d" % (count - length, length)]


def check_effects(settings):
    if not 0.0 <= settings.fade <= FADE_MAX:
        raise ConvertError("Yumuşak giriş/çıkış süresi 0 ile %d sn arası."
                           % FADE_MAX)
    if settings.noise and not NOISE_DB[0] <= settings.noise_db <= NOISE_DB[1]:
        raise ConvertError("Arka plan sesi seviyesi %d ile %d dB arası."
                           % NOISE_DB)
    if settings.loudness is not None and not (
            LOUDNESS_LUFS[0] <= settings.loudness <= LOUDNESS_LUFS[1]):
        raise ConvertError("Hedef ses seviyesi %d ile %d LUFS arası."
                           % LOUDNESS_LUFS)


def filter_chain(tools, info, tune, settings, out_sr, program_gain=0.0):
    filters = ["aformat=sample_fmts=dbl"]
    opts = tools.resample_opts
    if settings.mode == MODE_CLEAN:
        k, rate = asetrate_plan(info.sample_rate, tune.ratio)
        if k > 1:
            filters.append("aresample=%d:%s" % (info.sample_rate * k, opts))
        filters.append("asetrate=%d" % rate)
        filters.append("aresample=%d:%s" % (out_sr, opts))
    else:
        if not tools.has_rubberband:
            raise ConvertError(
                "Bu ffmpeg'de rubberband filtresi yok; 'En temiz' modunu "
                "kullanın.")
        filters.append("rubberband=pitch=%.12f:%s"
                       % (tune.ratio, RUBBERBAND_OPTS))
        if out_sr != info.sample_rate:
            filters.append("aresample=%d:%s" % (out_sr, opts))
    filters.append("aformat=sample_fmts=dbl")
    if program_gain:
        filters.append("volume=%.6fdB:precision=double" % program_gain)
    if settings.tone:
        if tune.target_hz >= out_sr / 2:
            raise ConvertError("Ton frekansı bu örnekleme hızı için yüksek.")
        level = min(max(settings.tone_db, -60.0), -20.0)
        filters.append("aeval=val(ch)+%.10f*sin(2*PI*%.6f*t):c=same"
                       % (10 ** (level / 20), tune.target_hz))
    if settings.noise:
        filters.append(noise_filter(settings.noise, settings.noise_db,
                                    out_sr, info.channels))
    return filters


def run_ffmpeg(tools, args, cancel, progress=None, total=0.0):
    """ffmpeg'i çalıştırır, günlük metnini döndürür. İptal edilebilir."""
    command = [tools.ffmpeg, "-hide_banner", "-nostdin", "-nostats",
               "-v", "level+info", "-progress", "pipe:1", *args]
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=log, creationflags=_NO_WINDOW)
        except OSError as exc:
            raise ConvertError("ffmpeg başlatılamadı: %s" % exc.strerror)

        def read_progress():
            for line in proc.stdout:
                if progress and total > 0 and line.startswith(b"out_time_us="):
                    try:
                        done = int(line.split(b"=", 1)[1]) / 1e6
                    except ValueError:
                        continue
                    progress(min(max(done / total, 0.0), 1.0))

        reader = threading.Thread(target=read_progress, daemon=True)
        reader.start()
        try:
            while True:
                if cancel.is_set():
                    raise Cancelled()
                try:
                    proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            reader.join(timeout=5)
            proc.stdout.close()
        log.seek(0)
        text = log.read().decode("utf-8", "replace")
    if proc.returncode != 0:
        errors = [ln for ln in text.splitlines()
                  if "[error]" in ln or "[fatal]" in ln]
        raise ConvertError("ffmpeg hatası: " + "\n".join(errors[-4:]))
    return text


def _stats(text):
    """astats çıktısından (tepe dBFS, örnek sayısı)."""
    peak = re.findall(r"Peak level dB:\s*(\S+)", text)
    count = re.findall(r"Number of samples:\s*(\d+)", text)
    if not peak or not count:
        raise ConvertError("Ses çözülemedi (dosya boş ya da çok kısa).")
    value = float(peak[-1])
    return value, int(count[-1])


ASTATS = ("astats=measure_perchannel=none:"
          "measure_overall=Peak_level+Number_of_samples")


def _input(source):
    """Dosya yolu ya da hazır ffmpeg girdi argümanları (liste)."""
    return source if isinstance(source, list) else ["-i", "file:" + source]


def measure(tools, path, cancel, pre=(), progress=None, total=0.0):
    text = run_ffmpeg(
        tools, [*_input(path), "-map", "0:a:0", "-af",
                ",".join([*(pre or ["aformat=sample_fmts=dbl"]), ASTATS]),
                "-f", "null", "-"],
        cancel, progress, total)
    peak, count = _stats(text)
    return peak, count, "[error]" in text


def loudness(tools, path, cancel, pre=(), progress=None, total=0.0):
    """Bütünleşik ses yüksekliği (EBU R128, LUFS); ölçülemezse None."""
    text = run_ffmpeg(
        tools, [*_input(path), "-map", "0:a:0", "-af",
                ",".join([*(pre or ["aformat=sample_fmts=dbl"]),
                          "ebur128=framelog=quiet"]),
                "-f", "null", "-"],
        cancel, progress, total)
    found = re.findall(r"^\s*I:\s*(\S+)\s*LUFS", text, re.M)
    if not found:
        raise ConvertError("Ses yüksekliği ölçülemedi.")
    value = float(found[-1])
    return value if value > -69.9 else None  # -70: sessiz ya da çok kısa


def _suffix(target_hz):
    return "_%sHz" % ("%.3f" % target_hz).rstrip("0").rstrip(".")


def free_name(folder, stem, extension):
    """Var olan dosyanın üstüne yazmayan ilk ad."""
    path = os.path.join(folder, "%s.%s" % (stem, extension))
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, "%s (%d).%s" % (stem, n, extension))
        n += 1
    return path


def _codec_args(fmt):
    if fmt == "flac":
        return ["-c:a", "flac", "-sample_fmt", "s32",
                "-bits_per_raw_sample", "24", "-compression_level", "8"]
    if fmt == "wav":
        return ["-c:a", "pcm_s24le", "-rf64", "auto"]
    if fmt == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3"]
    return ["-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"]


def write_audio(tools, source, chain, out_sr, channels, fmt, stem, folder,
                count, peak, cancel, report, metadata=()):
    """Süzülmüş sesi yazar, doğrular ve üstüne yazmadan adlandırır.

    chain ile ölçülen count (örnek) ve peak (dBFS) verilir. Kırpılacaksa
    gerektiği kadar kısılır. (yol, uygulanan kazanç dB) döndürür.
    """
    _label, extension, muxer, lossless = FORMATS[fmt]
    duration_out = count / out_sr
    silent = peak == float("-inf")
    gain = 0.0 if silent else min(0.0, CEILING_DB - peak)
    if not os.path.isdir(folder):
        raise ConvertError("Çıktı klasörü bulunamadı.")
    partial = os.path.join(folder, "%s.%s.part.%s"
                           % (stem[:80], uuid.uuid4().hex[:8], extension))
    metadata = ["-map_metadata", "-1", "-map_chapters", "-1", *metadata]
    try:
        for attempt in range(3):
            filters = list(chain)
            if gain < 0:
                filters.append("volume=%.6fdB:precision=double" % gain)
            run_ffmpeg(
                tools,
                ["-n", *_input(source), "-map", "0:a:0", "-vn",
                 "-af", ",".join(filters), "-ar", str(out_sr), *metadata,
                 "-fflags", "+bitexact", "-flags:a", "+bitexact",
                 *_codec_args(fmt), "-f", muxer, "file:" + partial],
                cancel, lambda f: report(f), duration_out)

            # doğrulama: çıktıyı baştan sona çöz
            if not os.path.isfile(partial) or os.path.getsize(partial) == 0:
                raise ConvertError("Çıktı dosyası oluşmadı.")
            out_info = probe(tools, partial)
            out_peak, out_count, out_errors = measure(tools, partial, cancel)
            if (out_errors or out_info.sample_rate != out_sr
                    or out_info.channels != channels):
                raise ConvertError("Çıktı doğrulanamadı (biçim hatalı).")
            tolerance = 2 if lossless else int(out_sr * 0.15)
            if abs(out_count - count) > tolerance:
                raise ConvertError("Çıktı doğrulanamadı (süre tutmuyor).")
            if not silent and out_peak == float("-inf"):
                raise ConvertError("Çıktı doğrulanamadı (ses boş).")
            if out_peak <= 0.0:
                break
            # kayıplı kodlayıcı tepeyi aştıysa gerektiği kadar daha kıs
            gain -= out_peak - CEILING_DB
            os.remove(partial)
        else:
            raise ConvertError("Kırpılmasız çıktı üretilemedi.")

        while True:
            target = free_name(folder, stem, extension)
            try:
                os.rename(partial, target)  # Windows'ta üstüne yazmaz
                break
            except FileExistsError:
                continue
    except OSError as exc:
        raise ConvertError("Dosya yazılamadı: %s" % (exc.strerror or exc))
    finally:
        if os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass
    return target, gain


def convert(tools, source, settings, cancel=None, progress=None):
    """Tek dosyayı dönüştürür; çıktıyı doğrulamadan başarı bildirmez."""
    cancel = cancel or threading.Event()
    report = progress or (lambda fraction: None)
    source = os.path.abspath(source)
    check_effects(settings)
    info = probe(tools, source)
    tune = tuning(settings.target_hz, settings.source_a4)
    out_sr = output_rate(info.sample_rate, info.channels, settings.fmt)
    expected = new_duration(info.duration, info.sample_rate, tune.ratio,
                            settings.mode)
    notes = []
    if out_sr != info.sample_rate:
        notes.append("Bu biçim %d Hz desteklemediği için %d Hz yazıldı."
                     % (info.sample_rate, out_sr))

    # ses seviyesi eşitleme: önce yalnız şarkının yüksekliği ölçülür; arka
    # plan sesi ayarlanan seviyede kalsın diye kazanç ondan önce uygulanır
    program_gain, start = 0.0, 0.0
    if settings.loudness is not None:
        plain = replace(settings, tone=False, noise="")
        level = loudness(
            tools, source, cancel,
            filter_chain(tools, info, tune, plain, out_sr),
            lambda f: report(f * 0.2), expected)
        start = 0.2
        if level is None:
            notes.append("Uyarı: ses yüksekliği ölçülemedi (sessiz ya da çok "
                         "kısa); seviye eşitlenmedi.")
        else:
            program_gain = settings.loudness - level
            if program_gain > LOUDNESS_MAX_BOOST:
                program_gain = LOUDNESS_MAX_BOOST
                notes.append("Uyarı: kayıt çok kısık; en çok %d dB "
                             "yükseltildi." % LOUDNESS_MAX_BOOST)
    chain = filter_chain(tools, info, tune, settings, out_sr, program_gain)

    # 1. geçiş: işlenmiş sesin tepesini ve uzunluğunu ölç
    peak, count, had_errors = measure(
        tools, source, cancel, chain,
        lambda f: report(start + f * (0.45 - start)), expected)
    if count == 0:
        raise ConvertError("Ses çözülemedi (dosya boş ya da çok kısa).")
    duration_out = count / out_sr
    if had_errors:
        notes.append("Uyarı: kaynak okunurken hata oluştu; bozuk bölüm "
                     "olabilir.")
    if expected > 0 and expected - duration_out > max(1.0, expected * 0.02):
        notes.append("Uyarı: çıktı beklenenden kısa; kaynak eksik ya da "
                     "bozuk olabilir.")
    if settings.fade > 0:
        chain = chain + fade_filters(settings.fade, out_sr, count)
        if settings.fade > duration_out / 2:
            notes.append("Ses kısa olduğu için giriş/çıkış süresi %.1f sn "
                         "yapıldı." % (duration_out / 2))

    metadata = []
    if settings.keep_tags:
        for key, value in info.tags.items():
            metadata += ["-metadata", "%s=%s" % (key, value)]
    folder = settings.out_dir or os.path.dirname(source)
    stem = os.path.splitext(os.path.basename(source))[0] + _suffix(
        settings.target_hz)
    target, gain = write_audio(
        tools, source, chain, out_sr, info.channels, settings.fmt, stem,
        folder, count, peak, cancel, lambda f: report(0.45 + f * 0.45),
        metadata)

    if settings.loudness is not None and program_gain:
        reached = loudness(tools, target, cancel)
        if reached is not None:
            if gain < 0 and settings.loudness - reached > 0.5:
                notes.insert(0, "Ses seviyesi: hedef %g LUFS'a kırpılmadan "
                             "ulaşılamadı; %.1f LUFS oldu."
                             % (settings.loudness, reached))
            else:
                notes.insert(0, "Ses seviyesi eşitlendi: %.1f LUFS."
                             % reached)
    elif gain < 0:
        notes.insert(0, "Kırpılmayı önlemek için ses %.2f dB kısıldı." % -gain)
    report(1.0)
    return Result(target, info.duration, duration_out, gain, notes)
