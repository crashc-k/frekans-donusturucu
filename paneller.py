"""Vuruş üreteci sekmesi ve A/B önizleme penceresi."""

import os
import queue
import random
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cekirdek as core
import kanit
import onizleme
import uretici

NO_NOISE = "Kapalı"
CUSTOM_BEAT = "Özel"


def number(text):
    return float(text.strip().replace(",", "."))


def noise_choices():
    return [NO_NOISE] + [name for name, _rms in core.NOISES.values()]


def noise_key(label):
    return next((k for k, v in core.NOISES.items() if v[0] == label), "")


class Job:
    """Tek arka plan işi: iptal edilebilir, sonucu Tk döngüsünde alınır.

    İş parçacığı Tk'ya dokunmaz; yalnız kuyruğa yazar.
    """

    def __init__(self, widget, on_progress, on_done):
        self.widget = widget
        self.on_progress = on_progress
        self.on_done = on_done       # (sonuç, hata metni, iptal mi)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.thread = None
        self.active = False

    def alive(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, work):
        """work(cancel, progress) arka planda çalışır."""
        self.cancel = cancel = threading.Event()
        self.events = events = queue.Queue()
        self.active = True

        def run():
            try:
                result = work(cancel,
                              lambda f: events.put(("progress", f)))
            except core.Cancelled:
                events.put(("done", None, "", True))
            except core.ConvertError as exc:
                events.put(("done", None, str(exc), False))
            except Exception as exc:  # beklenmeyen hata da görünmeli
                events.put(("done", None, "Beklenmeyen hata: %r" % exc,
                            False))
            else:
                events.put(("done", result, "", False))

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self._poll()

    def _poll(self):
        if not self.active:
            return
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "progress":
                self.on_progress(event[1])
            else:
                self.active = False
                self.on_done(*event[1:])
                return
        self.widget.after(100, self._poll)

    def stop(self, silent=False):
        self.cancel.set()
        if silent:  # pencere kapanıyor: sonuç artık gösterilmez
            self.active = False


