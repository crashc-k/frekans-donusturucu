"""Kanıt düzeyi metinleri (kaynak: ARASTIRMA.md). Sağlık iddiası içermez."""

_SHIFT = ("Bir şarkıyı bu frekansa kaydırmak, saf ton dinletmekle aynı şey "
          "değildir.")

_NONE_PAIN = ("yok. Karışık frekanslı kayıtlı bir deneme var, sonucu "
              "görülemedi.")
_NONE_HUMAN = ("yok. İnsan denemesi bulunamadı (olmadığı kanıtlanmış da "
               "değil).")

TARGETS = {
    432: "zayıf. Küçük çalışmalarda nabız, solunum ve tansiyonda hafif düşüş.",
    528: "zayıf (9 kişilik bir çalışmada kortizol düştü). “DNA onarımı” için "
         "insan kanıtı yok.",
    174: _NONE_PAIN, 285: _NONE_PAIN, 396: _NONE_PAIN,
    417: _NONE_HUMAN, 639: _NONE_HUMAN, 741: _NONE_HUMAN,
    852: _NONE_HUMAN, 963: _NONE_HUMAN,
}

_BINAURAL = ("Binaural vuruş: zayıf. EEG çalışmaları çelişkili; kaygı ve ağrıda "
             "orta etki bildiren bir meta-analiz var.")
_ISOCHRONIC = ("İzokronik vuruş: zayıf (küçük çalışma). Binauraldan üstün "
               "olduğuna dair kanıt yok.")


def target_text(target_hz):
    if target_hz in TARGETS:
        return "Kanıt (%g Hz): %s %s" % (target_hz, TARGETS[target_hz], _SHIFT)
    return ("Kanıt (%g Hz): araştırma notunda bu frekans için bilgi yok. %s"
            % (target_hz, _SHIFT))


def beat_text(beat_hz, isochronic):
    text = "Kanıt zayıf. " + (_ISOCHRONIC if isochronic else _BINAURAL)
    if abs(beat_hz - 40) < 0.01:
        text += (" 40 Hz: ışık+ses cihazı denemesi ana hedefi tutturamadı; "
                 "yalnız sesle kanıt yok.")
    elif abs(beat_hz - 7.83) < 0.02:
        text += " 7,83 Hz (Schumann): ses olarak kanıt yok."
    return text
