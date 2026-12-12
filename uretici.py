"""Binaural / izokronik vuruş üreteci (ses ffmpeg içinde üretilir)."""

import threading
from dataclasses import dataclass

import cekirdek as core

BINAURAL = "binaural"
ISOCHRONIC = "izokronik"
# ad -> vuruş frekansı (Hz)
BEATS = (("Delta", 2.0), ("Theta", 6.0), ("Alfa", 10.0), ("Beta", 18.0),
         ("Gamma", 40.0))
SAMPLE_RATE = 48000
CARRIER_HZ = (50.0, 1000.0)
BEAT_HZ = (0.5, 100.0)
MINUTES = (0.1, 180.0)
LEVEL_DB = (-60.0, -6.0)
DEFAULT_LEVEL_DB = -30.0      # bilerek kısık
_CLICK_GUARD = 0.02           # sn; başta ve sonda tıklama olmasın


@dataclass
class Session:
    kind: str = BINAURAL
    carrier: float = 200.0
    beat: float = 10.0
    minutes: float = 10.0
    level_db: float = DEFAULT_LEVEL_DB
    noise: str = ""
    noise_db: float = -30.0
    fade: float = 0.0
    fmt: str = "flac"


def check(session):
    limits = (("Taşıyıcı (Hz)", session.carrier, CARRIER_HZ),
              ("Vuruş (Hz)", session.beat, BEAT_HZ),
              ("Süre (dakika)", session.minutes, MINUTES),
              ("Ses seviyesi (dB)", session.level_db, LEVEL_DB))
    for name, value, (low, high) in limits:
        if not low <= value <= high:
            raise core.ConvertError("%s %g ile %g arasında olmalı."
                                    % (name, low, high))
    if session.kind not in (BINAURAL, ISOCHRONIC):
        raise core.ConvertError("Bilinmeyen üretim türü.")
    core.check_effects(core.Settings(fade=session.fade, noise=session.noise,
                                     noise_db=session.noise_db))


def channels_hz(session):
    """Binaural: sol ve sağ kulağın frekansı; farkları vuruş frekansıdır."""
    half = session.beat / 2
    return session.carrier - half, session.carrier + half


def source_args(session, seconds):
    amplitude = 10 ** (session.level_db / 20)
    if session.kind == BINAURAL:
        left, right = ("%.8f*sin(2*PI*%.6f*t)" % (amplitude, hz)
                       for hz in channels_hz(session))
    else:
        # taşıyıcı, vuruş hızında aç-kapa; kenarlar tıklamasın diye eğimli
        left = right = (
            r"%.8f*sin(2*PI*%.6f*t)*clip(sin(2*PI*%.6f*t)*3+0.5\,0\,1)"
            % (amplitude, session.carrier, session.beat))
    return ["-f", "lavfi", "-i", "aevalsrc=%s|%s:c=stereo:s=%d:d=%.6f"
            % (left, right, SAMPLE_RATE, seconds)]


def file_stem(session):
    return "%s_%gHz_%gHz" % (session.kind, session.beat, session.carrier)


def generate(tools, session, folder, cancel=None, progress=None,
             seconds=None, stem=None):
    """Seansı dosyaya yazar; (yol, süre sn, notlar) döndürür.

    seconds verilirse yalnız o kadar üretilir (önizleme).
    """
    check(session)
    cancel = cancel or threading.Event()
    report = progress or (lambda fraction: None)
    total = session.minutes * 60
    if seconds is not None:
        total = min(total, seconds)
    count = int(round(total * SAMPLE_RATE))
    total = count / SAMPLE_RATE
    source = source_args(session, total)
    rate = core.output_rate(SAMPLE_RATE, 2, session.fmt)
    chain = ["aformat=sample_fmts=dbl"]
    if session.noise:
        chain.append(core.noise_filter(session.noise, session.noise_db,
                                       SAMPLE_RATE, 2))
    peak, measured, _errors = core.measure(
        tools, source, cancel, chain, lambda f: report(f * 0.4), total)
    fade = session.fade if session.fade > 0 else _CLICK_GUARD
    chain += core.fade_filters(fade, SAMPLE_RATE, measured)
    path, gain = core.write_audio(
        tools, source, chain, rate, 2, session.fmt, stem or file_stem(session),
        folder, measured, peak, cancel, lambda f: report(0.4 + f * 0.6))
    notes = []
    if gain < 0:
        notes.append("Kırpılmayı önlemek için ses %.2f dB kısıldı." % -gain)
    report(1.0)
    return path, total, notes
