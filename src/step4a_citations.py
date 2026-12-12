"""Adım 4A – Deterministik Atıf Çıkarımı, Çözümleme ve Dış Norm Stub Üretimi.

Adım 1 (`data/step1_norms.json`), Adım 2 (`data/step2_hierarchy/*.json`) ve
Adım 3 (`data/step3_amendments/*.json`, özellikle satır içi değişiklik
parantezleri temizlenmiş `clean_texts`) çıktılarını kullanarak:

  1. Dış kanun/KHK/CBK atıflarını (numaralı + kanun adı alias sözlüğü),
  2. İç/dış madde, çoklu madde, aralık madde (`48 ila 52`), fıkra ve bent atıflarını,
  3. Konumu belli göreli atıfları (`yukarıdaki fıkra`, `birinci fıkra`, `aynı maddenin (a) bendi`),
  4. Geçici madde → ana madde ilişkilerini (`TRANSITIONAL_FOR`),
  5. Kural tabanlı ön atıf türlerini (`YOLLAMA / ISTISNA / YETKI / TANIM / YAPTIRIM / GECICI_UYGULAMA`)
     ve kısayol kenar türlerini (`REFERS_TO / EXCEPTS / DELEGATES_TO / DEFINES_BY / SANCTIONS_BY / TRANSITIONAL_FOR`)

deterministik olarak çıkarır. Bizdeki 16 PDF'te bulunmayan dış mevzuatlar için
otomatik `is_stub: true` kayıtları (`data/step4a_stub_norms.json`) oluşturur.
Kurallarla kesin çözülemeyen belirsiz ifadeleri ise Adım 4B (LLM) için
`needs_llm_review: true` olarak işaretler.

Çıktı:
  - `data/step4a_citations/<file_id>.json`
  - `data/step4a_citations/_summary.json`
  - `data/step4a_stub_norms.json`
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP3_DIR = ROOT_DIR / "data" / "step3_amendments"
OUT_DIR = ROOT_DIR / "data" / "step4a_citations"
STUB_OUT_PATH = ROOT_DIR / "data" / "step4a_stub_norms.json"

TR_LOWER_MAP = str.maketrans("IİÇĞÖŞÜÂÎÛ", "ıiçğöşüâîû")
TR_UPPER_MAP = str.maketrans("iıçğöşüâîû", "İIÇĞÖŞÜÂÎÛ")


def tr_lower(s: str) -> str:
    return s.translate(TR_LOWER_MAP).lower()


def tr_upper(s: str) -> str:
    return s.translate(TR_UPPER_MAP).upper()


ORDINAL_WORDS: dict[str, int] = {
    "birinci": 1,
    "ilk": 1,
    "ikinci": 2,
    "üçüncü": 3,
    "dördüncü": 4,
    "beşinci": 5,
    "altıncı": 6,
    "yedinci": 7,
    "sekizinci": 8,
    "dokuzuncu": 9,
    "onuncu": 10,
    "onbirinci": 11,
    "onikinci": 12,
}

# Numarasız yalnızca adıyla sık atıf yapılan temel Türk mevzuatları
WELL_KNOWN_ALIASES: list[tuple[str, str, str, str]] = [
    # (norm_id, tur, no, stem_regex_prefix)
    ("ANAYASA:1982", "ANAYASA", "1982", r"\b(?:Türkiye\s+Cumhuriyeti\s+)?Anayasa(?:sı|sının|sına|sında|sından|nın|ya|da|dan)?\b"),
    ("KANUN:5237", "KANUN", "5237", r"\bTürk\s+Ceza\s+Kanun\w*"),
    ("KANUN:5271", "KANUN", "5271", r"\bCeza\s+Muhakemesi\s+Kanun\w*"),
    ("KANUN:4721", "KANUN", "4721", r"\b(?:Türk\s+)?Meden[iî]\s+Kanun\w*"),
    ("KANUN:6098", "KANUN", "6098", r"\b(?:Türk\s+)?Borçlar\s+Kanun\w*"),
    ("KANUN:6102", "KANUN", "6102", r"\b(?:Türk\s+)?Ticaret\s+Kanun\w*"),
    ("KANUN:6100", "KANUN", "6100", r"\bHukuk\s+Muhakemeleri\s+Kanun\w*"),
    ("KANUN:2577", "KANUN", "2577", r"\bİdar[iî]\s+Yargılama\s+Usulü\s+Kanun\w*"),
    ("KANUN:213", "KANUN", "213", r"\bVergi\s+Usul\s+Kanun\w*"),
    ("KANUN:6183", "KANUN", "6183", r"\bAmme\s+Alacaklarının\s+Tahsil\s+Usulü\s+Hakkında\s+Kanun\w*"),
    ("KANUN:193", "KANUN", "193", r"\bGelir\s+Vergisi\s+Kanun\w*"),
    ("KANUN:5520", "KANUN", "5520", r"\bKurumlar\s+Vergisi\s+Kanun\w*"),
    ("KANUN:3065", "KANUN", "3065", r"\bKatma\s+Değer\s+Vergisi\s+Kanun\w*"),
    ("KANUN:488", "KANUN", "488", r"\bDamga\s+Vergisi\s+Kanun\w*"),
    ("KANUN:492", "KANUN", "492", r"\bHarçlar\s+Kanun\w*"),
    ("KANUN:4458", "KANUN", "4458", r"\bGümrük\s+Kanun\w*"),
    ("KANUN:4857", "KANUN", "4857", r"\bİş\s+Kanun\w*"),
    ("KANUN:5510", "KANUN", "5510", r"\bSosyal\s+Sigortalar\s+ve\s+Genel\s+Sağlık\s+Sigortası\s+Kanun\w*"),
    ("KANUN:5434", "KANUN", "5434", r"\b(?:Türkiye\s+Cumhuriyeti\s+|T\.C\.\s+)?Emekli\s+Sandığı\s+Kanun\w*"),
    ("KANUN:6245", "KANUN", "6245", r"\bHarcırah\s+Kanun\w*"),
    ("KANUN:6085", "KANUN", "6085", r"\bSayıştay\s+Kanun\w*"),
    ("KANUN:5393", "KANUN", "5393", r"\bBelediye\s+Kanun\w*"),
    ("KANUN:5302", "KANUN", "5302", r"\bİl\s+Özel\s+İdaresi\s+Kanun\w*"),
    ("KANUN:926", "KANUN", "926", r"\bTürk\s+Silahlı\s+Kuvvetleri\s+Personel\s+Kanun\w*"),
    ("KANUN:1632", "KANUN", "1632", r"\bAsker[iî]\s+Ceza\s+Kanun\w*"),
    ("KANUN:2559", "KANUN", "2559", r"\bPolis\s+Vazife\s+ve\s+Salahiyet\s+Kanun\w*"),
    ("KANUN:5326", "KANUN", "5326", r"\bKabahatler\s+Kanun\w*"),
    ("KANUN:4483", "KANUN", "4483", r"\bMemurlar\s+ve\s+Diğer\s+Kamu\s+Görevlilerinin\s+Yargılanması\s+Hakkında\s+Kanun\w*"),
    ("KANUN:1050", "KANUN", "1050", r"\bMuhasebei\s+Umumiye\s+Kanun\w*"),
    ("KANUN:2004", "KANUN", "2004", r"\bİcra\s+ve\s+İflas\s+Kanun\w*"),
    ("KHK:190", "KHK", "190", r"\bGenel\s+Kadro\s+ve\s+Usulü\s+Hakkında\s+Kanun\s+Hükmünde\s+Kararname\w*"),
]

# Ordinal ek kalıbı
ORD_SUFFIX = r"(?:['’]?(?:inci|ıncı|nci|uncu|üncü|ncı)|\.?)"

# 1. Çoklu sayılı kanun: "4734 ve 4735 sayılı kanunlarda"
MULTI_NORM_RE = re.compile(
    r"\b(\d{3,4})\s+ve\s+(\d{3,4})\s+sayılı\s+(Kanun\w*|KHK(?:'\w+|’\w+)?|Kanun\s+Hükmünde\s+Kararname\w*)",
    re.IGNORECASE,
)

# 2. Tekil numaralı dış norm: "(tarihli ve )? N sayılı (...) (Kanun|KHK|CBK)" (yıl rakamları dahil: "2003 Mali Yılı Bütçe Kanunu")
EXT_NORM_RE = re.compile(
    r"(?:(?:\d{1,2}[./]\d{1,2}[./]\d{4})\s+tarih(?:li)?\s+ve\s+)?"
    r"\b(\d{1,4})\s+(?:sayılı|numaralı)\s+"
    r"(?:(?:[A-ZÇĞİÖŞÜa-zçğıöşüâîû0-9,/;'’\-]+\s+){0,30}?)"
    r"(Cumhurbaşkanlığı\s+Kararname\w*|Kanun\s+Hükmünde\s+Kararname\w*|KHK(?:'\w+|’\w+)?|Kanun\w*)",
    re.IGNORECASE,
)
# Başlığın gerçek türünü belirleyen kapanış: "... Değişiklik Yapılması Hakkında Kanun Hükmünde Kararname"
# EXT_NORM_RE ilk anahtar sözcükte durduğu için ("Bazı Kanun ve KHK'lerde ...") türü yanlış çıkarabilir.
EXT_TITLE_TAIL_RE = re.compile(
    r"\b(?:Hakkında|Dair)\s+(Cumhurbaşkanlığı\s+Kararname\w*|Kanun\s+Hükmünde\s+Kararname\w*|KHK(?:'\w+|’\w+)?|Kanun\w*)",
    re.IGNORECASE,
)
# Madde atfının hemen öncesinde anılan, tanınmayan (numarasız) ve ADI GEÇEN dış mevzuat:
# büyük harfle başlayan özel ad + kanun sözcüğü ("Toprak ve Tarım Reformu Kanununun", "Şikago Sözleşmesi").
# Büyük/küçük harfe duyarlı: kanunun kendi metnindeki çıplak "Kanunun 13 üncü maddesi" iç atıftır.
NAMED_EXT_LAW_BEFORE_RE = re.compile(
    r"\b[A-ZÇĞİÖŞÜ][\wçğıöşüâîû'’]*\s+"
    r"(?:Kanun\w*|Kararname\w*|Sözleşme\w*|Antlaşma\w*|Yönetmelik\w*|Tüzük\w*)\s*,?\s*$"
)
# "Aynı kanunun 4 üncü maddesi": önceki cümleye gönderen, bu cümlede çözümlenemeyen zamir
SAME_LAW_BEFORE_RE = re.compile(
    r"\baynı\s+(?:Kanun\w*|Kararname\w*|KHK\w*|Yönetmelik\w*|Tüzük\w*|Sözleşme\w*)\s*,?\s*$",
    re.IGNORECASE,
)
# Önceki dış norma işaret eden zamir ifadeleri ("anılan Kanunun 26 ncı maddesi")
ANAPHORA_BEFORE_RE = re.compile(
    r"\b(?:anılan|adı\s+geçen|söz\s+konusu|mezkur)\s+"
    r"(?:Kanun\w*|Kararname\w*|KHK\w*|Yönetmelik\w*|Tüzük\w*|Sözleşme\w*)\s*,?\s*$",
    re.IGNORECASE,
)
# Dış norm anılması ile madde atfı arasında bağı koparan yan cümle / kapsam işaretleri
CLAUSE_BREAK_RE = re.compile(
    r"kapsam(?:ında\w*|ına)|uyarınca|çerçevesinde|gereğince|hükümlerine\s+göre|"
    r"\bolmak\s+üzere\b|\bolup\b|;",
    re.IGNORECASE,
)
SELF_LAW_BEFORE_RE = re.compile(
    r"\bbu\s+(?:Kanun\w*|Kanun\s+Hükmünde\s+Kararname\w*|Kararname\w*|Cumhurbaşkanlığı\s+Kararname\w*"
    r"|Yönetmelik\w*|Sözleşme\w*|Tüzük\w*)\s*,?\s*$",
    re.IGNORECASE,
)


def refine_ext_norm_type(sent: str, m: "re.Match[str]") -> tuple[str, int]:
    """EXT_NORM_RE eşleşmesinin norm türünü başlık kapanışına ("... Hakkında Kanun/KHK") göre düzeltir.

    Başka bir "sayılı" ifadesine kadar uzanan başlıkta kapanış sözcüğü bulunursa onu (ve bitiş konumunu) döndürür.
    """
    window = sent[m.start(2) : m.start(2) + 220]
    nxt = re.search(r"\bsayılı\b", window, re.IGNORECASE)
    if nxt:
        window = window[: nxt.start()]
    tm = EXT_TITLE_TAIL_RE.search(window)
    if tm:
        return tm.group(1), m.start(2) + tm.end(1)
    return m.group(2), m.end()

# 3. Aralık madde: "48 inci ila 52 nci maddeleri"
RANGE_MADDE_RE = re.compile(
    r"\b(ek\s+geçici\s+|ek\s+|geçici\s+)?(\d{1,3})\s*"
    + ORD_SUFFIX
    + r"\s+ila\s+(\d{1,3})\s*"
    + ORD_SUFFIX
    + r"\s*madde\w*",
    re.IGNORECASE,
)

# 4. Çoklu madde: "48 inci ve 49 uncu maddeleri" veya "3, 5 ve 8 inci maddeleri"
MULTI_MADDE_RE = re.compile(
    r"\b(ek\s+geçici\s+|ek\s+|geçici\s+)?((?:\d{1,3}\s*"
    + ORD_SUFFIX
    + r"?\s*,\s*)*\d{1,3}\s*"
    + ORD_SUFFIX
    + r"?\s+ve\s+\d{1,3}\s*"
    + ORD_SUFFIX
    + r")\s*madde\w*",
    re.IGNORECASE,
)

# 5. Tekil madde (+ opsiyonel fıkra + opsiyonel bent)
SINGLE_MADDE_RE = re.compile(
    r"\b(ek\s+geçici\s+|ek\s+|geçici\s+|mükerrer\s+)?(\d{1,3}(?:/[A-ZÇĞİÖŞÜ])?)\s*"
    + r"(?:['’]?(?:inci|ıncı|nci|uncu|üncü|ncı)|\.)\s*madde\w*"
    + r"(?:(?:sinin|nin|sinde|nde|sine|ne|si|leri|lerinin)?\s*"
    + r"(birinci|ikinci|üçüncü|dördüncü|beşinci|altıncı|yedinci|sekizinci|dokuzuncu|onuncu|son|\d{1,2}\s*(?:['’]?(?:inci|ıncı|nci|uncu|üncü|ncı)|\.))\s*fıkra\w*)?"
    + r"(?:(?:sının|nın|sında|nda|sına|na|sı)?\s*\(?([a-zçğıöşüA-ZÇĞİÖŞÜ]|1?\d)\)?\s*(?:alt\s+)?bend\w*)?",
    re.IGNORECASE,
)

# 6. Göreli konum atıfları (aynı madde içi fıkra / bent)
REL_PREV_FIKRA_RE = re.compile(
    r"\b(yukarıdaki|bir\s+önceki)\s+fıkra\w*", re.IGNORECASE
)
REL_NEXT_FIKRA_RE = re.compile(
    r"\b(aşağıdaki|bir\s+sonraki)\s+fıkra\w*", re.IGNORECASE
)
REL_ORD_FIKRA_RE = re.compile(
    r"\b(birinci|ikinci|üçüncü|dördüncü|beşinci|altıncı|yedinci|sekizinci|dokuzuncu|onuncu|son)\s+fıkra\w*"
    r"(?:(?:sının|nın|sında|nda|sına|na|sı)?\s*\(?([a-zçğıöşüA-ZÇĞİÖŞÜ])\)?\s*(?:alt\s+)?bend\w*)?",
    re.IGNORECASE,
)
REL_THIS_MADDE_BENT_RE = re.compile(
    r"\b(?:bu|aynı)\s+(?:maddenin|fıkranın)\s*\(?([a-zçğıöşüA-ZÇĞİÖŞÜ])\)?\s*(?:alt\s+)?bend\w*",
    re.IGNORECASE,
)

# 7. Öz-norm işaretçileri ("bu Kanunun", "bu Cumhurbaşkanlığı Kararnamesinin")
SELF_NORM_RE = re.compile(
    r"\bbu\s+(?:Kanun\w*|Cumhurbaşkanlığı\s+Kararname\w*|Kararname\w*)\b",
    re.IGNORECASE,
)

# 8. Belirsiz göreli ifadeler (Adım 4B LLM incelemesi için)
AMBIGUOUS_REF_RE = re.compile(
    r"\b(?:"
    r"mezk[ûu]r\s+(?:Kanun\w*|madde\w*|fıkra\w*)"
    r"|anılan\s+(?:Kanun\w*|madde\w*|fıkra\w*|hükü?m\w*)"
    r"|söz\s+konusu\s+(?:Kanun\w*|madde\w*|fıkra\w*|hükü?m\w*)"
    r"|yukarıda\s+(?:belirtilen|sayılan|yazılı|zikredilen)\s+(?:madde\w*|fıkra\w*|bent\w*|hükü?m\w*|esas\w*)"
    r"|ilgili\s+(?:mevzuat|kanun\w*)"
    r"|diğer\s+kanun(?:lar\w*)?\s+hükümleri"
    r")\b",
    re.IGNORECASE,
)

# Cümle bölücü (Türkçe kısaltmalar ve noktalı tarih/sayılardan bölmez)
SENT_SPLIT_RE = re.compile(
    r"(?<!\bmd)(?<!\bvb)(?<!\bNo)(?<!\bT\.C)(?<!\bE)(?<!\bK)(?<!\d)\.(?:\s+|$)"
)


def split_sentences(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    parts = [p.strip() for p in SENT_SPLIT_RE.split(text) if p and p.strip()]
    return parts if parts else [text.strip()]


def build_alias_patterns(
    norms: list[dict[str, Any]],
) -> list[tuple[str, str, str, re.Pattern[str]]]:
    """16 gerçek norm + temel Türk kanunları için kanun adı → norm_id regex listesi."""
    patterns: list[tuple[str, str, str, re.Pattern[str]]] = []
    seen_norm_stems: set[tuple[str, str]] = set()

    # Önce bizim 16 normun adları (en uzun isim önce eşleşsin diye uzunluğa göre sırala)
    norm_entries: list[tuple[str, str, str, str]] = []
    for n in norms:
        ad = n["ad"]
        if len(ad) >= 12:
            # Sonundaki "Kanunu" / "Kararnamesi" ekini çekimli yakala
            stem = re.sub(r"Kanunu$", r"Kanun\\w*", re.escape(ad))
            stem = re.sub(r"Kararnamesi$", r"Kararname\\w*", stem)
            norm_entries.append((n["norm_id"], n["tur"], n["no"], r"\b" + stem))

    all_raw = norm_entries + WELL_KNOWN_ALIASES
    # Uzun ifadeleri önce dene ki kısmi eşleşme olmasın
    all_raw.sort(key=lambda x: len(x[3]), reverse=True)

    for nid, tur, no, pat_str in all_raw:
        key = (nid, pat_str)
        if key in seen_norm_stems:
            continue
        seen_norm_stems.add(key)
        patterns.append((nid, tur, no, re.compile(pat_str, re.IGNORECASE)))
    return patterns


def norm_type_from_word(word: str) -> str:
    low = tr_lower(word)
    if "cumhurbaşkanlığı" in low:
        return "CBK"
    if "hükmünde" in low or "khk" in low:
        return "KHK"
    return "KANUN"


def madde_tag_from_prefix(prefix: str | None) -> str:
    if not prefix:
        return "MADDE"
    low = tr_lower(prefix)
    if "ek" in low and "geçici" in low:
        return "EK_GECICI_MADDE"
    if "geçici" in low:
        return "GECICI_MADDE"
    if "ek" in low:
        return "EK_MADDE"
    if "mükerrer" in low:
        return "MUKERRER_MADDE"
    return "MADDE"


def parse_fikra_no(token: str | None) -> str | None:
    if not token:
        return None
    low = tr_lower(token.strip())
    if low == "son":
        return "SON"
    for w, num in ORDINAL_WORDS.items():
        if low.startswith(w):
            return str(num)
    m = re.match(r"(\d{1,2})", low)
    return m.group(1) if m else None


def classify_citation_type(
    sentence: str,
    span_start: int,
    span_end: int,
    source_is_transitional: bool,
    same_norm: bool,
    target_is_transitional: bool,
) -> tuple[str, str]:
    """Cümle bağlamından kural tabanlı atıf türü ve graf kenar türünü belirler."""
    if source_is_transitional and same_norm and not target_is_transitional:
        return "GECICI_UYGULAMA", "TRANSITIONAL_FOR"

    win_start = max(0, span_start - 90)
    win_end = min(len(sentence), span_end + 110)
    ctx = tr_lower(sentence[win_start:win_end])

    if re.search(
        r"\b(?:hariç|saklı\s+kalmak\s+kaydıyla|uygulanmaz|istisna|muaftır|tabi\s+değildir|kapsamı\s+dışındadır)\b",
        ctx,
    ):
        return "ISTISNA", "EXCEPTS"
    if re.search(
        r"\b(?:yönetmelik\w*|usul\s+ve\s+esaslar\w*|cumhurbaşkanınca\s+çıkarılacak|yetkilidir)\b",
        ctx,
    ):
        return "YETKI", "DELEGATES_TO"
    if re.search(
        r"\b(?:cezalandırılır|hapis\s+cezası|adl[iî]\s+para\s+cezası|idar[iî]\s+para\s+cezası|disiplin\s+cezası|yaptırım|ceza(?:lar[ıi]|sı)?\s+(?:uygulanır|verilir|hükümleri|ile\s+cezalandırılır))\b",
        ctx,
    ):
        return "YAPTIRIM", "SANCTIONS_BY"
    if re.search(
        r"\b(?:ifade\s+eder|anlamına\s+gelir|tanımlanan|olarak\s+tanımlan)\b",
        ctx,
    ):
        return "TANIM", "DEFINES_BY"
    return "YOLLAMA", "REFERS_TO"


def resolve_target_node(
    target_norm_id: str,
    madde_tag: str | None,
    madde_no: str | None,
    fikra_no: str | None,
    bent_no: str | None,
    real_norms: set[str],
    valid_nodes_by_norm: dict[str, set[str]],
    last_fikra_by_madde: dict[str, str],
    explicit_madde_id: str | None = None,
) -> tuple[str, str, bool, float, bool]:
    """Hedef bileşenleri kanonik ID'ye çözümler.

    Returns:
        (target_id, resolution_status, target_is_stub, confidence, needs_llm_review)
    """
    is_real_norm = target_norm_id in real_norms

    # Yalnızca Norm seviyesinde atıf
    if not madde_no and not explicit_madde_id:
        return (
            target_norm_id,
            "RESOLVED",
            not is_real_norm,
            0.95 if is_real_norm else 0.90,
            False,
        )

    m_id = explicit_madde_id or f"{target_norm_id}:{madde_tag or 'MADDE'}:{madde_no.upper()}"

    # Dış (stub) norm ise en spesifik hedef ID'yi stub olarak oluştur
    if not is_real_norm:
        tid = m_id
        if fikra_no and fikra_no != "SON":
            tid = f"{tid}:FIKRA:{fikra_no}"
            if bent_no:
                tid = f"{tid}:BENT:{tr_upper(bent_no)}"
        return tid, "RESOLVED_STUB", True, 0.90, False

    # Bizdeki 16 gerçek normdan biriyse valid_nodes_by_norm üzerinde doğrula!
    valid_set = valid_nodes_by_norm.get(target_norm_id, set())

    if m_id not in valid_set:
        # Madde numarası gerçek normda bulunamadı -> Norm'a düş ve LLM incelemesine al
        return target_norm_id, "PARTIAL_NORM_FALLBACK", False, 0.55, True

    if not fikra_no:
        if bent_no:
            # "X inci maddenin (a) bendi" (fıkra belirtilmemiş) -> bu maddenin altındaki bendi ara
            b_suffix = f":BENT:{tr_upper(bent_no)}"
            cand = [nid for nid in valid_set if nid.startswith(m_id + ":FIKRA:") and nid.endswith(b_suffix)]
            if len(cand) == 1:
                return cand[0], "RESOLVED", False, 0.92, False
            return m_id, "PARTIAL_MADDE_FALLBACK", False, 0.75, False
        return m_id, "RESOLVED", False, 0.95, False

    # "son fıkra" çözümü
    if fikra_no == "SON":
        last_f = last_fikra_by_madde.get(m_id)
        if last_f:
            if bent_no:
                b_id = f"{last_f}:BENT:{tr_upper(bent_no)}"
                if b_id in valid_set:
                    return b_id, "RESOLVED", False, 0.90, False
            return last_f, "RESOLVED", False, 0.90, False
        return m_id, "PARTIAL_MADDE_FALLBACK", False, 0.65, True

    f_id = f"{m_id}:FIKRA:{fikra_no}"
    if f_id in valid_set:
        if bent_no:
            b_id = f"{f_id}:BENT:{tr_upper(bent_no)}"
            if b_id in valid_set:
                return b_id, "RESOLVED", False, 0.95, False
            return f_id, "PARTIAL_FIKRA_FALLBACK", False, 0.75, False
        return f_id, "RESOLVED", False, 0.95, False

    # Fıkra numarası doğrulamada yoksa en azından doğru Madde'ye bağla
    return m_id, "PARTIAL_MADDE_FALLBACK", False, 0.70, False


def extract_citations_for_norm(
    norm: dict[str, Any],
    step2_doc: dict[str, Any],
    step3_doc: dict[str, Any],
    real_norms: set[str],
    valid_nodes_by_norm: dict[str, set[str]],
    last_fikra_by_madde: dict[str, str],
    alias_patterns: list[tuple[str, str, str, re.Pattern[str]]],
    stub_registry: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Tek bir mevzuatın tüm düğümlerinden deterministik atıfları çıkarır."""
    source_norm_id = norm["norm_id"]
    clean_texts: dict[str, str] = step3_doc["clean_texts"]

    madde_by_id = {m["id"]: m for m in step2_doc["maddes"]}
    fikra_by_id = {f["id"]: f for f in step2_doc["fikras"]}
    madde_has_fikra = {f["parent_id"] for f in step2_doc["fikras"]}

    # Taranacak düğümler (çift sayım yok: Bent + Fıkra + fıkrasız yürürlükte Madde)
    scan_nodes: list[tuple[dict[str, Any], str, str | None, int | None]] = []
    for m in step2_doc["maddes"]:
        if m["id"] not in madde_has_fikra and m["durum"] == "YURURLUKTE":
            scan_nodes.append((m, m["id"], None, None))
    for f in step2_doc["fikras"]:
        if f["durum"] == "YURURLUKTE":
            scan_nodes.append((f, f["parent_id"], f["id"], f["sira"]))
    for b in step2_doc["bents"]:
        if b["durum"] == "YURURLUKTE":
            parent_f = fikra_by_id.get(b["parent_id"])
            parent_m_id = parent_f["parent_id"] if parent_f else b["parent_id"]
            f_sira = parent_f["sira"] if parent_f else None
            scan_nodes.append((b, parent_m_id, b["parent_id"], f_sira))

    citations: list[dict[str, Any]] = []
    seq = 0

    def register_stub(nid: str, tur: str, no: str, observed_name: str) -> None:
        if nid in real_norms:
            return
        if nid not in stub_registry:
            stub_registry[nid] = {
                "norm_id": nid,
                "tur": tur,
                "no": no,
                "ad_observed": observed_name,
                "is_stub": True,
                "citation_count": 0,
                "cited_by_norms": set(),
            }
        stub_registry[nid]["citation_count"] += 1
        stub_registry[nid]["cited_by_norms"].add(source_norm_id)

    def add_citation(
        source_node: dict[str, Any],
        source_madde_id: str,
        target_id: str,
        target_norm_id: str,
        resolution_status: str,
        target_is_stub: bool,
        confidence: float,
        needs_llm: bool,
        atif_turu: str,
        edge_type: str,
        raw_match: str,
        sentence: str,
        method: str,
    ) -> None:
        nonlocal seq
        # Kendi düğümüne öz-atıfı (self-loop) kaydetme
        if target_id == source_node["id"]:
            return
        seq += 1
        citations.append(
            {
                "id": f"ATIF:{source_norm_id}:{seq}",
                "source_norm_id": source_norm_id,
                "source_node_id": source_node["id"],
                "source_madde_id": source_madde_id,
                "target_id": target_id,
                "target_norm_id": target_norm_id,
                "target_is_stub": target_is_stub,
                "atif_turu": atif_turu,
                "edge_type": edge_type,
                "resolution_status": resolution_status,
                "guven": confidence,
                "needs_llm_review": needs_llm,
                "method": method,
                "kaynak_sayfa": source_node["kaynak_sayfa"],
                "raw_match": raw_match,
                "context_sentence": sentence[:350],
            }
        )

    for node, cur_madde_id, cur_fikra_id, cur_fikra_sira in scan_nodes:
        text = clean_texts.get(node["id"], "")
        if not text:
            continue
        cur_madde = madde_by_id.get(cur_madde_id, {})
        src_is_trans = "GECICI" in (cur_madde.get("madde_turu") or "")

        for sent in split_sentences(text):
            # Bu cümlede yakalanan (norm_mentions) konumlarını topla
            # Her öğe: (start, end, norm_id, tur, no, matched_text)
            norm_mentions: list[tuple[int, int, str, str, str, str]] = []
            occupied_norm_spans: list[tuple[int, int]] = []

            def span_overlaps_any(s: int, e: int, spans: list[tuple[int, int]]) -> bool:
                return any(not (e <= a or s >= b) for a, b in spans)

            # A1) Çoklu sayılı kanun: "4734 ve 4735 sayılı kanunlar"
            for m in MULTI_NORM_RE.finditer(sent):
                tur = norm_type_from_word(m.group(3))
                for no_g in (m.group(1), m.group(2)):
                    nid = f"{tur}:{no_g}"
                    norm_mentions.append((m.start(), m.end(), nid, tur, no_g, m.group(0)))
                occupied_norm_spans.append((m.start(), m.end()))

            # A2) Tekil numaralı dış norm: "657 sayılı Devlet Memurları Kanunu"
            for m in EXT_NORM_RE.finditer(sent):
                if span_overlaps_any(m.start(), m.end(), occupied_norm_spans):
                    continue
                no_g = m.group(1)
                type_word, m_end = refine_ext_norm_type(sent, m)
                tur = norm_type_from_word(type_word)
                nid = f"{tur}:{no_g}"
                norm_mentions.append((m.start(), m_end, nid, tur, no_g, sent[m.start() : m_end]))
                occupied_norm_spans.append((m.start(), m_end))

            # A3) Numarasız kanun adı aliasları ("Türk Ceza Kanunu", "Anayasa"...)
            for nid, tur, no_g, pat in alias_patterns:
                for m in pat.finditer(sent):
                    if span_overlaps_any(m.start(), m.end(), occupied_norm_spans):
                        continue
                    # Kendi kanununun tam adını sadece referans olarak geçiyorsa bile kaydet (dış değil iç)
                    norm_mentions.append((m.start(), m.end(), nid, tur, no_g, m.group(0)))
                    occupied_norm_spans.append((m.start(), m.end()))

            # A4) Öz-norm reset noktaları ("bu Kanunun", "bu Cumhurbaşkanlığı Kararnamesinin")
            self_resets = [(m.start(), m.end()) for m in SELF_NORM_RE.finditer(sent)]

            # Yardımcı: cümlede pozisyon `pos` öncesindeki en yakın norm bağlamını bul
            norm_mentions.sort(key=lambda x: x[0])

            # (başlangıç, bitiş, norm_mentions indeksi): bir dış norma bağlanmış madde atıfları
            bound_article_spans: list[tuple[int, int, int]] = []

            def active_norm_at(pos: int) -> tuple[str, int | None]:
                """Pozisyon öncesinde en son anılan norm_id ve onun norm_mentions indeksini döndürür.

                Bir dış norm yalnızca (a) maddeye bitişik anıldıysa ("... sayılı Kanunun 5 inci maddesi") veya
                (b) aynı norma bağlı bir önceki madde atfından sonra kısa aralıkla zincirleniyorsa ("... 21 inci
                maddesinin (b) bendi ile 22 nci maddesi") geçerlidir. Cümlenin başında anılıp araya yan cümle
                girdikten sonra gelen iç madde atıfları dış norma kaçırılmaz.
                """
                last_self = max((e for s, e in self_resets if s < pos), default=-1)
                best_idx = None
                best_end = -1
                for idx, (s, e, nid, *_rest) in enumerate(norm_mentions):
                    if e <= pos + 2 and e > best_end:
                        best_end = e
                        best_idx = idx
                if best_idx is not None and best_end > last_self:
                    gap = sent[best_end:pos]
                    adjacent = len(gap) <= 15
                    chained = any(
                        bi == best_idx and be <= pos and pos - be <= 60 for _bs, be, bi in bound_article_spans
                    )
                    # "anılan Kanunun 26 ncı maddesi": zamir ifadesi önceki dış norma işaret eder
                    anaphora = ANAPHORA_BEFORE_RE.search(sent[max(0, pos - 40) : pos]) is not None
                    # Yalnızca arada açık bir yan cümle/kapsam işareti varsa bağı kopar
                    clause_break = CLAUSE_BREAK_RE.search(gap) is not None or len(gap) > 160
                    if adjacent or chained or anaphora or not clause_break:
                        return norm_mentions[best_idx][2], best_idx
                return source_norm_id, None

            def unrecognized_external_before(pos: int) -> bool:
                """Madde atfının hemen öncesinde tanınmayan bir dış mevzuat adı ("... Reformu Kanununun") var mı?"""
                pre = sent[max(0, pos - 80) : pos]
                if SELF_LAW_BEFORE_RE.search(pre):
                    return False
                return bool(
                    NAMED_EXT_LAW_BEFORE_RE.search(pre)
                    or SAME_LAW_BEFORE_RE.search(pre)
                    or ANAPHORA_BEFORE_RE.search(pre)
                )

            def emit_unresolved_external(s_pos: int, e_pos: int, raw_txt: str) -> None:
                """Adı geçen ama numarasız/tanınmayan dış mevzuat maddesi: yanlış iç hedef yerine LLM kuyruğuna."""
                at_tur, e_type = classify_citation_type(sent, s_pos, e_pos, src_is_trans, False, False)
                add_citation(
                    node,
                    cur_madde_id,
                    "UNRESOLVED",
                    "UNRESOLVED",
                    "UNRESOLVED",
                    False,
                    0.30,
                    True,
                    at_tur,
                    e_type,
                    raw_txt,
                    sent,
                    "unrecognized_external_norm_needs_llm",
                )

            used_norm_indices: set[int] = set()
            occupied_article_spans: list[tuple[int, int]] = []
            emitted_keys: set[tuple[str, str]] = set()

            def emit_resolved(
                t_norm: str,
                m_tag: str | None,
                m_no: str | None,
                f_no: str | None,
                b_no: str | None,
                s_pos: int,
                e_pos: int,
                raw_txt: str,
                method: str,
                explicit_madde_id: str | None = None,
            ) -> None:
                tid, status, is_stub, conf, needs_llm = resolve_target_node(
                    t_norm,
                    m_tag,
                    m_no,
                    f_no,
                    b_no,
                    real_norms,
                    valid_nodes_by_norm,
                    last_fikra_by_madde,
                    explicit_madde_id=explicit_madde_id,
                )
                key = (node["id"], tid)
                if key in emitted_keys:
                    return
                emitted_keys.add(key)
                target_is_trans = bool(m_tag and "GECICI" in m_tag)
                at_tur, e_type = classify_citation_type(
                    sent,
                    s_pos,
                    e_pos,
                    src_is_trans,
                    t_norm == source_norm_id,
                    target_is_trans,
                )
                add_citation(
                    node,
                    cur_madde_id,
                    tid,
                    t_norm,
                    status,
                    is_stub,
                    conf,
                    needs_llm,
                    at_tur,
                    e_type,
                    raw_txt,
                    sent,
                    method,
                )

            # B1) Aralık madde atıfları: "48 inci ila 52 nci maddeleri"
            for m in RANGE_MADDE_RE.finditer(sent):
                tag = madde_tag_from_prefix(m.group(1))
                n1, n2 = int(m.group(2)), int(m.group(3))
                if not (0 < n1 < n2 and (n2 - n1) <= 30):
                    continue
                t_norm, n_idx = active_norm_at(m.start())
                if n_idx is None and unrecognized_external_before(m.start()):
                    occupied_article_spans.append((m.start(), m.end()))
                    emit_unresolved_external(m.start(), m.end(), m.group(0))
                    continue
                if n_idx is not None:
                    used_norm_indices.add(n_idx)
                    bound_article_spans.append((m.start(), m.end(), n_idx))
                    _, _, nid, tur, no_g, obs = norm_mentions[n_idx]
                    register_stub(nid, tur, no_g, obs)
                occupied_article_spans.append((m.start(), m.end()))
                for k in range(n1, n2 + 1):
                    emit_resolved(
                        t_norm, tag, str(k), None, None, m.start(), m.end(), m.group(0), "regex_range_madde"
                    )

            # B2) Çoklu madde atıfları: "48 inci ve 49 uncu maddeleri"
            for m in MULTI_MADDE_RE.finditer(sent):
                if span_overlaps_any(m.start(), m.end(), occupied_article_spans):
                    continue
                tag = madde_tag_from_prefix(m.group(1))
                nums = re.findall(r"\b(\d{1,3})\b", m.group(2))
                if len(nums) < 2:
                    continue
                t_norm, n_idx = active_norm_at(m.start())
                if n_idx is None and unrecognized_external_before(m.start()):
                    occupied_article_spans.append((m.start(), m.end()))
                    emit_unresolved_external(m.start(), m.end(), m.group(0))
                    continue
                if n_idx is not None:
                    used_norm_indices.add(n_idx)
                    bound_article_spans.append((m.start(), m.end(), n_idx))
                    _, _, nid, tur, no_g, obs = norm_mentions[n_idx]
                    register_stub(nid, tur, no_g, obs)
                occupied_article_spans.append((m.start(), m.end()))
                for num in nums:
                    emit_resolved(
                        t_norm, tag, num, None, None, m.start(), m.end(), m.group(0), "regex_multi_madde"
                    )

            # B3) Tekil madde (+ fıkra + bent)
            for m in SINGLE_MADDE_RE.finditer(sent):
                if span_overlaps_any(m.start(), m.end(), occupied_article_spans):
                    continue
                tag = madde_tag_from_prefix(m.group(1))
                m_no = m.group(2)
                f_no = parse_fikra_no(m.group(3))
                b_no = m.group(4)
                t_norm, n_idx = active_norm_at(m.start())
                if n_idx is None and unrecognized_external_before(m.start()):
                    occupied_article_spans.append((m.start(), m.end()))
                    emit_unresolved_external(m.start(), m.end(), m.group(0))
                    continue
                if n_idx is not None:
                    used_norm_indices.add(n_idx)
                    bound_article_spans.append((m.start(), m.end(), n_idx))
                    _, _, nid, tur, no_g, obs = norm_mentions[n_idx]
                    register_stub(nid, tur, no_g, obs)
                occupied_article_spans.append((m.start(), m.end()))
                emit_resolved(
                    t_norm, tag, m_no, f_no, b_no, m.start(), m.end(), m.group(0), "regex_single_madde"
                )

            # B4) Madde eşleşmeyen norm atıfları (doğrudan Norm düzeyinde atıf: "657 sayılı Kanun hükümlerine tabidir")
            for idx, (s, e, nid, tur, no_g, obs) in enumerate(norm_mentions):
                if idx in used_norm_indices:
                    continue
                if nid == source_norm_id:
                    continue
                register_stub(nid, tur, no_g, obs)
                emit_resolved(
                    nid, None, None, None, None, s, e, obs, "regex_norm_level"
                )

            # C1) Göreli konum atıfları (aynı madde içi fıkra/bent — ISLENEMEYEN maddeler dahil exact cur_madde_id!)
            if cur_fikra_sira is not None and cur_madde_id:
                for m in REL_PREV_FIKRA_RE.finditer(sent):
                    if span_overlaps_any(m.start(), m.end(), occupied_article_spans):
                        continue
                    if cur_fikra_sira >= 2:
                        emit_resolved(
                            source_norm_id,
                            None,
                            None,
                            str(cur_fikra_sira - 1),
                            None,
                            m.start(),
                            m.end(),
                            m.group(0),
                            "relative_prev_fikra",
                            explicit_madde_id=cur_madde_id,
                        )

                for m in REL_NEXT_FIKRA_RE.finditer(sent):
                    if span_overlaps_any(m.start(), m.end(), occupied_article_spans):
                        continue
                    emit_resolved(
                        source_norm_id,
                        None,
                        None,
                        str(cur_fikra_sira + 1),
                        None,
                        m.start(),
                        m.end(),
                        m.group(0),
                        "relative_next_fikra",
                        explicit_madde_id=cur_madde_id,
                    )

                for m in REL_ORD_FIKRA_RE.finditer(sent):
                    if span_overlaps_any(m.start(), m.end(), occupied_article_spans):
                        continue
                    # "14 üncü maddenin beşinci ve altıncı fıkraları", "30 uncu maddesinin mülga birinci fıkrası":
                    # hemen önceki madde atfına ait kalan fıkra ifadesi, kaynak maddeye bağlanmaz.
                    prev_ends = [e for _s, e in occupied_article_spans if e <= m.start()]
                    if prev_ends:
                        gap = tr_lower(sent[max(prev_ends) : m.start()])
                        if len(gap) <= 100 and not re.search(r"\b(?:bu|aynı)\s+(?:madde|fıkra|bent)", gap):
                            continue
                    f_no = parse_fikra_no(m.group(1))
                    b_no = m.group(2)
                    if f_no:
                        emit_resolved(
                            source_norm_id,
                            None,
                            None,
                            f_no,
                            b_no,
                            m.start(),
                            m.end(),
                            m.group(0),
                            "relative_ord_fikra",
                            explicit_madde_id=cur_madde_id,
                        )

                for m in REL_THIS_MADDE_BENT_RE.finditer(sent):
                    if span_overlaps_any(m.start(), m.end(), occupied_article_spans):
                        continue
                    b_no = m.group(1)
                    f_no = str(cur_fikra_sira) if "fıkranın" in tr_lower(m.group(0)) else None
                    emit_resolved(
                        source_norm_id,
                        None,
                        None,
                        f_no,
                        b_no,
                        m.start(),
                        m.end(),
                        m.group(0),
                        "relative_this_bent",
                        explicit_madde_id=cur_madde_id,
                    )

            # D) Belirsiz göreli atıflar -> Adım 4B (LLM) inceleme kuyruğu
            for m in AMBIGUOUS_REF_RE.finditer(sent):
                if span_overlaps_any(m.start(), m.end(), occupied_article_spans) or span_overlaps_any(
                    m.start(), m.end(), occupied_norm_spans
                ):
                    continue
                at_tur, e_type = classify_citation_type(
                    sent, m.start(), m.end(), src_is_trans, False, False
                )
                add_citation(
                    node,
                    cur_madde_id,
                    "UNRESOLVED",
                    "UNRESOLVED",
                    "UNRESOLVED",
                    False,
                    0.30,
                    True,
                    at_tur,
                    e_type,
                    m.group(0),
                    sent,
                    "ambiguous_needs_llm",
                )

    # İstatistikler
    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    needs_llm_cnt = 0
    internal_cnt = 0
    cross_16_cnt = 0
    stub_cnt = 0
    for c in citations:
        by_type[c["atif_turu"]] = by_type.get(c["atif_turu"], 0) + 1
        by_status[c["resolution_status"]] = by_status.get(c["resolution_status"], 0) + 1
        if c["needs_llm_review"]:
            needs_llm_cnt += 1
        if c["target_is_stub"]:
            stub_cnt += 1
        elif c["target_norm_id"] == source_norm_id:
            internal_cnt += 1
        elif c["target_norm_id"] in real_norms:
            cross_16_cnt += 1

    return {
        "norm_id": source_norm_id,
        "file_id": norm["file_id"],
        "stats": {
            "total_citations": len(citations),
            "internal_same_norm": internal_cnt,
            "cross_among_16_norms": cross_16_cnt,
            "external_stub_citations": stub_cnt,
            "needs_llm_review": needs_llm_cnt,
            "by_type": by_type,
            "by_status": by_status,
        },
        "citations": citations,
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    real_norms = {n["norm_id"] for n in norms}

    # Tüm 16 normun geçerli düğüm ID'lerini önceden yükle (çapraz norm doğrulaması için)
    step2_by_fid: dict[str, dict[str, Any]] = {}
    valid_nodes_by_norm: dict[str, set[str]] = {}
    last_fikra_by_madde: dict[str, str] = {}

    for n in norms:
        fid = n["file_id"]
        d2 = json.loads((STEP2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        step2_by_fid[fid] = d2
        vset = {n["norm_id"]} | {
            x["id"]
            for x in (
                d2["kisims"] + d2["bolums"] + d2["maddes"] + d2["fikras"] + d2["bents"]
            )
        }
        valid_nodes_by_norm[n["norm_id"]] = vset
        for f in d2["fikras"]:
            last_fikra_by_madde[f["parent_id"]] = f["id"]

    alias_patterns = build_alias_patterns(norms)
    stub_registry: dict[str, dict[str, Any]] = {}
    summary: list[dict[str, Any]] = []

    for n in norms:
        fid = n["file_id"]
        d2 = step2_by_fid[fid]
        d3 = json.loads((STEP3_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        res = extract_citations_for_norm(
            n,
            d2,
            d3,
            real_norms,
            valid_nodes_by_norm,
            last_fikra_by_madde,
            alias_patterns,
            stub_registry,
        )
        out_path = OUT_DIR / f"{fid}.json"
        out_path.write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        st = res["stats"]
        summary.append({"norm_id": res["norm_id"], "file_id": fid, **st})
        print(
            f"[OK] {res['norm_id']:11} | tot={st['total_citations']:4} "
            f"| ic={st['internal_same_norm']:4} | capraz16={st['cross_among_16_norms']:3} "
            f"| dis_stub={st['external_stub_citations']:3} | llm_bekleyen={st['needs_llm_review']:3}"
        )

    # Dış stub normlarını sıklığa göre sıralayıp kaydet
    stubs_list = []
    for s in sorted(stub_registry.values(), key=lambda x: (-x["citation_count"], x["norm_id"])):
        stubs_list.append(
            {
                **s,
                "cited_by_norms": sorted(s["cited_by_norms"]),
            }
        )
    STUB_OUT_PATH.write_text(
        json.dumps(stubs_list, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    tot = sum(s["total_citations"] for s in summary)
    tot_ic = sum(s["internal_same_norm"] for s in summary)
    tot_16 = sum(s["cross_among_16_norms"] for s in summary)
    tot_stub = sum(s["external_stub_citations"] for s in summary)
    tot_llm = sum(s["needs_llm_review"] for s in summary)
    print(
        f"\nToplam 16 mevzuat -> Atıf={tot} (iç={tot_ic}, 16-arası={tot_16}, dış_stub={tot_stub}, "
        f"LLM bekleyen={tot_llm} [%{100*tot_llm/max(1,tot):.1f}]) | Benzersiz dış stub norm={len(stubs_list)}"
    )


if __name__ == "__main__":
    main()
