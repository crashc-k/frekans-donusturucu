"""Windows sürükle-bırak (WM_DROPFILES, yalnız ctypes) ve bırakılanları süzme.

Önemli: pencere yordamının içinden Tk çağrılmaz. tkinter'ın olay döngüsü
içinden çalışan bir ctypes geri çağrısı Tk'ya dokunursa Python çökebilir;
bu yüzden yollar yalnızca bir kuyruğa verilir, arayüz onları sonra işler.
"""

import os
import stat
import sys

MEDIA_EXTENSIONS = (
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma",
    ".aif", ".aiff", ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".3gp",
)
FOLDER_LIMIT = 1000   # tek bırakmada en çok bu kadar dosya eklenir


def supported(path):
    return os.path.splitext(path)[1].lower() in MEDIA_EXTENSIONS


def _hidden(path):
    """desktop.ini gibi Gezgin'de görünmeyen dosyalar."""
    try:
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 2))


def collect(paths, limit=FOLDER_LIMIT, cancel=None):
    """Bırakılan yollar -> (dosyalar, desteklenmeyenler, sorunlar).

    Klasörler alt klasörleriyle taranır; bağlantı/kavşak klasörlere girilmez.
    """
    found, skipped, problems = [], [], []
    full = False

    def add(path):
        nonlocal full
        if not supported(path):
            skipped.append(path)
        elif len(found) < limit:
            found.append(path)
        else:
            full = True

    def unreadable(error):
        problems.append("Klasör okunamadı: %s" % error.filename)

    for path in paths:
        if os.path.isdir(path):
            before = len(found) + len(skipped)
            for folder, subfolders, names in os.walk(path, onerror=unreadable):
                if full or (cancel and cancel.is_set()):
                    break
                subfolders[:] = sorted(
                    s for s in subfolders
                    if not _link(os.path.join(folder, s)))
                for name in sorted(names):
                    item = os.path.join(folder, name)
                    if not _hidden(item):
                        add(item)
            if len(found) + len(skipped) == before:
                problems.append("Klasörde dosya yok: %s"
                                % (os.path.basename(path) or path))
        elif os.path.isfile(path):
            add(path)
        else:
            problems.append("Bulunamadı: %s" % path)
    if full:
        problems.append("En çok %d dosya eklendi; kalanlar alınmadı." % limit)
    return found, skipped, problems


def _link(path):
    isjunction = getattr(os.path, "isjunction", None)
    return os.path.islink(path) or bool(isjunction and isjunction(path))


def install(window, on_drop, on_error):
    """Tk penceresini dosya bırakmaya açar.

    on_drop(yollar) ve on_error(metin) Tk'ya dokunmamalıdır (ör. queue.put).
    Geri alma işlevi döndürür; kurulamazsa OSError yükseltir.
    """
    if sys.platform != "win32":
        raise OSError("yalnız Windows'ta var")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    LRESULT = wintypes.LPARAM
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    # 32 bit Python'da SetWindowLongPtrW yoktur
    set_long = getattr(user32, "SetWindowLongPtrW", None) \
        or user32.SetWindowLongW
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    set_long.restype = ctypes.c_void_p
    user32.CallWindowProcW.argtypes = [
        ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
        wintypes.LPARAM]
    user32.CallWindowProcW.restype = LRESULT
    shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    shell32.DragAcceptFiles.restype = None
    shell32.DragQueryFileW.argtypes = [
        ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    shell32.DragFinish.argtypes = [ctypes.c_void_p]
    shell32.DragFinish.restype = None

    GWLP_WNDPROC, GA_ROOT = -4, 2
    WM_DROPFILES, WM_NCDESTROY = 0x0233, 0x0082

    window.update_idletasks()
    hwnd = user32.GetAncestor(window.winfo_id(), GA_ROOT)
    if not hwnd:
        raise OSError("pencere bulunamadı")
    state = {"old": None}

    def read_paths(handle):
        try:
            paths = []
            for index in range(shell32.DragQueryFileW(
                    handle, 0xFFFFFFFF, None, 0)):
                size = shell32.DragQueryFileW(handle, index, None, 0) + 1
                buffer = ctypes.create_unicode_buffer(size)
                shell32.DragQueryFileW(handle, index, buffer, size)
                paths.append(buffer.value)
            return paths
        finally:
            shell32.DragFinish(handle)

    def remove():
        if state["old"]:
            shell32.DragAcceptFiles(hwnd, False)
            set_long(hwnd, GWLP_WNDPROC, state["old"])
            state["old"] = None

    def proc(window_handle, message, wparam, lparam):
        old = state["old"]
        if message == WM_DROPFILES:
            try:
                on_drop(read_paths(wparam))
            except Exception as exc:  # geri çağrıda hata sessiz kalmasın
                on_error("Bırakılan dosyalar okunamadı: %r" % exc)
            return 0
        if message == WM_NCDESTROY:
            remove()
        return user32.CallWindowProcW(old, window_handle, message, wparam,
                                      lparam)

    callback = WNDPROC(proc)
    ctypes.set_last_error(0)
    # proc çağrılmadan önce "old" dolu olsun diye önce mevcut yordam okunur
    get_long = getattr(user32, "GetWindowLongPtrW", None) \
        or user32.GetWindowLongW
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_void_p
    state["old"] = get_long(hwnd, GWLP_WNDPROC)
    if not state["old"] or not set_long(
            hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p)):
        state["old"] = None
        raise OSError("pencere yordamı değiştirilemedi (%d)"
                      % ctypes.get_last_error())
    shell32.DragAcceptFiles(hwnd, True)
    remove.callback = callback  # çöp toplanırsa süreç çöker
    _KEEP.append(callback)
    return remove


_KEEP = []
