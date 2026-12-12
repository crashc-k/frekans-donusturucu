"""Frekans Dönüştürücü arayüzü (tkinter)."""

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cekirdek as core
import kanit
import paneller
import surukle

CUSTOM = "Özel değer"
FILE_TYPES = [
    ("Ses ve video", " ".join("*" + e for e in surukle.MEDIA_EXTENSIONS)),
    ("Tüm dosyalar", "*.*"),
]


def clock(seconds):
    if seconds <= 0:
        return "?"
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%d:%02d" % (minutes, secs)


number = paneller.number


class App:
    def __init__(self, root):
        self.root = root
        self.tools = None
        self.tool_error = ""
        self.files = {}        # satır kimliği -> {"path", "info"}
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.closing = False
        self.stop_scan = threading.Event()
        self.preview = None            # açık önizleme penceresi
        self.detecting = None          # akort algılama iş parçacığı
        self.detect_cancel = threading.Event()
        self._build()
        self.start_button.configure(state="disabled")  # ffmpeg hazır olunca
        self._refresh()
        self.remove_drop = None
        try:
            self.remove_drop = surukle.install(
                root,
                lambda paths: self.events.put(("drop", paths)),
                lambda text: self.events.put(("droperror", text)))
        except Exception as exc:  # uygulama sürükle-bırak olmadan da çalışır
            self.log("Sürükle-bırak kullanılamıyor: %s" % exc)
        else:
            self.status.configure(
                text="Dosya ekleyin ya da pencereye sürükleyip bırakın.")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._poll)
        # ffmpeg yoklaması pencere açılışını bekletmesin
        threading.Thread(target=self._load_tools, daemon=True).start()

    def _load_tools(self):
        try:
            self.events.put(("tools", core.Tools(), ""))
        except core.ConvertError as exc:
            self.events.put(("tools", None, str(exc)))
        except Exception as exc:  # sessizce "hazırlanıyor"da kalmasın
            self.events.put(("tools", None,
                             "ffmpeg denetlenemedi: %r" % exc))

    def _tools_ready(self, tools, error):
        self.tools, self.tool_error = tools, error
        self.start_button.configure(state="normal")
        waiting = [(row, item["path"]) for row, item in self.files.items()
                   if item["info"] is None]
        if tools:
            self._start_probe(waiting)
            return
        for row, _path in waiting:
            self.tree.set(row, "state", "ffmpeg yok")
        self.log("HATA: " + error)
        messagebox.showerror("ffmpeg gerekli", error, parent=self.root)

    def _start_probe(self, rows):
        if rows:
            threading.Thread(target=self._probe_all, args=(rows,),
                             daemon=True).start()

    # -- yerleşim ---------------------------------------------------------
    def _build(self):
        root = self.root
        root.title("Frekans Dönüştürücü")
        scale = root.winfo_fpixels("1i") / 96.0
        width = min(int(820 * scale), root.winfo_screenwidth() - 40)
        height = min(int(720 * scale), root.winfo_screenheight() - 80)
        root.geometry("%dx%d" % (width, height))
        root.minsize(min(int(700 * scale), width), min(int(600 * scale), height))
        ttk.Style().configure("Treeview", rowheight=int(22 * scale))

        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True)
        main = self.main_tab = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(main, text="Dönüştürücü")
        self.generator = paneller.GeneratorPanel(
            self.tabs, root, lambda: self.tools, lambda: self.tool_error)
        self.tabs.add(self.generator, text="Vuruş üreteci")
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=3)
        main.rowconfigure(7, weight=1)

        bar = ttk.Frame(main)
        bar.grid(row=0, column=0, sticky="ew")
        self.add_button = ttk.Button(bar, text="Dosya ekle…",
                                     command=self.add_files)
        self.add_button.pack(side="left")
        self.remove_button = ttk.Button(bar, text="Seçileni çıkar",
                                        command=self.remove_selected)
        self.remove_button.pack(side="left", padx=6)
        self.clear_button = ttk.Button(bar, text="Listeyi temizle",
                                       command=self.clear_files)
        self.clear_button.pack(side="left")
        self.preview_button = ttk.Button(bar, text="Önizle (A/B)…",
                                         command=self.open_preview)
        self.preview_button.pack(side="right")

        table = ttk.Frame(main)
        table.grid(row=1, column=0, sticky="nsew", pady=(6, 8))
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=("old", "new", "state"),
                                 height=5)
        self.tree.heading("#0", text="Dosya")
        self.tree.heading("old", text="Süre")
        self.tree.heading("new", text="Yeni süre")
        self.tree.heading("state", text="Durum")
        self.tree.column("#0", width=int(360 * scale))
        for name, w in (("old", 70), ("new", 80), ("state", 130)):
            self.tree.column(name, width=int(w * scale), stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)

        tune_box = ttk.LabelFrame(main, text="Frekans", padding=8)
        tune_box.grid(row=2, column=0, sticky="ew")
        tune_box.columnconfigure(6, weight=1)
        ttk.Label(tune_box, text="Hazır ayar:").grid(row=0, column=0)
        self.preset = tk.StringVar(value="432 Hz")
        self.preset_box = ttk.Combobox(
            tune_box, textvariable=self.preset, state="readonly", width=12,
            values=["%d Hz" % p for p in core.PRESETS] + [CUSTOM])
        self.preset_box.grid(row=0, column=1, padx=(4, 12))
        ttk.Label(tune_box, text="Özel (Hz):").grid(row=0, column=2)
        self.custom = tk.StringVar(value="440")
        self.custom_entry = ttk.Entry(tune_box, textvariable=self.custom,
                                      width=9, state="disabled")
        self.custom_entry.grid(row=0, column=3, padx=(4, 12))
        ttk.Label(tune_box, text="Kaynak A4 (Hz):").grid(row=0, column=4)
        self.a4 = tk.StringVar(value="440")
        self.a4_entry = ttk.Entry(tune_box, textvariable=self.a4, width=7)
        self.a4_entry.grid(row=0, column=5, padx=4)
        self.detect_button = ttk.Button(tune_box, text="Akordu algıla",
                                        command=self.detect)
        self.detect_button.grid(row=0, column=6, sticky="w")
        self.info = ttk.Label(tune_box, foreground="#0a5a9c")
        self.info.grid(row=1, column=0, columnspan=7, sticky="w", pady=(6, 0))
        self.evidence = ttk.Label(tune_box, foreground="#555555",
                                  justify="left")
        self.evidence.grid(row=3, column=0, columnspan=7, sticky="w",
                           pady=(6, 0))
        tune_box.bind("<Configure>", lambda e: self.evidence.configure(
            wraplength=max(200, e.width - 24)))

        self.tone = tk.BooleanVar(value=False)
        self.tone_db = tk.StringVar(value="-40")
        tone_row = ttk.Frame(tune_box)
        tone_row.grid(row=2, column=0, columnspan=7, sticky="w", pady=(6, 0))
        self.tone_check = ttk.Checkbutton(
            tone_row, variable=self.tone, command=self._refresh,
            text="Hedef frekansta çok kısık sinüs tonu karıştır")
        self.tone_check.pack(side="left")
        ttk.Label(tone_row, text="   Seviye (dB, -60…-20):").pack(side="left")
        self.tone_spin = ttk.Spinbox(tone_row, from_=-60, to=-20, increment=2,
                                     textvariable=self.tone_db, width=5)
        self.tone_spin.pack(side="left", padx=4)

        options = self.options = ttk.Notebook(main)
        options.grid(row=3, column=0, sticky="ew", pady=8)
        mode_box = ttk.Frame(options, padding=8)
        options.add(mode_box, text="Yöntem")
        effects = self.effects_tab = ttk.Frame(options, padding=8)
        options.add(effects, text="Efektler (kapalı)")
        self._build_effects(effects)
        self.mode = tk.StringVar(value=core.MODE_CLEAN)
        self.mode_clean = ttk.Radiobutton(
            mode_box, variable=self.mode, value=core.MODE_CLEAN,
            command=self._refresh,
            text="En temiz (önerilen): perde ve hız birlikte değişir, süre "
                 "oran kadar uzar ya da kısalır")
        self.mode_clean.pack(anchor="w")
        self.mode_keep = ttk.Radiobutton(
            mode_box, variable=self.mode, value=core.MODE_KEEP,
            command=self._refresh,
            text="Süre aynı kalsın: yalnız perde değişir (çok hafif doku "
                 "kaybı olabilir)")
        self.mode_keep.pack(anchor="w")

        out_box = ttk.LabelFrame(main, text="Çıktı", padding=8)
        out_box.grid(row=4, column=0, sticky="ew")
        out_box.columnconfigure(1, weight=1)
        ttk.Label(out_box, text="Biçim:").grid(row=0, column=0, sticky="w")
        self.format_labels = {v[0]: k for k, v in core.FORMATS.items()}
        self.format = tk.StringVar(value=core.FORMATS["flac"][0])
        self.format_box = ttk.Combobox(
            out_box, textvariable=self.format, state="readonly", width=34,
            values=list(self.format_labels))
        self.format_box.grid(row=0, column=1, sticky="w", padx=4)
        self.keep_tags = tk.BooleanVar(value=True)
        self.tags_check = ttk.Checkbutton(
            out_box, variable=self.keep_tags,
            text="Şarkı etiketlerini koru")
        self.tags_check.grid(row=0, column=2, columnspan=2, sticky="e")
        ttk.Label(out_box, text="Klasör:").grid(row=1, column=0, sticky="w",
                                                pady=(6, 0))
        self.out_dir = ""
        self.out_text = tk.StringVar(value="Kaynak dosyanın yanı")
        ttk.Entry(out_box, textvariable=self.out_text, state="readonly").grid(
            row=1, column=1, sticky="ew", padx=4, pady=(6, 0))
        self.dir_button = ttk.Button(out_box, text="Seç…",
                                     command=self.choose_dir)
        self.dir_button.grid(row=1, column=2, pady=(6, 0))
        self.dir_reset = ttk.Button(out_box, text="Kaynağın yanı",
                                    command=self.reset_dir)
        self.dir_reset.grid(row=1, column=3, padx=(4, 0), pady=(6, 0))

        action = ttk.Frame(main)
        action.grid(row=5, column=0, sticky="ew", pady=8)
        action.columnconfigure(2, weight=1)
        self.start_button = ttk.Button(action, text="Dönüştür",
                                       command=self.start)
        self.start_button.grid(row=0, column=0)
        self.cancel_button = ttk.Button(action, text="İptal",
                                        command=self.stop, state="disabled")
        self.cancel_button.grid(row=0, column=1, padx=6)
        self.progress = ttk.Progressbar(action, maximum=100)
        self.progress.grid(row=0, column=2, sticky="ew")

        self.status = ttk.Label(main, text="Dosya ekleyin.")
        self.status.grid(row=6, column=0, sticky="w")

        log_frame = ttk.Frame(main)
        log_frame.grid(row=7, column=0, sticky="nsew", pady=(4, 0))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_box = tk.Text(log_frame, height=4, wrap="word",
                               state="disabled", font="TkDefaultFont")
        self.log_box.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(log_frame, command=self.log_box.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_box.configure(yscrollcommand=log_scroll.set)

        self.preset_box.bind("<<ComboboxSelected>>", lambda e: self._refresh())
        for var in (self.custom, self.a4):
            var.trace_add("write", lambda *a: self._refresh())

    def _tab_changed(self, _event):
        if self.tabs.select() == str(self.generator):
            self.generator.build()

    def _build_effects(self, box):
        self.fade_on = tk.BooleanVar(value=False)
        self.fade = tk.StringVar(value="3")
        self.noise = tk.StringVar(value=paneller.NO_NOISE)
        self.noise_db = tk.StringVar(value="-36")
        self.loud_on = tk.BooleanVar(value=False)
        self.loud = tk.StringVar(value="-16")

        self.fade_check = ttk.Checkbutton(
            box, variable=self.fade_on, command=self._refresh,
            text="Yumuşak giriş/çıkış")
        self.fade_check.grid(row=0, column=0, sticky="w")
        ttk.Label(box, text="Süre (sn):").grid(row=0, column=2, sticky="e")
        self.fade_entry = ttk.Entry(box, textvariable=self.fade, width=6)
        self.fade_entry.grid(row=0, column=3, sticky="w", padx=4)

        ttk.Label(box, text="Arka plan sesi:").grid(row=1, column=0,
                                                    sticky="w", pady=4)
        self.noise_box = ttk.Combobox(
            box, textvariable=self.noise, state="readonly", width=20,
            values=paneller.noise_choices())
        self.noise_box.grid(row=1, column=1, sticky="w", padx=4)
        ttk.Label(box, text="Seviye (dB, -50…-12):").grid(row=1, column=2,
                                                          sticky="e")
        self.noise_entry = ttk.Entry(box, textvariable=self.noise_db, width=6)
        self.noise_entry.grid(row=1, column=3, sticky="w", padx=4)

        self.loud_check = ttk.Checkbutton(
            box, variable=self.loud_on, command=self._refresh,
            text="Ses seviyesini eşitle")
        self.loud_check.grid(row=2, column=0, sticky="w")
        ttk.Label(box, text="Hedef (LUFS, -30…-10):").grid(row=2, column=2,
                                                           sticky="e")
        self.loud_entry = ttk.Entry(box, textvariable=self.loud, width=6)
        self.loud_entry.grid(row=2, column=3, sticky="w", padx=4)

        self.noise_box.bind("<<ComboboxSelected>>",
                            lambda e: self._refresh())
        for var in (self.fade, self.noise_db, self.loud):
            var.trace_add("write", lambda *a: self._refresh())

    def _effects(self):
        """Açık efektlerin ayarları; kapalılar okunmaz."""
        noise = paneller.noise_key(self.noise.get())
        try:
            values = dict(
                fade=number(self.fade.get()) if self.fade_on.get() else 0.0,
                noise=noise,
                noise_db=number(self.noise_db.get()) if noise else -30.0,
                loudness=number(self.loud.get()) if self.loud_on.get()
                else None)
        except ValueError:
            raise core.ConvertError("Efekt alanlarına sayı yazın.")
        core.check_effects(core.Settings(**values))
        return values

    # -- durum ------------------------------------------------------------
    def settings(self):
        """Ekrandaki değerlerden ayar; geçersizse ConvertError."""
        try:
            if self.preset.get() == CUSTOM:
                target = number(self.custom.get())
            else:
                target = float(self.preset.get().split()[0])
            source_a4 = number(self.a4.get())
        except ValueError:
            raise core.ConvertError("Frekans alanlarına sayı yazın.")
        tone_db = -40.0
        if self.tone.get():
            try:
                tone_db = number(self.tone_db.get())
            except ValueError:
                raise core.ConvertError("Ton seviyesine sayı yazın.")
            if not -60 <= tone_db <= -20:
                raise core.ConvertError("Ton seviyesi -60 ile -20 dB arası.")
        core.tuning(target, source_a4)
        effects = self._effects()
        return core.Settings(
            **effects,
            target_hz=target, source_a4=source_a4, mode=self.mode.get(),
            fmt=self.format_labels[self.format.get()], out_dir=self.out_dir,
            tone=self.tone.get(), tone_db=tone_db,
            keep_tags=self.keep_tags.get())

    def _refresh(self):
        custom = self.preset.get() == CUSTOM
        busy = self.worker is not None
        self.custom_entry.configure(
            state="normal" if custom and not busy else "disabled")
        # kapalı bir sekmede unutulan efekt sessizce uygulanmasın
        on = (self.fade_on.get() or self.loud_on.get()
              or self.noise.get() != paneller.NO_NOISE)
        self.options.tab(self.effects_tab,
                         text="Efektler (%s)" % ("AÇIK" if on else "kapalı"))
        try:
            settings = self.settings()
        except core.ConvertError as exc:
            self.info.configure(text=str(exc), foreground="#b00020")
            self.evidence.configure(text="")
            for row in self.files:
                self.tree.set(row, "new", "?")
            return
        t = core.tuning(settings.target_hz, settings.source_a4)
        if settings.mode == core.MODE_CLEAN:
            change = (1 / t.ratio - 1) * 100
            length = "süre %%%.2f %s" % (abs(change),
                                        "uzar" if change >= 0 else "kısalır")
        else:
            length = "süre değişmez"
        self.info.configure(
            foreground="#0a5a9c",
            text="%g Hz → %s notasına gelir · karşılık gelen A4 = %.2f Hz · "
                 "perde %+.1f sent · %s"
                 % (t.target_hz, t.note, t.a4, t.cents, length))
        self.evidence.configure(text=kanit.target_text(settings.target_hz))
        for row in self.files:
            self._show_new(row, t, settings.mode)

    def _show_new(self, row, tune, mode):
        info = self.files[row]["info"]
        if info:
            self.tree.set(row, "new", clock(core.new_duration(
                info.duration, info.sample_rate, tune.ratio, mode)))

    def _busy(self, busy):
        normal = "disabled" if busy else "normal"
        for widget in (self.add_button, self.remove_button, self.clear_button,
                       self.a4_entry, self.tone_check, self.tone_spin,
                       self.mode_clean, self.mode_keep, self.tags_check,
                       self.dir_button, self.dir_reset, self.start_button,
                       self.fade_check, self.fade_entry, self.noise_entry,
                       self.loud_check, self.loud_entry):
            widget.configure(state=normal)
        self.detect_button.configure(
            state="disabled" if busy or self.detecting else "normal")
        for combo in (self.preset_box, self.format_box, self.noise_box):
            combo.configure(state="disabled" if busy else "readonly")
        self.cancel_button.configure(state="normal" if busy else "disabled")
        self._refresh()

    def log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # -- dosyalar ---------------------------------------------------------
    def add_files(self):
        paths = filedialog.askopenfilenames(
            parent=self.root, title="Ses ya da video seçin",
            filetypes=FILE_TYPES)
        self.add_paths(self.root.tk.splitlist(paths))

    def add_paths(self, paths):
        known = {os.path.normcase(i["path"]) for i in self.files.values()}
        new = []
        for path in paths:
            path = os.path.abspath(path)
            if os.path.normcase(path) in known:
                continue
            known.add(os.path.normcase(path))
            row = self.tree.insert("", "end", text=os.path.basename(path),
                                   values=("…", "…", "okunuyor"))
            self.files[row] = {"path": path, "info": None}
            new.append((row, path))
        if self.tools:
            self._start_probe(new)
        elif self.tool_error:
            for row, _path in new:
                self.tree.set(row, "state", "ffmpeg yok")
        # ikisi de yoksa ffmpeg yoklaması sürüyor; _tools_ready okuyacak
        self.status.configure(text="%d dosya listede." % len(self.files))
        return len(new)

    # -- sürükle-bırak ----------------------------------------------------
    def _refuse_drop(self):
        text = ("Dönüştürme sürerken dosya eklenemez; bitince yeniden "
                "bırakın.")
        self.status.configure(text=text)
        self.log(text)

    def _collect(self, paths):  # büyük klasör pencereyi dondurmasın
        try:
            result = surukle.collect(paths, cancel=self.stop_scan)
        except Exception as exc:
            self.events.put(("droperror",
                             "Bırakılanlar okunamadı: %r" % exc))
        else:
            self.events.put(("dropped", *result))

    def _dropped(self, found, skipped, problems):
        added = self.add_paths(found)
        parts = ["%d dosya eklendi" % added]
        if len(found) > added:
            parts.append("%d zaten listedeydi" % (len(found) - added))
        if skipped:
            names = [os.path.basename(p) for p in skipped]
            shown = ", ".join(names[:3]) + ("…" if len(names) > 3 else "")
            parts.append("%d desteklenmeyen atlandı: %s" % (len(names), shown))
            self.log("Desteklenmediği için eklenmedi: "
                     + ", ".join(names[:30])
                     + (" (+%d)" % (len(names) - 30) if len(names) > 30
                        else ""))
        for problem in problems[:10]:
            self.log(problem)
        if problems:
            parts.append(problems[-1])
        self.status.configure(text="; ".join(parts))

    def _probe_all(self, rows):
        for row, path in rows:
            try:
                self.events.put(("info", row, core.probe(self.tools, path)))
            except Exception as exc:  # satıra hata olarak yazılır
                self.events.put(("badfile", row, str(exc)))

    def remove_selected(self):
        for row in self.tree.selection():
            self.files.pop(row, None)
            self.tree.delete(row)
        self.status.configure(text="%d dosya listede." % len(self.files))

    def clear_files(self):
        self.tree.delete(*self.tree.get_children())
        self.files.clear()
        self.progress["value"] = 0
        self.status.configure(text="Dosya ekleyin.")

    def choose_dir(self):
        folder = filedialog.askdirectory(parent=self.root, mustexist=True,
                                         title="Çıktı klasörü")
        if folder:
            self.out_dir = os.path.abspath(folder)
            self.out_text.set(self.out_dir)

    def reset_dir(self):
        self.out_dir = ""
        self.out_text.set("Kaynak dosyanın yanı")

    # -- önizleme ve akort algılama ---------------------------------------
    def _selected(self):
        """Seçili (yoksa ilk) dosyanın satırı; neden olmadığını söyler."""
        if not self.tools:
            messagebox.showinfo(
                "ffmpeg", self.tool_error or "ffmpeg hazırlanıyor; birazdan "
                "yeniden deneyin.", parent=self.root)
            return None
        rows = self.tree.selection() or self.tree.get_children()
        if not rows:
            messagebox.showinfo("Dosya yok", "Önce dosya ekleyin.",
                                parent=self.root)
            return None
        if self.files[rows[0]]["info"] is None:
            messagebox.showinfo(
                "Dosya hazır değil",
                "Bu dosya henüz okunmadı ya da okunamadı.", parent=self.root)
            return None
        return rows[0]

    def open_preview(self):
        row = self._selected()
        if row is None:
            return
        if self.preview:
            self.preview.close()
        item = self.files[row]
        try:
            self.preview = paneller.PreviewWindow(
                self.root, self.tools, item["path"], item["info"].duration,
                self.settings)
        except (OSError, tk.TclError) as exc:
            messagebox.showerror("Önizleme açılamadı", str(exc),
                                 parent=self.root)

    def detect(self):
        if self.detecting or self.worker:
            return
        row = self._selected()
        if row is None:
            return
        path = self.files[row]["path"]
        self.detect_cancel.clear()
        self.detecting = threading.Thread(target=self._detect_work,
                                          args=(path,), daemon=True)
        self.detect_button.configure(state="disabled")
        self.status.configure(text="Akort algılanıyor: %s…"
                              % os.path.basename(path))
        self.detecting.start()

    def _detect_work(self, path):
        import algila  # yalnız gerektiğinde: açılışı yavaşlatmasın
        try:
            result = algila.estimate_file(self.tools, path,
                                          self.detect_cancel)
            self.events.put(("tuned", path, result, algila.describe(result)))
        except core.Cancelled:
            self.events.put(("tuned", path, None, ""))
        except core.ConvertError as exc:
            self.events.put(("tuned", path, None, "HATA: %s" % exc))
        except Exception as exc:  # beklenmeyen hata da görünmeli
            self.events.put(("tuned", path, None,
                             "HATA: akort algılanamadı: %r" % exc))

    def _tuned(self, path, result, text):
        """Tahmini gösterir; Kaynak A4 yalnız kullanıcı onaylarsa değişir."""
        import algila
        self.detecting = None
        if not self.worker:
            self.detect_button.configure(state="normal")
        name = os.path.basename(path)
        self.status.configure(text="Akort algılama bitti: %s" % name)
        if not text:
            return
        if result is None:
            self.log("%s: %s" % (name, text))
            messagebox.showwarning("Kaynak akordu", "%s\n\n%s" % (name, text),
                                   parent=self.root)
            return
        value = "%.1f" % result.a4
        self.log("%s: tahmini A4 %s Hz, güven %s"
                 % (name, value, result.level))
        if self.worker:
            messagebox.showinfo(
                "Kaynak akordu", "%s\n\n%s\n\nDönüştürme sürdüğü için alan "
                "değiştirilmedi." % (name, text), parent=self.root)
            return
        if messagebox.askyesno(
                "Kaynak akordu",
                "%s\n\n%s\n\nKaynak A4 alanına %s yazılsın mı? (Listedeki "
                "tüm dosyalar için geçerli olur.)" % (name, text, value),
                default="no" if result.level == algila.LOW else "yes",
                parent=self.root):
            self.a4.set(value)
            self.log("Kaynak A4 alanı %s yapıldı." % value)

    # -- dönüştürme -------------------------------------------------------
    def start(self):
        if self.worker:
            return
        if not self.tools:
            if not self.tool_error:  # yoklama henüz bitmedi
                return
            messagebox.showerror("ffmpeg gerekli", self.tool_error,
                                 parent=self.root)
            return
        if not self.files:
            messagebox.showinfo("Dosya yok", "Önce dosya ekleyin.",
                                parent=self.root)
            return
        try:
            settings = self.settings()
        except core.ConvertError as exc:
            messagebox.showerror("Ayar hatası", str(exc), parent=self.root)
            return
        jobs = [(row, self.files[row]["path"])
                for row in self.tree.get_children()]
        for row, _path in jobs:
            self.tree.set(row, "state", "bekliyor")
        self.cancel.clear()
        self.progress["value"] = 0
        self.worker = threading.Thread(target=self._work,
                                       args=(jobs, settings), daemon=True)
        self._busy(True)
        self.worker.start()

    def _work(self, jobs, settings):
        done = failed = 0
        total = len(jobs)
        for index, (row, path) in enumerate(jobs):
            if self.cancel.is_set():
                break
            self.events.put(("begin", row, index + 1, total,
                             os.path.basename(path)))
            try:
                result = core.convert(
                    self.tools, path, settings, self.cancel,
                    lambda f, i=index: self.events.put(
                        ("progress", (i + f) / total * 100)))
            except core.Cancelled:
                self.events.put(("state", row, "iptal edildi"))
                break
            except core.ConvertError as exc:
                failed += 1
                self.events.put(("fail", row, os.path.basename(path),
                                 str(exc)))
            except Exception as exc:  # beklenmeyen hata da görünmeli
                failed += 1
                self.events.put(("fail", row, os.path.basename(path),
                                 "Beklenmeyen hata: %r" % exc))
            else:
                done += 1
                self.events.put(("done", row, result))
        self.events.put(("finished", done, failed, total,
                         self.cancel.is_set()))

    def stop(self):
        self.cancel.set()
        self.status.configure(text="İptal ediliyor…")

    def _poll(self):
        try:
            while True:
                self._handle(self.events.get_nowait())
        except queue.Empty:
            pass
        finally:
            if self.closing and not self._running():
                self.generator.dispose()
                if self.remove_drop:
                    self.remove_drop()
                self.root.destroy()
            else:
                self.root.after(100, self._poll)

    def _handle(self, event):
        kind = event[0]
        if kind == "progress":
            self.progress["value"] = event[1]
        elif kind == "tools" and not self.closing:
            self._tools_ready(event[1], event[2])
        elif kind == "tuned" and not self.closing:
            self._tuned(*event[1:])
        elif kind == "drop" and not self.closing:
            self.tabs.select(self.main_tab)
            if self.worker:
                self._refuse_drop()
            else:
                self.status.configure(text="Bırakılanlar taranıyor…")
                threading.Thread(target=self._collect, args=(event[1],),
                                 daemon=True).start()
        elif kind == "dropped" and not self.closing:
            if self.worker:  # tarama sürerken dönüştürme başlatıldı
                self._refuse_drop()
            else:
                self._dropped(*event[1:])
        elif kind == "droperror":
            self.status.configure(text=event[1])
            self.log(event[1])
        elif kind == "info" and event[1] in self.files:
            row, info = event[1], event[2]
            self.files[row]["info"] = info
            self.tree.set(row, "old", clock(info.duration))
            if self.tree.set(row, "state") == "okunuyor":
                self.tree.set(row, "state", "hazır")
            try:  # yalnız bu satır: yüzlerce dosyada arayüz takılmasın
                settings = self.settings()
            except core.ConvertError:
                self.tree.set(row, "new", "?")
            else:
                self._show_new(row, core.tuning(
                    settings.target_hz, settings.source_a4), settings.mode)
        elif kind == "badfile" and event[1] in self.files:
            self.tree.set(event[1], "state", "okunamadı")
            self.log("%s: %s" % (self.tree.item(event[1], "text"), event[2]))
        elif kind == "begin":
            _, row, index, total, name = event
            self.tree.set(row, "state", "dönüştürülüyor")
            self.tree.see(row)
            self.status.configure(text="%d/%d: %s" % (index, total, name))
        elif kind == "state":
            self.tree.set(event[1], "state", event[2])
        elif kind == "fail":
            _, row, name, message = event
            self.tree.set(row, "state", "HATA")
            self.log("HATA - %s: %s" % (name, message))
        elif kind == "done":
            row, result = event[1], event[2]
            self.tree.set(row, "state", "tamam")
            self.tree.set(row, "new", clock(result.duration_out))
            self.log("%s → %s (süre %s)" % (
                self.tree.item(row, "text"), result.path,
                clock(result.duration_out)))
            for note in result.notes:
                self.log("    " + note)
        elif kind == "finished":
            _, done, failed, total, cancelled = event
            self.worker = None
            self._busy(False)
            for row in self.tree.get_children():
                if self.tree.set(row, "state") == "bekliyor":
                    self.tree.set(row, "state", "hazır")
            text = "%d / %d dosya dönüştürüldü" % (done, total)
            if failed:
                text += ", %d HATA (ayrıntı aşağıda)" % failed
            if cancelled:
                text += " (iptal edildi)"
            self.status.configure(text=text + ".")
            if failed and not self.closing:
                messagebox.showerror("Hata", text + ".", parent=self.root)

    def _running(self):
        """Kapanmadan önce bitmesi beklenen işler (ffmpeg açık kalmasın)."""
        return bool((self.worker and self.worker.is_alive())
                    or (self.detecting and self.detecting.is_alive())
                    or self.generator.busy()
                    or (self.preview and (self.preview.busy()
                                          or self.preview.folder)))

    def close(self):
        if self.worker or (self.generator.busy() and self.generator.saving):
            if not messagebox.askyesno(
                    "Çıkış", "İşlem sürüyor. İptal edip çıkılsın mı?",
                    parent=self.root):
                return
            self.cancel.set()
        self.closing = True
        self.stop_scan.set()
        self.detect_cancel.set()
        self.generator.shutdown()
        if self.preview:
            self.preview.close()


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()

    def report(exc_type, exc, _tb):  # pythonw'de hata sessizce kaybolmasın
        messagebox.showerror("Beklenmeyen hata",
                             "%s: %s" % (exc_type.__name__, exc))

    root.report_callback_exception = report
    App(root)
    root.mainloop()
