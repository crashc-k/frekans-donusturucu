"""Başlatıcı: çift tıklayın."""

import os
import sys

sys.dont_write_bytecode = True

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import arayuz
    arayuz.main()
except Exception as exc:  # pencere yokken de hata görünsün
    import ctypes
    ctypes.windll.user32.MessageBoxW(
        None, "Uygulama açılamadı:\n%r" % exc, "Frekans Dönüştürücü", 0x10)
    raise SystemExit(1)
