"""Adım 5A – Kurumlar (Varlık Tekilleştirme), Kanuni Kavramlar ve Deontik Görev/Yetki (ASSIGNS).

Adım 2 (`data/step2_hierarchy/*.json`) ve Adım 3 (`data/step3_amendments/*.json`,
temiz metinler `clean_texts`) çıktılarından tamamen deterministik olarak:
  1. Kanonik `Kurum` düğümlerini ve Varlık Tekilleştirme (Entity Resolution)
     eşlemelerini (eski/yeni adlar, çekimli biçimler, kanun içi kısaltmalar:
     ör. 5202'de "Makam" -> Millî Savunma Bakanlığı, CBK:7'de "Başkanlık" -> SSB),
  2. Tarihsel kurum halefiyet kenarlarını (`SUCCEEDED_BY`, ör. Bakanlar Kurulu -> Cumhurbaşkanı),
  3. Deontik görev/yetki/yasak kenarlarını (`ASSIGNS {tur: YETKI | YUKUMLULUK | YASAK}`),
  4. Tüm `Tanımlar` maddelerinden resmî hukuki `Kavram` düğümlerini ve `DEFINES` kenarlarını,
  5. 16 mevzuat genelinde bu kurum ve kavramların geçtiği düğümlere `MENTIONS` kenarlarını

çıkarır.

Çıktı:
  - `data/step5_entities/kurumlar.json`
  - `data/step5_entities/kavramlar.json`
  - `data/step5_entities/relations.json` (`ASSIGNS`, `DEFINES`, `MENTIONS`, `SUCCEEDED_BY`)
  - `data/step5_entities/_summary.json`
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
STEP3_DIR = ROOT_DIR / "data" / "step3_amendments"
OUT_DIR = ROOT_DIR / "data" / "step5_entities"

TR_LOWER_MAP = str.maketrans("IİÇĞÖŞÜÂÎÛ", "ıiçğöşüâîû")
TR_ASCII_MAP = str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU")


def tr_lower(s: str) -> str:
    return s.translate(TR_LOWER_MAP).lower()


def to_canonical_slug(s: str) -> str:
    t = s.translate(TR_ASCII_MAP).upper()
    t = re.sub(r"[^A-Z0-9]+", "_", t).strip("_")
    return t[:64]


# Kanonik Kamu Kurumları + Varlık Tekilleştirme (Entity Resolution) sözlüğü
# Her giriş: (kurum_id, kanonik_ad, kategori, eski_adlar, regex_desenleri, norm_scoped_aliases)
CANONICAL_INSTITUTIONS: list[dict[str, Any]] = [
    {
        "id": "KURUM:CUMHURBASKANI",
        "ad": "Cumhurbaşkanı / Cumhurbaşkanlığı",
        "kategori": "YURUTME",
        "eski_adlar": ["Bakanlar Kurulu", "Başbakanlık"],
        # "Cumhurbaşkanlığı Kararnamesi" ve "Cumhurbaşkanlığı Strateji ve Bütçe Başkanlığı" bir norm türü / başka kurumdur
        "patterns": [
            r"\bCumhurbaşkan(?:ı|lığı(?!\s+(?:Kararname|Strateji\s+ve\s+Bütçe))|ınca|ının|ına|ından"
            r"|lık(?!\s+Kararname))\w*\b"
        ],
    },
    {
        "id": "KURUM:BAKANLAR_KURULU",
        "ad": "Bakanlar Kurulu (Mülga - 703 KHK öncesi)",
        "kategori": "YURUTME_TARIHSEL",
        "eski_adlar": [],
        "patterns": [r"\bBakanlar\s+Kurul\w*\b"],
        "succeeded_by": ("KURUM:CUMHURBASKANI", "KHK:703"),
    },
    {
        "id": "KURUM:TBMM",
        "ad": "Türkiye Büyük Millet Meclisi",
        "kategori": "YASAMA",
        "eski_adlar": [],
        "patterns": [r"\bTürkiye\s+Büyük\s+Millet\s+Meclis\w*\b", r"\bTBMM(?:'\w+|’\w+)?\b"],
    },
    {
        "id": "KURUM:SAVUNMA_SANAYII_BASKANLIGI",
        "ad": "Savunma Sanayii Başkanlığı",
        "kategori": "SAVUNMA",
        "eski_adlar": [
            "Savunma Sanayii Müsteşarlığı",
            "Savunma Sanayii Geliştirme ve Destekleme İdaresi Başkanlığı",
        ],
        "patterns": [
            r"\bSavunma\s+Sanayi[iî]?\s+Başkanlığ\w*\b",
            r"\bSavunma\s+Sanayi[iî]?\s+Başkan\w*\b",
            r"\bSavunma\s+Sanayi[iî]?\s+Müsteşarlığ\w*\b",
            r"\bSavunma\s+Sanayi[iî]?\s+Müsteşar\w*\b",
            r"\bSavunma\s+Sanayi[iî]?\s+Geliştirme\s+ve\s+Destekleme\s+İdaresi\s+Başkanlığ\w*\b",
        ],
        "norm_scoped_patterns": {
            "CBK:7": [r"\bBaşkanlığ\w*\b", r"\bBaşkanlık\b"],
            "KANUN:3238": [r"\bMüsteşarlığ\w*\b", r"\bMüsteşarlık\b", r"\bBaşkanlığ\w*\b"],
        },
    },
    {
        "id": "KURUM:SAVUNMA_SANAYII_ICRA_KOMITESI",
        "ad": "Savunma Sanayii İcra Komitesi",
        "kategori": "SAVUNMA",
        "eski_adlar": [],
        "patterns": [r"\b(?:Savunma\s+Sanayi[iî]?\s+)?İcra\s+Komite\w*\b"],
        "norm_scoped_patterns": {"CBK:7": [r"\bKomite(?:nin|ye|si|ce)?\b"]},
    },
    {
        "id": "KURUM:MILLI_SAVUNMA_BAKANLIGI",
        "ad": "Millî Savunma Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": ["Savunma Sanayii Milli Güvenlik Makamı"],
        "patterns": [
            r"\bMill[iî]\s+Savunma\s+Bakanlığ\w*\b",
            r"\bMill[iî]\s+Savunma\s+Bakan\w*\b",
            r"\bSavunma\s+Sanayi[iî]?\s+Mill[iî]\s+Güvenlik\s+Makam\w*\b",
        ],
        "norm_scoped_patterns": {"KANUN:5202": [r"\bMakam(?:a|ın|ca|dan|ı)?\b"]},
    },
    {
        "id": "KURUM:GENELKURMAY_BASKANLIGI",
        "ad": "Genelkurmay Başkanlığı",
        "kategori": "SAVUNMA",
        "eski_adlar": [],
        "patterns": [r"\bGenelkurmay\s+Başkanlığ\w*\b", r"\bGenelkurmay\s+Başkan\w*\b"],
    },
    {
        "id": "KURUM:TSK",
        "ad": "Türk Silahlı Kuvvetleri",
        "kategori": "SAVUNMA",
        "eski_adlar": [],
        "patterns": [r"\bTürk\s+Sil[aâ]hlı\s+Kuvvetler\w*\b"],
    },
    {
        "id": "KURUM:MIT",
        "ad": "Millî İstihbarat Teşkilâtı Başkanlığı",
        "kategori": "GUVENLIK",
        "eski_adlar": ["Millî İstihbarat Teşkilâtı Müsteşarlığı"],
        "patterns": [r"\bMill[iî]\s+İstihbarat\s+Teşkil[aâ]t\w*(?:\s+(?:Müsteşarlığ|Başkanlığ)\w*)?\b"],
    },
    {
        "id": "KURUM:ICISLERI_BAKANLIGI",
        "ad": "İçişleri Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": [],
        "patterns": [r"\bİçişleri\s+Bakanlığ\w*\b", r"\bİçişleri\s+Bakan\w*\b"],
    },
    {
        "id": "KURUM:JANDARMA_GENEL_KOMUTANLIGI",
        "ad": "Jandarma Genel Komutanlığı",
        "kategori": "GUVENLIK",
        "eski_adlar": [],
        "patterns": [r"\bJandarma\s+Genel\s+Komutanlığ\w*\b"],
    },
    {
        "id": "KURUM:SAHIL_GUVENLIK_KOMUTANLIGI",
        "ad": "Sahil Güvenlik Komutanlığı",
        "kategori": "GUVENLIK",
        "eski_adlar": [],
        "patterns": [r"\bSahil\s+Güvenlik\s+Komutanlığ\w*\b"],
    },
    {
        "id": "KURUM:EMNIYET_GENEL_MUDURLUGU",
        "ad": "Emniyet Genel Müdürlüğü",
        "kategori": "GUVENLIK",
        "eski_adlar": [],
        "patterns": [r"\bEmniyet\s+Genel\s+Müdürlüğ\w*\b"],
    },
    {
        "id": "KURUM:HAZINE_VE_MALIYE_BAKANLIGI",
        "ad": "Hazine ve Maliye Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": ["Maliye Bakanlığı", "Hazine Müsteşarlığı", "Maliye ve Gümrük Bakanlığı"],
        "patterns": [
            r"\bHazine\s+ve\s+Maliye\s+Bakanlığ\w*\b",
            r"\bHazine\s+ve\s+Maliye\s+Bakan\w*\b",
            r"\bMaliye(?:\s+ve\s+Gümrük)?\s+Bakanlığ\w*\b",
            r"\bMaliye\s+Bakan\w*\b",
            r"\bHazine\s+Müsteşarlığ\w*\b",
        ],
    },
    {
        "id": "KURUM:DISISLERI_BAKANLIGI",
        "ad": "Dışişleri Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": [],
        "patterns": [r"\bDışişleri\s+Bakanlığ\w*\b", r"\bDışişleri\s+Bakan\w*\b"],
    },
    {
        "id": "KURUM:ULASTIRMA_VE_ALTYAPI_BAKANLIGI",
        "ad": "Ulaştırma ve Altyapı Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": ["Ulaştırma Bakanlığı", "Ulaştırma, Denizcilik ve Haberleşme Bakanlığı"],
        "patterns": [
            r"\bUlaştırma(?:,\s*Denizcilik)?\s+ve\s+(?:Altyapı|Haberleşme)\s+Bakanlığ\w*\b",
            r"\bUlaştırma\s+Bakanlığ\w*\b",
            r"\bUlaştırma\s+Bakan\w*\b",
        ],
    },
    {
        "id": "KURUM:SHGM",
        "ad": "Sivil Havacılık Genel Müdürlüğü",
        "kategori": "KURUM",
        "eski_adlar": [],
        "patterns": [r"\bSivil\s+Havacılık\s+Genel\s+Müdürlüğ\w*\b"],
    },
    {
        "id": "KURUM:MILLI_EGITIM_BAKANLIGI",
        "ad": "Millî Eğitim Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": [],
        "patterns": [r"\bMill[iî]\s+Eğitim\s+Bakanlığ\w*\b"],
    },
    {
        "id": "KURUM:ADALET_BAKANLIGI",
        "ad": "Adalet Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": [],
        "patterns": [r"\bAdalet\s+Bakanlığ\w*\b"],
    },
    {
        "id": "KURUM:SAGLIK_BAKANLIGI",
        "ad": "Sağlık Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": [],
        "patterns": [r"\bSağlık(?:\s+ve\s+Sosyal\s+Yardım)?\s+Bakanlığ\w*\b"],
    },
    {
        "id": "KURUM:SANAYI_VE_TEKNOLOJI_BAKANLIGI",
        "ad": "Sanayi ve Teknoloji Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": ["Sanayi ve Ticaret Bakanlığı", "Bilim, Sanayi ve Teknoloji Bakanlığı"],
        "patterns": [
            r"\b(?:Bilim,\s*)?Sanayi\s+ve\s+(?:Teknoloji|Ticaret)\s+Bakanlığ\w*\b",
        ],
    },
    {
        "id": "KURUM:CEVRE_SEHIRCILIK_BAKANLIGI",
        "ad": "Çevre, Şehircilik ve İklim Değişikliği Bakanlığı",
        "kategori": "BAKANLIK",
        "eski_adlar": ["Bayındırlık ve İskân Bakanlığı", "Çevre ve Şehircilik Bakanlığı"],
        "patterns": [
            r"\bÇevre(?:,)?\s+(?:ve\s+)?Şehircilik(?:\s+ve\s+İklim\s+Değişikliği)?\s+Bakanlığ\w*\b",
            r"\bBayındırlık(?:\s+ve\s+İsk[aâ]n)?\s+Bakanlığ\w*\b",
        ],
    },
    {
        "id": "KURUM:KAMU_IHALE_KURUMU",
        "ad": "Kamu İhale Kurumu",
        "kategori": "DUZENLEYICI_KURUM",
        "eski_adlar": [],
        "patterns": [r"\bKamu\s+İhale\s+Kurum\w*\b"],
    },
    {
        "id": "KURUM:KAMU_IHALE_KURULU",
        "ad": "Kamu İhale Kurulu",
        "kategori": "DUZENLEYICI_KURUM",
        "eski_adlar": [],
        "patterns": [r"\bKamu\s+İhale\s+Kurul\w*\b"],
    },
    {
        "id": "KURUM:SAYISTAY",
        "ad": "Sayıştay",
        "kategori": "YARGI_DENETIM",
        "eski_adlar": [],
        "patterns": [r"\bSayıştay\w*\b"],
    },
    {
        "id": "KURUM:DANISTAY",
        "ad": "Danıştay",
        "kategori": "YARGI_DENETIM",
        "eski_adlar": [],
        "patterns": [r"\bDanıştay\w*\b"],
    },
    {
        "id": "KURUM:ANAYASA_MAHKEMESI",
        "ad": "Anayasa Mahkemesi",
        "kategori": "YARGI_DENETIM",
        "eski_adlar": [],
        "patterns": [r"\bAnayasa\s+Mahkeme\w*\b"],
    },
    {
        "id": "KURUM:DEVLET_PERSONEL_BASKANLIGI",
        "ad": "Devlet Personel Başkanlığı (Mülga)",
        "kategori": "KURUM_TARIHSEL",
        "eski_adlar": ["Devlet Personel Dairesi"],
        "patterns": [r"\bDevlet\s+Personel\s+(?:Başkanlığ|Daires)\w*\b"],
    },
    {
        "id": "KURUM:STRATEJI_VE_BUTCE_BASKANLIGI",
        "ad": "Cumhurbaşkanlığı Strateji ve Bütçe Başkanlığı",
        "kategori": "KURUM",
        "eski_adlar": ["Devlet Planlama Teşkilatı Müsteşarlığı", "Kalkınma Bakanlığı"],
        "patterns": [
            r"\bStrateji\s+ve\s+Bütçe\s+Başkanlığ\w*\b",
            r"\bDevlet\s+Planlama\s+Teşkil[aâ]t\w*\b",
            r"\bKalkınma\s+Bakanlığ\w*\b",
        ],
    },
    {
        "id": "KURUM:YOK",
        "ad": "Yükseköğretim Kurulu",
        "kategori": "KURUM",
        "eski_adlar": [],
        "patterns": [r"\bYükseköğretim\s+Kurul\w*\b"],
    },
    {
        "id": "KURUM:IC_DENETIM_KOORDINASYON_KURULU",
        "ad": "İç Denetim Koordinasyon Kurulu",
        "kategori": "KURUM",
        "eski_adlar": [],
        "patterns": [r"\bİç\s+Denetim\s+Koordinasyon\s+Kurul\w*\b"],
    },
    {
        "id": "KURUM:TUIK",
        "ad": "Türkiye İstatistik Kurumu",
        "kategori": "KURUM",
        "eski_adlar": ["Devlet İstatistik Enstitüsü"],
        "patterns": [
            r"\bTürkiye\s+İstatistik\s+Kurum\w*\b",
            r"\bDevlet\s+İstatistik\s+Enstitü\w*\b",
        ],
    },
    {
        "id": "KURUM:TCMB",
        "ad": "Türkiye Cumhuriyet Merkez Bankası",
        "kategori": "KURUM",
        "eski_adlar": [],
        "patterns": [r"\b(?:Türkiye\s+Cumhuriyet\s+)?Merkez\s+Banka\w*\b"],
    },
    {
        "id": "KURUM:NATO_MERKEZ_KURULU",
        "ad": "Kuzey Atlantik Andlaşması Merkez Kurulu Başkanlığı",
        "kategori": "SAVUNMA",
        "eski_adlar": [],
        "patterns": [r"\bKuzey\s+Atlantik\s+Andlaşması\s+Merkez\s+Kurulu(?:\s+Başkanlığ\w*)?\b"],
    },
]

# Deontik kalıplar (YETKI / YUKUMLULUK / YASAK)
DEONTIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "YASAK",
        re.compile(
            r"\b(?:yapamaz\w*|edemez\w*|alamaz\w*|veremez\w*|bulunamaz\w*|çalışamaz\w*|"
            r"yasaktır|yasaklan\w*|men\s+edilir|görev\s+alamaz\w*)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "YETKI",
        re.compile(
            r"\b(?:yetkilidir|yetkisine\s+haiz|yetkisini\s+devredebilir|karar\s+al(?:ır|mak)|"
            r"izin\s+ver(?:ir|meye)|onay(?:ı|ıyla|ına)\s+(?:ile|bağlı)|belirlemeye\s+yetkili|"
            r"düzenlemeler\s+yapabilir|teşkilat\w*\s+kurmaya\s+yetkili|yürütür|"
            r"(?:iznine|onayına|ruhsatına|müsaadesine)\s+tabidir)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "YUKUMLULUK",
        re.compile(
            r"\b(?:yükümlüdür|zorundadır|mecburdur|sorumludur|görevlidir|görevleri\s+aşağıda|"
            r"bildirmekle\s+yükümlü|uymak\s+zorunda|yerine\s+getir(?:ir|mekle)|"
            # "iznine tabidir" bir yükümlülük değil izin/yetki ilişkisidir (YETKI'de ele alınır)
            r"(?<!iznine\s)(?<!onayına\s)(?<!ruhsatına\s)(?<!müsaadesine\s)tabidir)\b",
            re.IGNORECASE,
        ),
    ),
]

# "1211 sayılı Türkiye Cumhuriyet Merkez Bankası Kanununa tabidir": kanun adındaki kurum adı özne değildir
LAW_NAME_MASK_RE = re.compile(
    r"\b\d{1,4}\s+sayılı\s+[^,;.]{0,90}?(?:Kanun|KHK|Kararname|Yönetmelik|Tüzük)\w*",
    re.IGNORECASE,
)


def assign_deontic_subjects(
    sent: str,
    compiled_insts: list[dict[str, Any]],
    norm_id: str,
) -> set[tuple[str, str]]:
    """Her deontik yüklemin öznesini bulur: yüklemden önceki en yakın kurum anılması.

    Cümledeki diğer kurumlar (tamlayan/nesne) yetki, yükümlülük veya yasak almaz. Kanun adları maskelenir;
    yüklemle kurum arasında ';' veya 200 karakterden uzun bir mesafe varsa bağ kurulmaz.
    """
    masked = LAW_NAME_MASK_RE.sub(lambda m: " " * len(m.group(0)), sent)
    mentions: list[tuple[int, int, str]] = []
    for ci in compiled_insts:
        pats = ci["global"] + ci["scoped"].get(norm_id, [])
        for p in pats:
            for m in p.finditer(masked):
                mentions.append((m.start(), m.end(), ci["id"]))
    if not mentions:
        return set()
    pairs: set[tuple[str, str]] = set()
    for d_tur, d_pat in DEONTIC_PATTERNS:
        for dm in d_pat.finditer(masked):
            before = [x for x in mentions if x[1] <= dm.start()]
            if not before:
                continue
            _s, e, kid = max(before, key=lambda x: x[1])
            gap = masked[e : dm.start()]
            if ";" in gap or len(gap) > 200:
                continue
            pairs.add((kid, d_tur))
    return pairs

SENT_SPLIT_RE = re.compile(
    r"(?<!\bmd)(?<!\bvb)(?<!\bNo)(?<!\bT\.C)(?<!\bE)(?<!\bK)(?<!\d)\.(?:\s+|$)"
)


def split_sentences(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    parts = [p.strip() for p in SENT_SPLIT_RE.split(text) if p and p.strip()]
    return parts if parts else [text.strip()]


def extract_statutory_concepts(
    norms: list[dict[str, Any]],
    step2_by_fid: dict[str, dict[str, Any]],
    step3_by_fid: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Tüm Tanımlar maddelerinden resmî hukuki Kavram düğümleri ve DEFINES kenarları çıkarır."""
    concepts: dict[str, dict[str, Any]] = {}
    defines_edges: list[dict[str, Any]] = []

    def_pattern = re.compile(r"^([A-ZÇĞİÖŞÜa-zçğıöşüâîû0-9\s,\-()]{2,80}?)\s*[:;]\s*(.{12,})$")

    for n in norms:
        fid = n["file_id"]
        d2 = step2_by_fid[fid]
        ct = step3_by_fid[fid]["clean_texts"]
        tanim_madde_ids = {
            m["id"]
            for m in d2["maddes"]
            if re.search(r"tanım|deyim|terimler", tr_lower(m.get("baslik") or "")) and m["durum"] == "YURURLUKTE"
        }
        if not tanim_madde_ids:
            continue

        # Bu maddelerin altındaki bentler ve fıkralar
        fikra_by_id = {f["id"]: f for f in d2["fikras"]}
        candidates: list[dict[str, Any]] = []
        for b in d2["bents"]:
            pf = fikra_by_id.get(b["parent_id"])
            if pf and pf["parent_id"] in tanim_madde_ids and b["durum"] == "YURURLUKTE":
                candidates.append(b)
        for f in d2["fikras"]:
            if f["parent_id"] in tanim_madde_ids and f["durum"] == "YURURLUKTE":
                # Lead-in satırını atla ("Bu Kanunun uygulanmasında;")
                has_bents = any(b["parent_id"] == f["id"] for b in d2["bents"])
                if not has_bents:
                    candidates.append(f)

        for node in candidates:
            txt = ct.get(node["id"], node["metin"]).strip()
            if not txt or tr_lower(txt).startswith(("bu kanun", "bu cumhurbaşkanlığı")):
                continue
            # '"Türk Hava Sahası" terimi: ...' gibi tırnaklı tanımlar: iki noktadan önceki kısımdaki tırnaklar atılır
            head, sep, tail = txt.partition(":")
            if sep and len(head) <= 100:
                txt = re.sub(r"[\"“”„]+", "", head).strip() + ":" + tail
            m = def_pattern.match(txt)
            if not m:
                continue
            raw_term = re.sub(r"\s*\([^)]*\)", "", m.group(1)).strip(" ,.-–")
            raw_term = re.sub(r"[\"“”„]+", "", raw_term)
            raw_term = re.sub(r"\s+(?:terimi|tabiri|deyimi|kavramı|ifadesi)$", "", raw_term).strip(" ,.-–")
            definition = m.group(2).strip()
            # Çok kısa/anlamsız veya uzun cümleleri ele
            if len(raw_term) < 3 or len(raw_term.split()) > 8:
                continue
            cid = f"KAVRAM:{to_canonical_slug(raw_term)}"
            if cid not in concepts:
                concepts[cid] = {
                    "id": cid,
                    "ad": raw_term,
                    "tanimlar": [],
                    "defined_in_norms": [],
                    "mention_count": 0,
                }
            concepts[cid]["tanimlar"].append(
                {
                    "norm_id": n["norm_id"],
                    "node_id": node["id"],
                    "tanim": definition[:400],
                }
            )
            if n["norm_id"] not in concepts[cid]["defined_in_norms"]:
                concepts[cid]["defined_in_norms"].append(n["norm_id"])

            defines_edges.append(
                {
                    "source_id": node["id"],
                    "target_id": cid,
                    "edge_type": "DEFINES",
                    "norm_id": n["norm_id"],
                }
            )

    return concepts, defines_edges


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))

    step2_by_fid: dict[str, dict[str, Any]] = {}
    step3_by_fid: dict[str, dict[str, Any]] = {}
    for n in norms:
        fid = n["file_id"]
        step2_by_fid[fid] = json.loads((STEP2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        step3_by_fid[fid] = json.loads((STEP3_DIR / f"{fid}.json").read_text(encoding="utf-8"))

    # 1. Kanuni kavramları çıkar (Tanımlar maddelerinden)
    concepts, defines_edges = extract_statutory_concepts(norms, step2_by_fid, step3_by_fid)

    # Kavram arama desenleri (en az 5 karakterli, çok genel tek kelimeler hariç — gürültüyü önler)
    STOP_SINGLE_CONCEPTS = {
        "mal", "kira", "fon", "kurul", "kurum", "idare", "bakan", "başkan", "komite",
        "başkanlık", "iş", "hizmet", "yapım", "ihale", "istekli", "aday", "tedarikçi",
        "gider", "gelir", "bütçe", "borç", "hazine", "kayıt",
    }
    concept_patterns: list[tuple[str, re.Pattern[str]]] = []
    for cid, cobj in concepts.items():
        term = cobj["ad"]
        if len(term) < 5:
            continue
        if len(term.split()) == 1 and tr_lower(term) in STOP_SINGLE_CONCEPTS:
            continue
        # Çok kelimeli veya özgül tek kelimeli hukuki terimler için sınır eşleşmesi
        pat = re.compile(r"\b" + re.escape(term) + r"\w*", re.IGNORECASE)
        concept_patterns.append((cid, pat))

    # 2. Kurum desenlerini derle
    compiled_insts: list[dict[str, Any]] = []
    kurum_nodes: dict[str, dict[str, Any]] = {}
    succeeded_edges: list[dict[str, Any]] = []

    for inst in CANONICAL_INSTITUTIONS:
        compiled_global = [re.compile(p, re.IGNORECASE) for p in inst["patterns"]]
        compiled_scoped = {
            nid: [re.compile(p, re.IGNORECASE) for p in plist]
            for nid, plist in inst.get("norm_scoped_patterns", {}).items()
        }
        compiled_insts.append(
            {
                "id": inst["id"],
                "global": compiled_global,
                "scoped": compiled_scoped,
            }
        )
        kurum_nodes[inst["id"]] = {
            "id": inst["id"],
            "ad": inst["ad"],
            "kategori": inst["kategori"],
            "eski_adlar": inst["eski_adlar"],
            "mention_count": 0,
            "assign_count": 0,
            "norms": set(),
        }
        if "succeeded_by" in inst:
            tgt_id, via_norm = inst["succeeded_by"]
            succeeded_edges.append(
                {
                    "source_id": inst["id"],
                    "target_id": tgt_id,
                    "edge_type": "SUCCEEDED_BY",
                    "via_norm_id": via_norm,
                }
            )

    # 3. Tüm 16 mevzuat düğümlerinde MENTIONS ve ASSIGNS çıkar
    assigns_edges: list[dict[str, Any]] = []
    mentions_kurum_edges: list[dict[str, Any]] = []
    mentions_kavram_edges: list[dict[str, Any]] = []

    seen_assigns: set[tuple[str, str, str]] = set()
    seen_mkurum: set[tuple[str, str]] = set()
    seen_mkavram: set[tuple[str, str]] = set()

    for n in norms:
        norm_id = n["norm_id"]
        fid = n["file_id"]
        d2 = step2_by_fid[fid]
        ct = step3_by_fid[fid]["clean_texts"]
        madde_has_fikra = {f["parent_id"] for f in d2["fikras"]}

        scan_nodes = (
            [m for m in d2["maddes"] if m["id"] not in madde_has_fikra and m["durum"] == "YURURLUKTE"]
            + [f for f in d2["fikras"] if f["durum"] == "YURURLUKTE"]
            + [b for b in d2["bents"] if b["durum"] == "YURURLUKTE"]
        )

        for node in scan_nodes:
            nid_node = node["id"]
            text = ct.get(nid_node, "")
            if not text:
                continue

            # Kurum tespiti (cümle bazlı deontik ASSIGNS + düğüm bazlı MENTIONS)
            for sent in split_sentences(text):
                matched_kurums: list[str] = []
                for ci in compiled_insts:
                    kid = ci["id"]
                    pats = ci["global"] + ci["scoped"].get(norm_id, [])
                    if any(p.search(sent) for p in pats):
                        matched_kurums.append(kid)

                if not matched_kurums:
                    continue

                for kid in matched_kurums:
                    kurum_nodes[kid]["norms"].add(norm_id)
                    if (nid_node, kid) not in seen_mkurum:
                        seen_mkurum.add((nid_node, kid))
                        kurum_nodes[kid]["mention_count"] += 1
                        mentions_kurum_edges.append(
                            {
                                "source_id": nid_node,
                                "target_id": kid,
                                "edge_type": "MENTIONS",
                                "norm_id": norm_id,
                            }
                        )

                # Deontik kip: yalnızca yüklemin ÖZNESİ olan kuruma yetki / yükümlülük / yasak atanır
                for kid, d_tur in sorted(assign_deontic_subjects(sent, compiled_insts, norm_id)):
                    akey = (nid_node, kid, d_tur)
                    if akey not in seen_assigns:
                        seen_assigns.add(akey)
                        kurum_nodes[kid]["assign_count"] += 1
                        assigns_edges.append(
                            {
                                "source_id": nid_node,
                                "target_id": kid,
                                "edge_type": "ASSIGNS",
                                "tur": d_tur,
                                "norm_id": norm_id,
                                "context_sentence": sent[:260],
                            }
                        )

            # Kavram MENTIONS tespiti
            for cid, cpat in concept_patterns:
                if cpat.search(text):
                    if (nid_node, cid) not in seen_mkavram:
                        seen_mkavram.add((nid_node, cid))
                        concepts[cid]["mention_count"] += 1
                        mentions_kavram_edges.append(
                            {
                                "source_id": nid_node,
                                "target_id": cid,
                                "edge_type": "MENTIONS",
                                "norm_id": norm_id,
                            }
                        )

    # Çıktıları kaydet (yalnızca en az 1 kez geçen kurumlar)
    active_kurums = []
    for k in sorted(kurum_nodes.values(), key=lambda x: (-x["mention_count"], x["id"])):
        if k["mention_count"] > 0:
            active_kurums.append({**k, "norms": sorted(k["norms"])})

    kavram_list = sorted(concepts.values(), key=lambda x: (-x["mention_count"], x["id"]))

    by_deontic: dict[str, int] = {}
    for e in assigns_edges:
        by_deontic[e["tur"]] = by_deontic.get(e["tur"], 0) + 1

    summary = {
        "kurum_count": len(active_kurums),
        "kavram_count": len(kavram_list),
        "defines_edges": len(defines_edges),
        "assigns_edges": len(assigns_edges),
        "assigns_by_type": by_deontic,
        "mentions_kurum_edges": len(mentions_kurum_edges),
        "mentions_kavram_edges": len(mentions_kavram_edges),
        "succeeded_by_edges": len(succeeded_edges),
        "top_10_kurum": [
            {"id": k["id"], "ad": k["ad"], "mentions": k["mention_count"], "assigns": k["assign_count"]}
            for k in active_kurums[:10]
        ],
        "top_10_kavram": [
            {"id": c["id"], "ad": c["ad"], "mentions": c["mention_count"], "defined_in": c["defined_in_norms"]}
            for c in kavram_list[:10]
        ],
    }

    (OUT_DIR / "kurumlar.json").write_text(
        json.dumps(active_kurums, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "kavramlar.json").write_text(
        json.dumps(kavram_list, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "relations.json").write_text(
        json.dumps(
            {
                "ASSIGNS": assigns_edges,
                "DEFINES": defines_edges,
                "MENTIONS_KURUM": mentions_kurum_edges,
                "MENTIONS_KAVRAM": mentions_kavram_edges,
                "SUCCEEDED_BY": succeeded_edges,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (OUT_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("=== ADIM 5A TAMAMLANDI ===")
    print(f"  Kanonik Kurum: {len(active_kurums)} | Kanuni Kavram: {len(kavram_list)}")
    print(f"  ASSIGNS: {len(assigns_edges)} ({by_deontic})")
    print(f"  DEFINES: {len(defines_edges)} | MENTIONS_KURUM: {len(mentions_kurum_edges)} | MENTIONS_KAVRAM: {len(mentions_kavram_edges)}")
    print("\n  En sık 8 Kurum:")
    for k in active_kurums[:8]:
        print(f"    {k['id']:36} | mentions={k['mention_count']:3} | assigns={k['assign_count']:3} | norms={len(k['norms'])}")
    print("\n  En sık 8 Kavram:")
    for c in kavram_list[:8]:
        print(f"    {c['id']:36} | mentions={c['mention_count']:3} | defined_in={c['defined_in_norms']}")


if __name__ == "__main__":
    main()
