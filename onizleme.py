"""30 saniyelik A/B önizleme: geçici WAV üretimi ve winsound ile çalma."""

import os
import threading
from dataclasses import dataclass, replace

import cekirdek as core

LENGTH = 30.0
MAX_PLAY_RATE = 48000


@dataclass
class Clips:
    original: str
    converted: str
    start: float
    notes: list


def default_start(duration):
    """Uzun kayıtta baştaki sessizlik/giriş yerine üçte birlik nokta."""
    return round(max(0.0, min(duration / 3, duration - LENGTH)))


def blind_settings(settings):
    """Kör testte yalnız perde farkı kalsın: ek sesler ve efektler kapalı."""
    return replace(settings, tone=False, noise="", fade=0.0, loudness=None)


def _play_args(source, target, gain_db=0.0):
    filters = ["volume=%.4fdB:precision=double" % gain_db] if gain_db else []
    args = ["-i", "file:" + source, "-map", "0:a:0"]
    if filters:
        args += ["-af", ",".join(filters)]
    return args + ["-c:a", "pcm_s16le", "-f", "wav", "file:" + target]


def make(tools, source, settings, start, folder, blind=False, cancel=None,
         length=LENGTH):
    """folder içine orijinal ve çevrilmiş kesitleri yazar.

    Kör testte iki kesit aynı ses yüksekliğine getirilir (yüksek olan
    kısılır) ki fark seviyeden anlaşılmasın.
    """
    cancel = cancel or threading.Event()
    info = core.probe(tools, source)
    start = max(0.0, float(start))
    if info.duration and start >= info.duration:
        raise core.ConvertError("Başlangıç, kaydın süresinden uzun.")
    segment = os.path.join(folder, "kesit.wav")
    args = ["-y", "-ss", "%.3f" % start, "-t", "%.3f" % length,
            "-i", "file:" + source, "-map", "0:a:0", "-vn"]
    if info.channels > 2:
        args += ["-ac", "2"]
    if info.sample_rate > MAX_PLAY_RATE:
        args += ["-ar", str(MAX_PLAY_RATE)]
    core.run_ffmpeg(tools, args + ["-c:a", "pcm_f32le", "-map_metadata", "-1",
                                   "file:" + segment], cancel)
    used = blind_settings(settings) if blind else settings
    result = core.convert(
        tools, segment,
        replace(used, fmt="wav", out_dir=folder, keep_tags=False), cancel)

    gains = [0.0, 0.0]
    if blind:
        levels = [core.loudness(tools, p, cancel)
                  for p in (segment, result.path)]
        if None not in levels:
            quiet = min(levels)
            gains = [quiet - level for level in levels]
    paths = [os.path.join(folder, "a.wav"), os.path.join(folder, "b.wav")]
    for source_path, target, gain in zip((segment, result.path), paths, gains):
        core.run_ffmpeg(tools, ["-y", *_play_args(source_path, target, gain)],
                        cancel)
    os.remove(segment)
    os.remove(result.path)
    return Clips(paths[0], paths[1], start, result.notes)


def play(path):
    """Eşzamansız çalar; çalınamazsa ConvertError."""
    try:
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC
                           | winsound.SND_NODEFAULT)
    except (ImportError, RuntimeError) as exc:
        raise core.ConvertError("Ses çalınamadı: %s" % exc)


def stop():
    try:
        import winsound
        winsound.PlaySound(None, 0)
    except (ImportError, RuntimeError):
        pass  # çalan bir şey yoksa sorun değil
