# Frekans Dönüştürücü

Ses ya da video dosyasının sesini 432 Hz ve diğer popüler frekanslara çevirir
(Windows 10).

## Kullanım

1. `C:\FrekansDonusturucu\FrekansDonusturucu.exe` dosyasını (masaüstündeki
   kısayol) açın. Kurulu değilse `FrekansDonusturucu.bat` de olur; Python
   gerekir.
2. **Dosya ekle** ile bir ya da birden çok dosya seçin.
3. Frekansı, yöntemi ve biçimi seçin, **Dönüştür**'e basın.

Dosyaları ya da klasörleri pencereye sürükleyip de ekleyebilirsiniz (alt klasörler taranır, desteklenmeyenler bildirilir; dönüştürme sürerken ekleme yapılmaz).

ffmpeg ve ffprobe gereklidir: uygulamanın yanında, PATH'te ya da
`C:\ffmpeg\bin` içinde olmalıdır.

- Çıktı varsayılan olarak kaynağın yanına `_432Hz` gibi bir ekle yazılır.
  Var olan dosyanın üstüne yazılmaz.
- Biçimler: FLAC 24 bit (varsayılan), WAV 24 bit, MP3 320k, M4A/AAC 256k.
  Örnekleme hızı ve kanal sayısı korunur; biçim desteklemiyorsa uygulama
  bunu yazar.
- Ses kırpılacaksa yalnız gerektiği kadar kısılır ve size söylenir.
- Videolardan yalnız ilk ses izi alınır. Etiketlerden yalnız şarkı bilgileri
  (başlık, sanatçı, albüm vb.) korunur; kapak resmi aktarılmaz.

## Ek özellikler

Efektler varsayılan olarak **kapalıdır**.

- **Önizle (A/B)**: seçili dosyanın 30 saniyesini orijinal ve çevrilmiş olarak
  dinletir. İsteğe bağlı kör testte (X hangisi?) yalnız perde farkı kalır ve
  iki kesit aynı yüksekliğe getirilir. Geçici dosyalar pencere kapanınca
  silinir. Not: "En temiz" yönteminde hız da değiştiği için süre farkı ipucu
  verebilir.
- **Akordu algıla**: kaydın A4 değerini tahmin eder, güven düzeyini gösterir;
  Kaynak A4 alanını yalnız onaylarsanız değiştirir. Yalnız ±50 sent
  (427,5–452,9 Hz) içindeki sapmayı ayırt eder.
- **Efektler** sekmesi: yumuşak giriş/çıkış; yağmur benzeri, beyaz, pembe ya da
  kahverengi arka plan sesi (bilgisayarda üretilir); ses seviyesi eşitleme
  (hedef LUFS, sıkıştırma yapılmaz; hedef kırpılmadan tutmuyorsa söylenir).
- **Vuruş üreteci** sekmesi: binaural (kulaklıkla) ve izokronik seanslar.
  Varsayılan ses kısıktır (-30 dBFS). **Araç kullanırken dinlemeyin.** Kanıt
  zayıftır.
- Seçilen frekansın ya da vuruşun kanıt düzeyi ekranda yazar
  (ayrıntı: `ARASTIRMA.md`).

## Kurulum ve güncelleme

    python -B derle_kur.py

Derleyip `C:\FrekansDonusturucu` klasörüne kurar (PyInstaller geçici bir venv'e
iner). Uygulama açıksa kapatıp yeniden çalıştırın; betik süreç kapatmaz.

Depo klasöründe kalmış eski `FrekansDonusturucu.exe` (tek dosya) artık
kullanılmıyor ve güncellenmiyor: Google Drive'dan her açılışta yaklaşık 10
saniye bekletiyordu.

## İki yöntem

| | En temiz (önerilen) | Süre aynı kalsın |
|---|---|---|
| Nasıl | Yeniden örnekleme (soxr) | Rubber Band perde kaydırma |
| Perde | değişir | değişir |
| Hız ve süre | oran kadar değişir (432'de %1,85 uzar) | aynı |
| Bozulma | ölçülemeyecek kadar az | çok hafif doku kaybı olabilir |

Test sinyalinde (440 Hz sinüs → 432 Hz) kalan gürültü ve bozulma "En temiz"
yönteminde yaklaşık -113 dB, "Süre aynı kalsın" yönteminde yaklaşık -61 dB
ölçüldü. Gerçek müzikte fark içeriğe göre değişir.

## Frekanslar nasıl uygulanıyor?

Kaynağın A4 = 440 Hz akortlu olduğu varsayılır (değiştirilebilir).

- **432**: A4 = 432 Hz olur.
- **Diğerleri**: seçilen frekans, ona en yakın notaya oturacak kadar perde
  kaydırılır (en çok yarım sesin yarısı). Ekranda hangi nota olduğu ve
  karşılık gelen A4 gösterilir.

| Hedef (Hz) | Nota | Karşılık gelen A4 (Hz) |
|---|---|---|
| 174 | F3 (Fa) | 438,5 |
| 285 | C#4 (Do#) | 452,4 |
| 396 | G4 (Sol) | 444,5 |
| 417 | G#4 (Sol#) | 441,8 |
| 528 | C5 (Do) | 444,0 |
| 639 | D#5 (Re#) | 451,8 |
| 741 | F#5 (Fa#) | 440,6 |
| 852 | G#5 (Sol#) | 451,3 |
| 963 | B5 (Si) | 429,0 |

Bu, parçadaki her sesin 963 Hz olacağı anlamına gelmez: tüm parça, B5 notası
963 Hz'e gelecek şekilde akort edilir. İsterseniz o frekansta çok kısık bir
sinüs tonu da karıştırabilirsiniz (varsayılan kapalı).

Frekansların sağlığa etkisine dair bu uygulama bir iddiada bulunmaz.

## Test

    python -B test_donusturucu.py
    python -B test_ozellikler.py
