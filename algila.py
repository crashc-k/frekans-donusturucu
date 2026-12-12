"""Kayıttaki A4 akordunu tahmin eder (ek bağımlılık yok).

Yöntem: sesin birkaç bölümü mono 11025 Hz'e indirilir, her pencerede FFT
tepeleri bulunur ve her tepenin en yakın yarım sesten sapması (sent) alınır.
Sapmalar 100 sentlik bir çember üzerinde ortalanır: ortalamanın yönü akordu,
uzunluğu (0-1) tepelerin ne kadar anlaştığını verir.

Sınır: yalnız yarım sesin yarısı (±50 sent, yaklaşık 427,5-452,9 Hz) içindeki
sapma ayırt edilebilir; bunun ötesi komşu notayla aynı görünür.
"""

import array
import cmath
import math
import os
import tempfile
import threading
from dataclasses import dataclass

import cekirdek as core

RATE = 11025
FRAME = 8192
HOP = 4096
SEGMENT = 20.0               # sn; uzun kayıtta üç bölüm okunur
LOW_HZ, HIGH_HZ = 120.0, 2000.0
PEAKS_PER_FRAME = 12
MIN_PEAKS = 8                # kısa kayıtta tek ses: yaklaşık 4 sn

HIGH, MEDIUM, LOW = "yüksek", "orta", "düşük"


@dataclass
class Estimate:
    a4: float
    cents: float       # 440'a göre sapma
    agreement: float   # 0-1: tepelerin aynı akordu gösterme ölçüsü
    spread: float      # bölümler arasındaki en büyük fark (sent)
    peaks: int
    level: str         # HIGH / MEDIUM / LOW


def _fft(x):
    """Yerinde radix-2 FFT; len(x) ikinin kuvveti."""
    n = len(x)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            x[i], x[j] = x[j], x[i]
    size = 2
    while size <= n:
        half = size // 2
        twiddle = [cmath.exp(-2j * math.pi * k / size) for k in range(half)]
        for start in range(0, n, size):
            middle = start + half
            upper = x[start:middle]
            lower = [a * w for a, w in zip(x[middle:start + size], twiddle)]
            x[start:middle] = [a + b for a, b in zip(upper, lower)]
            x[middle:start + size] = [a - b for a, b in zip(upper, lower)]
        size *= 2
    return x


_WINDOW = []


