"""Uygulamayı derleyip C:\\FrekansDonusturucu klasörüne kurar.

Kullanım:  python -B derle_kur.py
Uygulama açıksa hiçbir süreci kapatmaz; kapatıp yeniden çalıştırmanızı ister.

Kurulum yereldir ve tek dosya (onefile) değil klasör (onedir) biçimindedir:
Google Drive'daki tek dosya exe her açılışta yaklaşık 10 saniye bekletiyordu.
"""

import os
import shutil
import subprocess
import sys
import tempfile

NAME = "FrekansDonusturucu"
TARGET = "C:\\" + NAME
PYINSTALLER = "pyinstaller==6.22.3"


BUSY = ("Uygulama açık (kurulum klasörü kullanımda). Kapatıp yeniden "
        "çalıştırın. Kurulu sürüme dokunulmadı.")


def in_use(target):
    """Kurulu uygulama çalışıyor mu? Windows çalışan exe/dll'yi yazmaya açmaz.

    Klasör adını değiştirmek uygulama açıkken de başarılı olabildiği için
    ayrıca denetlenir.
    """
    for folder, _subfolders, names in os.walk(target):
        for name in names:
            if name.lower().endswith((".exe", ".dll", ".pyd")):
                try:
                    with open(os.path.join(folder, name), "r+b"):
                        pass
                except OSError:
                    return True
    return False


def install(built, target):
    """Yeni klasörü hazırlayıp eskisiyle değiştirir; yarım kurulum bırakmaz."""
    if os.path.isdir(target) and os.listdir(target) and not os.path.isfile(
            os.path.join(target, NAME + ".exe")):
        sys.exit("%s dolu ama bu uygulamaya ait değil; dokunulmadı." % target)
    if in_use(target):
        sys.exit(BUSY)
    new, old = target + ".yeni", target + ".eski"
    for leftover in (new, old):
        shutil.rmtree(leftover, ignore_errors=True)
    shutil.copytree(built, new)
    try:
        if os.path.isdir(target):
            os.rename(target, old)
        os.rename(new, target)
    except OSError:
        shutil.rmtree(new, ignore_errors=True)
        if os.path.isdir(old) and not os.path.isdir(target):
            os.rename(old, target)
        sys.exit(BUSY)
    shutil.rmtree(old, ignore_errors=True)


def main():
    if in_use(TARGET):  # derlemeye boşuna başlama
        sys.exit(BUSY)
    source = os.path.dirname(os.path.abspath(__file__))
    work = os.path.join(tempfile.gettempdir(), "frekans-derleme")
    python = os.path.join(work, "venv", "Scripts", "python.exe")
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

    def run(*args):
        subprocess.run(args, check=True, env=environment)

    if not os.path.isfile(python):
        run(sys.executable, "-m", "venv", os.path.join(work, "venv"))
    run(python, "-m", "pip", "install", "-q", PYINSTALLER)
    dist = os.path.join(work, "dist")
    run(python, "-B", "-m", "PyInstaller", "--noconfirm", "--clean",
        "--log-level", "WARN", "--onedir", "--windowed", "--name", NAME,
        "--exclude-module", "PIL", "--distpath", dist,
        "--workpath", os.path.join(work, "build"), "--specpath", work,
        os.path.join(source, NAME + ".pyw"))
    install(os.path.join(dist, NAME), TARGET)
    print("Kuruldu: %s" % os.path.join(TARGET, NAME + ".exe"))


if __name__ == "__main__":
    main()