class GeneratorPanel(ttk.Frame):
    """Binaural / izokronik vuruş üreteci."""

    def __init__(self, master, root, get_tools, get_tool_error):
        super().__init__(master, padding=10)
        self.root = root
        self.get_tools = get_tools
        self.get_tool_error = get_tool_error
        self.folder = None     # önizleme için geçici klasör
        self.job = Job(self, self._progress, self._done)
        self.saving = False
        self.built = False

    def build(self):
        """Sekme ilk açıldığında kurulur; pencerenin açılışını uzatmaz."""
        if not self.built:
            self.built = True
            self._build()
            self._refresh()
            # sekme zaten boyutlanmışsa <Configure> yeniden gelmez
            self._wrap(self.winfo_width())

    def _wrap(self, width):
        self.evidence.configure(wraplength=max(200, width - 24)
                                if width > 1 else 700)

    def _build(self):
        self.columnconfigure(0, weight=1)
        box = ttk.LabelFrame(self, text="Vuruş", padding=8)
        box.grid(row=0, column=0, sticky="ew")
        self.kind = tk.StringVar(value=uretici.BINAURAL)
        ttk.Radiobutton(
            box, variable=self.kind, value=uretici.BINAURAL,
            command=self._refresh,
            text="Binaural (kulaklıkla: her kulağa ayrı frekans)").grid(
                row=0, column=0, columnspan=4, sticky="w")
        ttk.Radiobutton(
            box, variable=self.kind, value=uretici.ISOCHRONIC,
            command=self._refresh,
            text="İzokronik (tek ton, vuruş hızında aç-kapa)").grid(
                row=1, column=0, columnspan=4, sticky="w")

        ttk.Label(box, text="Hazır ayar:").grid(row=2, column=0, sticky="w",
                                                pady=(6, 0))
        self.presets = {"%s (%g Hz)" % (n, hz): hz for n, hz in uretici.BEATS}
        self.preset = tk.StringVar(value="Alfa (10 Hz)")
        combo = ttk.Combobox(box, textvariable=self.preset, state="readonly",
                             width=16,
                             values=list(self.presets) + [CUSTOM_BEAT])
        combo.grid(row=2, column=1, sticky="w", padx=4, pady=(6, 0))
        combo.bind("<<ComboboxSelected>>", lambda e: self._choose_preset())

        self.carrier = tk.StringVar(value="200")
        self.beat = tk.StringVar(value="10")
        self.minutes = tk.StringVar(value="10")
        self.level = tk.StringVar(value="%g" % uretici.DEFAULT_LEVEL_DB)
        for row, col, label, var in (
                (3, 0, "Taşıyıcı (Hz):", self.carrier),
                (3, 2, "Vuruş (Hz):", self.beat),
                (4, 0, "Süre (dakika):", self.minutes),
                (4, 2, "Ses seviyesi (dB, -60…-6):", self.level)):
            ttk.Label(box, text=label).grid(row=row, column=col, sticky="w",
                                            padx=(0, 4), pady=(6, 0))
            ttk.Entry(box, textvariable=var, width=8).grid(
                row=row, column=col + 1, sticky="w", padx=4, pady=(6, 0))
        self.ears = ttk.Label(box, foreground="#0a5a9c")
        self.ears.grid(row=5, column=0, columnspan=4, sticky="w", pady=(6, 0))

        extra = ttk.LabelFrame(self, text="Eşlik ve dosya", padding=8)
        extra.grid(row=1, column=0, sticky="ew", pady=8)
        ttk.Label(extra, text="Arka plan sesi:").grid(row=0, column=0,
                                                      sticky="w")
        self.noise = tk.StringVar(value=NO_NOISE)
        ttk.Combobox(extra, textvariable=self.noise, state="readonly",
                     width=20, values=noise_choices()).grid(
                         row=0, column=1, sticky="w", padx=4)
        ttk.Label(extra, text="Seviye (dB, -50…-12):").grid(row=0, column=2,
                                                            sticky="w")
        self.noise_db = tk.StringVar(value="-36")
        ttk.Entry(extra, textvariable=self.noise_db, width=6).grid(
            row=0, column=3, sticky="w", padx=4)
        ttk.Label(extra, text="Yumuşak giriş/çıkış (sn):").grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        self.fade = tk.StringVar(value="0")
        ttk.Entry(extra, textvariable=self.fade, width=6).grid(
            row=1, column=1, sticky="w", padx=4, pady=(6, 0))
        ttk.Label(extra, text="0 = kapalı").grid(row=1, column=2, sticky="w",
                                                 pady=(6, 0))
        ttk.Label(extra, text="Biçim:").grid(row=2, column=0, sticky="w",
                                             pady=(6, 0))
        self.formats = {v[0]: k for k, v in core.FORMATS.items()}
        self.format = tk.StringVar(value=core.FORMATS["flac"][0])
        ttk.Combobox(extra, textvariable=self.format, state="readonly",
                     width=34, values=list(self.formats)).grid(
                         row=2, column=1, columnspan=3, sticky="w", padx=4,
                         pady=(6, 0))

        ttk.Label(self, foreground="#b00020",
                  text="Araç kullanırken dinlemeyin.").grid(
                      row=2, column=0, sticky="w")
        self.evidence = ttk.Label(self, foreground="#555555", justify="left")
        self.evidence.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        self.bind("<Configure>", lambda e: self._wrap(e.width))

        action = ttk.Frame(self)
        action.grid(row=4, column=0, sticky="ew", pady=8)
        action.columnconfigure(4, weight=1)
        self.preview_button = ttk.Button(action, text="Önizle (30 sn)",
                                         command=self.preview)
        self.preview_button.grid(row=0, column=0)
        ttk.Button(action, text="Durdur", command=self.stop_sound).grid(
            row=0, column=1, padx=6)
        self.save_button = ttk.Button(action, text="Kaydet…",
                                      command=self.save)
        self.save_button.grid(row=0, column=2)
        self.cancel_button = ttk.Button(action, text="İptal",
                                        command=self.job.stop,
                                        state="disabled")
        self.cancel_button.grid(row=0, column=3, padx=6)
        self.progress = ttk.Progressbar(action, maximum=100)
        self.progress.grid(row=0, column=4, sticky="ew")
        self.status = ttk.Label(self, justify="left")
        self.status.grid(row=5, column=0, sticky="w")

        for var in (self.carrier, self.beat):
            var.trace_add("write", lambda *a: self._refresh())

    def _choose_preset(self):
        if self.preset.get() in self.presets:
            self.beat.set("%g" % self.presets[self.preset.get()])

    def _refresh(self):
        try:
            carrier, beat = number(self.carrier.get()), number(self.beat.get())
        except ValueError:
            self.ears.configure(text="Frekans alanlarına sayı yazın.")
            self.evidence.configure(text="")
            return
        # elle değiştirilen vuruş "Özel" görünsün
        match = [k for k, v in self.presets.items() if v == beat]
        self.preset.set(match[0] if match else CUSTOM_BEAT)
        iso = self.kind.get() == uretici.ISOCHRONIC
        if iso:
            text = "%g Hz ton, saniyede %g kez açılıp kapanır." % (carrier,
                                                                   beat)
        else:
            left, right = uretici.channels_hz(
                uretici.Session(carrier=carrier, beat=beat))
            text = ("Sol kulak %g Hz · sağ kulak %g Hz · fark %g Hz"
                    % (left, right, beat))
        self.ears.configure(text=text)
        self.evidence.configure(text=kanit.beat_text(beat, iso))

    def session(self):
        try:
            noise = noise_key(self.noise.get())
            session = uretici.Session(
                kind=self.kind.get(), carrier=number(self.carrier.get()),
                beat=number(self.beat.get()),
                minutes=number(self.minutes.get()),
                level_db=number(self.level.get()), noise=noise,
                noise_db=number(self.noise_db.get()) if noise else -30.0,
                fade=number(self.fade.get() or "0"),
                fmt=self.formats[self.format.get()])
        except ValueError:
            raise core.ConvertError("Üreteç alanlarına sayı yazın.")
        uretici.check(session)
        return session

    def _ready(self):
        """(araçlar, seans) ya da None; neden olmadığını söyler."""
        if self.job.active:
            return None
        tools = self.get_tools()
        if not tools:
            self._fail(self.get_tool_error()
                       or "ffmpeg hazırlanıyor; birazdan yeniden deneyin.")
            return None
        try:
            return tools, self.session()
        except core.ConvertError as exc:
            self._fail(str(exc))
            return None

    def _fail(self, text):
        self.status.configure(text=text, foreground="#b00020")
        messagebox.showerror("Vuruş üreteci", text, parent=self.root)

    def preview(self):
        ready = self._ready()
        if not ready:
            return
        tools, session = ready
        self.stop_sound()
        if not self.folder:
            self.folder = tempfile.TemporaryDirectory(
                prefix="frekans-onizleme-", ignore_cleanup_errors=True)
        folder = self.folder.name
        for name in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
        session.fmt = "wav"

        def work(cancel, progress):
            path, seconds, notes = uretici.generate(
                tools, session, folder, cancel, progress, onizleme.LENGTH,
                "onizleme")
            playable = os.path.join(folder, "cal.wav")  # 16 bit: winsound
            core.run_ffmpeg(tools, ["-y", "-i", "file:" + path, "-c:a",
                                    "pcm_s16le", "file:" + playable], cancel)
            return playable, seconds, notes

        self._begin(work, saving=False)

    def save(self):
        ready = self._ready()
        if not ready:
            return
        tools, session = ready
        folder = filedialog.askdirectory(parent=self.root, mustexist=True,
                                         title="Nereye kaydedilsin?")
        if not folder:
            return
        folder = os.path.abspath(folder)

        def work(cancel, progress):
            return uretici.generate(tools, session, folder, cancel, progress)

        self._begin(work, saving=True)

    def _begin(self, work, saving):
        self.saving = saving
        self.progress["value"] = 0
        self.status.configure(foreground="",
                              text="Kaydediliyor…" if saving
                              else "Önizleme hazırlanıyor…")
        for widget in (self.preview_button, self.save_button):
            widget.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.job.start(work)

    def _progress(self, fraction):
        self.progress["value"] = fraction * 100

    def _done(self, result, error, cancelled):
        for widget in (self.preview_button, self.save_button):
            widget.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        saving, self.saving = self.saving, False
        if cancelled:
            self.status.configure(text="İptal edildi.")
            self.progress["value"] = 0
        elif error:
            self._fail(error)
        elif saving:
            path, _seconds, notes = result
            self.status.configure(
                text="\n".join(["Kaydedildi: " + os.path.basename(path)]
                               + notes))
        else:
            path, seconds, notes = result
            try:
                onizleme.play(path)
            except core.ConvertError as exc:
                self._fail(str(exc))
            else:
                self.status.configure(
                    text="\n".join(["Çalıyor (%.0f sn)." % seconds] + notes))

    def stop_sound(self):
        onizleme.stop()

    def busy(self):
        return self.job.alive()

    def shutdown(self):
        self.job.stop(silent=True)
        self.stop_sound()

    def dispose(self):
        """İş bittikten sonra geçici dosyaları sil."""
        if self.folder:
            self.stop_sound()
            self.folder.cleanup()
            self.folder = None