def frame_peaks(samples):
    """Bir pencerenin belirgin tepeleri: [(Hz, genlik)]."""
    if not _WINDOW:
        _WINDOW.extend(0.5 - 0.5 * math.cos(2 * math.pi * i / FRAME)
                       for i in range(FRAME))
    spectrum = _fft([complex(v * w) for v, w in zip(samples, _WINDOW)])
    low = int(LOW_HZ * FRAME / RATE)
    high = int(HIGH_HZ * FRAME / RATE) + 2
    mags = [abs(v) for v in spectrum[:high + 1]]
    top = max(mags[low:high])
    if top < 1e-3:       # sessiz pencere
        return []
    floor = sorted(mags[low:high])[(high - low) // 2]   # ortanca: gürültü tabanı
    threshold = max(top * 0.03, floor * 8)
    peaks = []
    for k in range(low, high):
        m = mags[k]
        if m < threshold or m <= mags[k - 1] or m < mags[k + 1]:
            continue
        a, b, c = (math.log(v + 1e-12) for v in mags[k - 1:k + 2])
        shift = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0.0
        peaks.append(((k + shift) * RATE / FRAME, m))
    peaks.sort(key=lambda p: -p[1])
    return peaks[:PEAKS_PER_FRAME]


def _vector(peaks):
    total, weight = 0j, 0.0
    for freq, mag in peaks:
        cents = 1200 * math.log2(freq / 440.0)
        # karekök: tek bir baskın nota her şeyi belirlemesin;
        # yüksek tepeler daha çok üst ton içerir, biraz az sayılır
        w = math.sqrt(mag) * min(1.0, 800.0 / freq)
        total += w * cmath.exp(2j * math.pi * cents / 100)
        weight += w
    return total, weight


def _cents(vector):
    return cmath.phase(vector) * 100 / (2 * math.pi)


def estimate_samples(blocks, cancel=None, progress=None):
    """Ses bölümlerinden (RATE hızında örnek dizileri) Estimate ya da None."""
    cancel = cancel or threading.Event()
    frames = [(block, start) for block in blocks
              for start in range(0, len(block) - FRAME + 1, HOP)]
    if not frames:
        return None
    all_peaks = []
    for index, (block, start) in enumerate(frames):
        if cancel.is_set():
            raise core.Cancelled()
        all_peaks.append(frame_peaks(block[start:start + FRAME]))
        if progress:
            progress((index + 1) / len(frames))
    flat = [p for peaks in all_peaks for p in peaks]
    total, weight = _vector(flat)
    if len(flat) < MIN_PEAKS or weight == 0:
        return None
    agreement = abs(total) / weight
    cents = _cents(total)

    # zaman içinde tutarlılık: pencereleri üç dilime bölüp ayrı ayrı bak
    spread = 0.0
    third = max(1, len(all_peaks) // 3)
    for first in range(0, third * 3, third):
        part = [p for peaks in all_peaks[first:first + third] for p in peaks]
        vector, w = _vector(part)
        if w:
            diff = (_cents(vector) - cents + 50) % 100 - 50
            spread = max(spread, abs(diff))

    if agreement >= 0.65 and spread <= 6 and len(flat) >= MIN_PEAKS * 3 // 2:
        level = HIGH
    elif agreement >= 0.4 and spread <= 12:
        level = MEDIUM
    else:
        level = LOW
    return Estimate(440.0 * 2 ** (cents / 1200), cents, agreement, spread,
                    len(flat), level)


def estimate_file(tools, path, cancel=None, progress=None):
    """Dosyanın A4 tahmini; belirgin ses yoksa None."""
    cancel = cancel or threading.Event()
    info = core.probe(tools, path)
    if info.duration > 3 * SEGMENT:
        windows = [(info.duration * f, SEGMENT) for f in (0.15, 0.45, 0.75)]
    else:
        windows = [(0.0, 3 * SEGMENT)]
    blocks = []
    with tempfile.TemporaryDirectory(prefix="frekans-akort-") as folder:
        for index, (start, length) in enumerate(windows):
            raw = os.path.join(folder, "%d.f32" % index)
            core.run_ffmpeg(
                tools, ["-ss", "%.3f" % start, "-t", "%.3f" % length,
                        "-i", "file:" + path, "-map", "0:a:0", "-ac", "1",
                        "-ar", str(RATE), "-f", "f32le", "file:" + raw],
                cancel)
            data = array.array("f")
            with open(raw, "rb") as handle:
                data.frombytes(handle.read())
            blocks.append(data)
    return estimate_samples(blocks, cancel, progress)


def describe(result):
    """Kullanıcıya gösterilecek dürüst açıklama."""
    if result is None:
        return ("Akort tahmin edilemedi: kayıtta yeterince belirgin nota yok "
                "(sessizlik, gürültü, konuşma ya da çok kısa kayıt olabilir).")
    text = ("Tahmini kaynak A4: %.1f Hz (440'a göre %+.0f sent)\n"
            "Güven: %s (tepelerin uyumu %%%d, bölümler arası fark %.0f sent)"
            % (result.a4, result.cents, result.level.upper(),
               round(result.agreement * 100), result.spread))
    if result.level == LOW:
        text += ("\n\nGÜVEN DÜŞÜK: bu sayıya güvenmeyin. Emin değilseniz "
                 "440'ta bırakın.")
    elif result.level == MEDIUM:
        text += "\n\nGüven orta: kulağınızla da denetleyin."
    return text + ("\n\nTahmin yalnız ±50 sent (427,5–452,9 Hz) içindeki "
                   "sapmayı ayırt edebilir.")
