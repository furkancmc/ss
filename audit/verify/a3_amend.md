# IP1 / Adım 3–4A P0 Doğrulama ve Düzeltme Raporu

Not: Bu alan için ajan turları başarısız oldu (Gemini kotası dolmuş, Sonnet komut izni nedeniyle çıktı üretememişti). Düzeltmeler doğrudan yapıldı ve gerçek veriyle bellekte, veri yazılmadan ölçüldü.

## Özet
- 6 P0 bulgunun 6'sı **DOĞRULANDI**.
- Düzeltmeler `src/step3_amendments.py` (3 P0) ve `src/step4a_citations.py` (3 P0) içinde uygulandı.
- `data/` çıktıları yeniden üretilmedi; Adım 3 ve 4A çalıştırılmalı.

## Adım 3 (`step3_amendments.py`)
| P0 | Düzeltme | Ölçüm (eski → yeni, tüm 16 mevzuat) |
|---|---|---|
| `INLINE_ANNOTATION_RE` hukuk metnini siliyor, sıra sözcüklü mülga/iptal etiketlerini kaçırıyor | `Ek` etiketi için ayırıcı (`:`/`-`) zorunlu; `(Son fıkra Mülga:` / `(Üçüncü fıkra İptal:` kalıbı eklendi | Toplam olay 2880 → 2867 (8 sahte inline olay elendi); `ILGA` 277 → 283 |
| `classify_action` saf eklemeyi `DEGISIKLIK` sayıyor | `eklenmiştir` kontrolü çıplak `ibaresi` kontrolünden önce | `EKLEME` 596 → 747 (+151), `DEGISIKLIK` 1789 → 1618 (−171); rapor 170 bekliyordu |
| Tırnak içindeki "Anayasa Mahkemesi" değiştiren kanunu gölgeliyor | Gerçek kanun/KHK/CBK kimliği varsa AYM sayılmaz | `AYM` 95 → 90 (`FN:739, 740, 688, 817, 957`); `KANUN:6216` ve `KHK:702` artık çözülüyor |

Birim testleri (17 durum) geçti: hukuk metni parantezleri etiket sayılmıyor, gerçek `(Ek: ...)`, `(Değişik: ...)`, `(Mülga: ...)` etiketleri yakalanıyor, gerçek AYM kararı korunuyor.

## Adım 4A (`step4a_citations.py`)
| P0 | Düzeltme | Ölçüm |
|---|---|---|
| `REL_ORD_FIKRA_RE` başka maddenin fıkrasını kaynak maddeye bağlıyor | Hemen önceki madde atfından ≤100 karakter sonra ve arada `bu/aynı madde` yoksa atlanır | Bir kısım yanlış kenar kalktı. **Sınır:** rapordaki 20 yanlış kenarın hepsi kapanmadı. |
| `active_norm_at` bağlam sızıntısı, tanınmayan dış normun iç norma düşmesi | Dış norm yalnızca bitişik, zincirleme veya zamirle (`anılan Kanunun`) bağlanır; arada `kapsamındaki`, `uyarınca`, `olup`, `;` gibi yan cümle işareti varsa bağ kopar. Adı geçen ama tanınmayan dış mevzuat (`Toprak ve Tarım Reformu Kanununun`, `aynı kanunun`) `UNRESOLVED` + LLM kuyruğuna gider | `KANUN:4924/5393/5258/6172:MADDE:48`, `KANUN:2985:MADDE:5/62` sızıntıları **0**; `Toprak ve Tarım...` kaynaklı 8 yanlış kenar → 1 |
| `EXT_NORM_RE` KHK/Kanun türünü karıştırıyor | Başlık kapanışına (`... Hakkında Kanun/KHK`) göre tür düzeltmesi; kesme işareti ve `;` desteği, kelime sınırı 14 → 30 | `KANUN:703` ve `KHK:3056` yanlış stub'ları kalktı; `KHK:399` doğru tiplendi |

Toplam atıf 1389 → 1369; çözülmüş atıflar `RESOLVED_STUB` 221 → 211, `UNRESOLVED` 65 → 69, LLM bekleyen 66 → 70.

### Ajan dışı süreçte yakalanan iki gerileme (düzeltildi)
1. İlk taslak, `2004 sayılı ... Kanununun hükümlerine tabi olup, anılan Kanunun 26 ncı maddesi` ve `Türk Ceza Kanununun ... Faslında yer alan ... 339, 340 ve 342 nci maddeleri` gibi doğru uzun mesafeli atıfları da koparıyordu. Kural, yalnızca açık yan cümle işaretlerinde kesecek ve zamir ifadelerini koruyacak şekilde daraltıldı.
2. `UNRESOLVED` işareti, kanunun kendi metnindeki çıplak `Kanunun 13 üncü maddesi` iç atıflarını da yakalıyordu. Yalnızca büyük harfle başlayan özel ad + kanun kalıbı ve `aynı/anılan/söz konusu` zamirleriyle sınırlandı.

## Değişen dosyalar
- `src/step3_amendments.py`
- `src/step4a_citations.py`

## Sonraki adımlar
- `python -m src.step3_amendments`, ardından `python -m src.step4a_citations` (veri yeniden üretimi, kullanıcı onayı gerekir).
- Adım 4B ve sonrası bu çıktılara bağlı.
- Açık P1'ler: boş `col0` tablo satırları (61 `UNKNOWN` olay), `/A` ekli maddeler ve 3+ kanun listesi, `norm_fallback` (657'de 81 dipnot), `verify_step3/4a` kör noktaları.