class PreviewWindow:
    """Seçili dosyanın 30 saniyesini A/B (isteğe bağlı kör) dinletir."""

    def __init__(self, root, tools, path, duration, get_settings):
        self.root = root
        self.tools = tools
        self.path = path
        self.get_settings = get_settings
        self.clips = None
        self.x = None          # kör testte X'in gerçek kimliği: 0=A, 1=B
        self.right = self.total = 0
        self.closed = False
        # silinemeyen geçici dosya (ör. hâlâ çalıyor) hata penceresi açmasın
        self.folder = tempfile.TemporaryDirectory(
            prefix="frekans-onizleme-", ignore_cleanup_errors=True)

        top = self.top = tk.Toplevel(root)
        top.title("Önizleme: " + os.path.basename(path))
        top.resizable(False, False)
        top.transient(root)
        frame = ttk.Frame(top, padding=12)
        frame.pack(fill="both", expand=True)
        # kök pencereden zamanlanır: kapatılan pencerede bekleyen çağrı kalmasın
        self.job = Job(root, lambda f: None, self._done)

        row = ttk.Frame(frame)
        row.pack(anchor="w")
        ttk.Label(row, text="Başlangıç (sn):").pack(side="left")
        self.start = tk.StringVar(value=str(
            onizleme.default_start(duration)))
        ttk.Entry(row, textvariable=self.start, width=8).pack(side="left",
                                                              padx=4)
        self.prepare_button = ttk.Button(row, text="Hazırla",
                                         command=self.prepare)
        self.prepare_button.pack(side="left", padx=4)

        self.blind = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frame, variable=self.blind, command=self._invalidate,
            text="Kör test (X hangisi?): yalnız perde farkı; ek ses ve "
                 "efektler kapalı, seviye eşit").pack(anchor="w", pady=(8, 0))

        play = ttk.Frame(frame)
        play.pack(anchor="w", pady=(10, 0))
        self.a_button = ttk.Button(play, text="A: Orijinal",
                                   command=lambda: self.play(0))
        self.b_button = ttk.Button(play, text="B: Çevrilmiş",
                                   command=lambda: self.play(1))
        self.a_button.pack(side="left")
        self.b_button.pack(side="left", padx=6)
        ttk.Button(play, text="Durdur", command=onizleme.stop).pack(
            side="left")

        guess = ttk.Frame(frame)
        guess.pack(anchor="w", pady=(10, 0))
        self.x_button = ttk.Button(guess, text="X'i çal",
                                   command=lambda: self.play(self.x))
        self.x_button.pack(side="left")
        self.guess_a = ttk.Button(guess, text="X = A",
                                  command=lambda: self.guess(0))
        self.guess_a.pack(side="left", padx=6)
        self.guess_b = ttk.Button(guess, text="X = B",
                                  command=lambda: self.guess(1))
        self.guess_b.pack(side="left")

        self.status = ttk.Label(frame, wraplength=460, justify="left",
                                text="“Hazırla”ya basın.")
        self.status.pack(anchor="w", pady=(10, 0))
        self._buttons()
        top.protocol("WM_DELETE_WINDOW", self.close)

    def _buttons(self):
        ready = self.clips is not None
        for button in (self.a_button, self.b_button):
            button.configure(state="normal" if ready else "disabled")
        for button in (self.x_button, self.guess_a, self.guess_b):
            button.configure(state="normal" if ready and self.x is not None
                             else "disabled")
        self.prepare_button.configure(
            state="disabled" if self.job.active else "normal")

    def _invalidate(self):
        onizleme.stop()
        self.job.stop(silent=True)
        self.clips = self.x = None
        self.right = self.total = 0
        self.status.configure(text="“Hazırla”ya basın.", foreground="")
        self._buttons()

    def prepare(self):
        if self.job.alive():
            return
        try:
            settings = self.get_settings()
            start = number(self.start.get())
        except core.ConvertError as exc:
            self.status.configure(text=str(exc), foreground="#b00020")
            return
        except ValueError:
            self.status.configure(text="Başlangıca sayı yazın.",
                                  foreground="#b00020")
            return
        self._invalidate()
        folder = self.folder.name
        blind = self.blind.get()
        tools, path = self.tools, self.path

        def work(cancel, _progress):
            return onizleme.make(tools, path, settings, start, folder, blind,
                                 cancel)

        self.status.configure(text="Hazırlanıyor…")
        self.job.start(work)
        self._buttons()

    def _done(self, result, error, cancelled):
        if error:
            self.status.configure(text=error, foreground="#b00020")
        elif not cancelled:
            self.clips = result
            if self.blind.get():
                self.x = random.randrange(2)
                text = ("A ve B'yi dinleyin, sonra X'i çalıp hangisi olduğunu "
                        "seçin. Şansla doğru bilme olasılığı her denemede "
                        "%50'dir.")
            else:
                text = "Hazır. A: orijinal, B: ekrandaki ayarlarla."
                if self.get_settings_loudness():
                    text += (" Ses eşitleme yalnız bu kesite göre yapıldı; "
                             "tüm dosyada biraz farklı olabilir.")
            self.status.configure(foreground="",
                                  text="\n".join([text] + result.notes))
        self._buttons()

    def get_settings_loudness(self):
        try:
            return self.get_settings().loudness is not None
        except core.ConvertError:
            return False

    def play(self, which):
        if self.clips is None or which is None:
            return
        onizleme.stop()
        try:
            onizleme.play((self.clips.original,
                           self.clips.converted)[which])
        except core.ConvertError as exc:
            self.status.configure(text=str(exc), foreground="#b00020")

    def guess(self, which):
        if self.x is None:
            return
        onizleme.stop()
        correct = which == self.x
        self.right += correct
        self.total += 1
        self.status.configure(foreground="", text=(
            "%s X, %s idi. Skor: %d/%d. Yeni X hazır."
            % ("Doğru!" if correct else "Yanlış.", "AB"[self.x], self.right,
               self.total)))
        self.x = random.randrange(2)

    def busy(self):
        return self.job.alive()

    def close(self):
        if self.closed:
            return
        self.closed = True
        onizleme.stop()
        self.job.stop(silent=True)
        self.top.destroy()
        self._cleanup()

    def _cleanup(self):
        if self.job.alive():   # ffmpeg kapanınca sil
            self.root.after(100, self._cleanup)
            return
        onizleme.stop()
        if self.folder:
            self.folder.cleanup()
            self.folder = None
