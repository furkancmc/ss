"""Adım 3 – Dipnot, Satır İçi Değişiklik Etiketi ve Yürürlük Tablosu Ayrıştırma.

Üç kaynaktan yapısal `Degisiklik` kayıtları ve graf kenarları üretir:
  1. Kanal A (`inline`): Madde/Fıkra/Bent içindeki (Değişik / Ek / Mülga / İptal /
     Yeniden düzenleme / Aynen kabul) parantez etiketleri.
  2. Kanal B (`footnote`): Adım 0'da ayrılan 746 dipnotun `[FN:n]` ve
     `title_footnotes` üzerinden en özgül hedef düğüme bağlanması ve ayrıştırılması.
  3. Kanal C (`amendment_table`): Adım 0'daki 42 `Yürürlüğe Giriş Tarihi` tablosunun
     satır bazlı ayrıştırılması.

Ayrıca Adım 4 (Atıf Çıkarımı) için satır içi değişiklik parantezleri temizlenmiş
düğüm metinlerini (`clean_texts`) ayrı sözlük olarak üretir.

Çıktı: `data/step3_amendments/<file_id>.json` + `data/step3_amendments/_summary.json`
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP0_DIR = ROOT_DIR / "data" / "step0_parsed"
STEP1_PATH = ROOT_DIR / "data" / "step1_norms.json"
STEP2_DIR = ROOT_DIR / "data" / "step2_hierarchy"
OUT_DIR = ROOT_DIR / "data" / "step3_amendments"

TR_LOWER_MAP = str.maketrans("IİÇĞÖŞÜÂÎÛ", "ıiçğöşüâîû")


def tr_lower(s: str) -> str:
    return s.translate(TR_LOWER_MAP).lower()


def parse_tr_date(date_str: str | None) -> str | None:
    if not date_str:
        return None
    m = re.search(r"(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4})", date_str)
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31 and 1920 <= year <= 2035):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


# Satır içi değişiklik parantez kalıbı
INLINE_ANNOTATION_RE = re.compile(
    r"\(\s*(?:"
    r"Değişik"
    # "Ek" yalnızca ayırıcıyla (":" / "-") birlikte değişiklik etiketidir; "(Ekonometrici)",
    # "(Ek gösterge dahil)" gibi hukuk metni parantezleri etiket sayılmaz.
    r"|Ek(?:\s+(?:fıkra|cümle|bent|ibare|madde|paragraf|cetvel|tablo))?(?=\s*[:\-–])"
    r"|Mülga(?:\s+(?:birinci|ikinci|üçüncü|dördüncü|beşinci|son)?\s*(?:fıkra|cümle|bent|ibare|paragraf))?"
    r"|İptal(?:\s*:|\s+edilmiştir)?"
    r"|Yeniden\s+düzenleme"
    r"|Yürürlükten\s+kaldırıl\w+"
    # Sıra sözcüğüyle başlayan etiketler: "(Son fıkra Mülga: ...)", "(Üçüncü fıkra İptal: ...)"
    r"|(?:Birinci|İkinci|Üçüncü|Dördüncü|Beşinci|Altıncı|Yedinci|Sekizinci|Dokuzuncu|Onuncu|Son)"
    r"(?:\s*(?:,|ve)\s*\w+)?\s+(?:fıkra\w*|cümle\w*|bent\w*|ibare\w*|paragraf\w*)\s*:?\s*(?:Mülga|İptal)"
    r")\s*[:\-–]?[^)]{3,450}\)",
    re.IGNORECASE,
)

# Değiştiren mevzuat ayrıştırma kalıpları
AYM_EK_RE = re.compile(
    r"E\.?\s*:?\s*(\d{4}/\d+)\s*[,;\s\-]+K\.?\s*:?\s*(\d{4}/\d+)",
    re.IGNORECASE,
)
KHK_SHORT_RE = re.compile(
    r"KHK\s*[-/]\s*(\d{1,4})(?:\s*/\s*(\d+(?:/[A-Z])?)\s*md\.?)?",
    re.IGNORECASE,
)
KHK_LONG_RE = re.compile(
    r"(\d{1,4})\s+sayılı\s+(?:KHK|Kanun\s+Hükmünde\s+Kararname)",
    re.IGNORECASE,
)
CBK_LONG_RE = re.compile(
    r"(\d{1,4})\s+(?:sayılı|numaralı)\s+Cumhurbaşkanlığı\s+Kararname",
    re.IGNORECASE,
)
KANUN_LONG_RE = re.compile(
    r"(\d{3,4})\s+sayılı\s+(?:[A-ZÇĞİÖŞÜa-zçğıöşü\s]{0,80}?Kanun|Kanun)",
    re.IGNORECASE,
)
# Kısa biçim: "11/2/2014-6519/46 md." veya "13/2/2011 - 6111/117 md." veya "31/7/1970 - 1327/2 md."
SHORT_LAW_MD_RE = re.compile(
    r"(?:\d{1,2}[./]\d{1,2}[./]\d{4}\s*[-–]\s*)(\d{3,4})(?:\s*/\s*(\d+(?:\s*/\s*[A-Z])?|Ek\s*\d+|Geçici\s*\d+))?",
    re.IGNORECASE,
)
BKK_RE = re.compile(
    r"(\d{2,4}/\d{3,6})\s+sayılı\s+Bakanlar\s+Kurulu\s+Karar",
    re.IGNORECASE,
)
MD_LONG_RE = re.compile(
    r"(\d+|ek\s+\d+|geçici\s+\d+)\s*(?:inci|ıncı|nci|uncu|üncü|ncı|'?[ıiuü]nc[ıiuü])?\s*maddesi",
    re.IGNORECASE,
)


def classify_action(text: str, is_footnote: bool = False) -> tuple[str, str]:
    """İşlem türünü (islem_turu, edge_type) döndürür."""
    low = tr_lower(text)
    if re.match(r"^\s*aynen\s+kabul", low):
        return "AYNEN_KABUL", "RATIFIED_BY"
    if re.match(r"^\s*değiştirilerek\s+kabul", low):
        return "DEGISIKLIK", "AMENDED_BY"
    if re.match(r"^\s*mülga|^\s*yürürlükten\s+kaldır", low):
        return "ILGA", "REPEALED_BY"
    if re.match(r"^\s*iptal", low) or ("anayasa mahkemesi" in low and "iptal" in low):
        return "IPTAL", "ANNULLED_BY"
    if re.match(r"^\s*ek(?:\s|:|-|–)", low):
        return "EKLEME", "ADDED_BY"
    if re.match(r"^\s*değişik|^\s*yeniden\s+düzenleme", low):
        return "DEGISIKLIK", "AMENDED_BY"

    if is_footnote:
        if "iptal edil" in low or ("anayasa mahkemesi" in low and "iptal" in low):
            return "IPTAL", "ANNULLED_BY"
        if "yürürlükten kaldırıl" in low or "metinden çıkarıl" in low or "mülga" in low:
            return "ILGA", "REPEALED_BY"
        if "değiştirilmiştir" in low or "şeklinde değiştiril" in low:
            return "DEGISIKLIK", "AMENDED_BY"
        # Saf ekleme ("... ibaresi eklenmiştir") değiştirme sayılmasın: eklenmiştir kontrolü "ibaresi"nden önce
        if "eklenmiştir" in low or "ilave edil" in low:
            return "EKLEME", "ADDED_BY"
        if "ibaresi" in low:
            return "DEGISIKLIK", "AMENDED_BY"
        return "ACIKLAMA", "HAS_FOOTNOTE"

    if "mülga" in low or "yürürlükten kaldır" in low:
        return "ILGA", "REPEALED_BY"
    if "iptal" in low:
        return "IPTAL", "ANNULLED_BY"
    return "DEGISIKLIK", "AMENDED_BY"


def parse_amending_instrument(text: str) -> dict[str, Any]:
    """Metinden değiştiren mevzuat/karar kimliğini (tür, no, norm_id, madde, tarih) çıkarır."""
    tarih = parse_tr_date(text)
    deg_tur = "UNKNOWN"
    deg_no: str | None = None
    deg_norm_id: str | None = None
    deg_madde: str | None = None

    # 1. Anayasa Mahkemesi kararı
    aym_m = AYM_EK_RE.search(text)
    # Değiştirilen metnin kendisi "Anayasa Mahkemesi ..." içerebilir (ör. 'Anayasa Mahkemesi Basın
    # Müşavirliğine' ibaresi). Gerçek bir kanun/KHK/CBK kimliği varsa AYM kararı sayma.
    _has_real_instrument = bool(
        KHK_LONG_RE.search(text) or CBK_LONG_RE.search(text) or KANUN_LONG_RE.search(text) or KHK_SHORT_RE.search(text)
    )
    _aym_words = "anayasa mahkeme" in tr_lower(text)
    if aym_m or (_aym_words and not _has_real_instrument):
        deg_tur = "AYM"
        if aym_m:
            e_no, k_no = aym_m.group(1), aym_m.group(2)
            deg_no = f"E.{e_no}, K.{k_no}"
            deg_norm_id = f"AYM:{e_no}:{k_no}"
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": None,
            "tarih": tarih,
        }

    # 2. Cumhurbaşkanlığı Kararnamesi
    cbk_m = CBK_LONG_RE.search(text)
    if cbk_m:
        deg_tur = "CBK"
        deg_no = cbk_m.group(1)
        deg_norm_id = f"CBK:{deg_no}"
        md_m = MD_LONG_RE.search(text[cbk_m.end() :])
        if md_m:
            deg_madde = re.sub(r"\s+", " ", md_m.group(1)).strip()
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": deg_madde,
            "tarih": tarih,
        }

    # 3. KHK (kısa veya uzun)
    khk_s = KHK_SHORT_RE.search(text)
    if khk_s:
        deg_tur = "KHK"
        deg_no = khk_s.group(1)
        deg_norm_id = f"KHK:{deg_no}"
        deg_madde = khk_s.group(2)
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": deg_madde,
            "tarih": tarih,
        }
    khk_l = KHK_LONG_RE.search(text)
    if khk_l:
        deg_tur = "KHK"
        deg_no = khk_l.group(1)
        deg_norm_id = f"KHK:{deg_no}"
        md_m = MD_LONG_RE.search(text[khk_l.end() :])
        if md_m:
            deg_madde = re.sub(r"\s+", " ", md_m.group(1)).strip()
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": deg_madde,
            "tarih": tarih,
        }

    # 4. Bakanlar Kurulu Kararı
    bkk_m = BKK_RE.search(text)
    if bkk_m:
        deg_tur = "BKK"
        deg_no = bkk_m.group(1)
        deg_norm_id = f"BKK:{deg_no}"
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": None,
            "tarih": tarih,
        }

    # 5. Kanun (uzun: "6519 sayılı Kanunun 46 ncı maddesiyle")
    kl = KANUN_LONG_RE.search(text)
    if kl:
        deg_tur = "KANUN"
        deg_no = kl.group(1)
        deg_norm_id = f"KANUN:{deg_no}"
        md_m = MD_LONG_RE.search(text[kl.end() :])
        if md_m:
            deg_madde = re.sub(r"\s+", " ", md_m.group(1)).strip()
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": deg_madde,
            "tarih": tarih,
        }

    # 6. Kanun (kısa: "11/2/2014-6519/46 md.")
    ks = SHORT_LAW_MD_RE.search(text)
    if ks:
        deg_tur = "KANUN"
        deg_no = ks.group(1)
        deg_norm_id = f"KANUN:{deg_no}"
        deg_madde = ks.group(2)
        return {
            "degistiren_tur": deg_tur,
            "degistiren_no": deg_no,
            "degistiren_norm_id": deg_norm_id,
            "degistiren_madde": deg_madde,
            "tarih": tarih,
        }

    return {
        "degistiren_tur": deg_tur,
        "degistiren_no": deg_no,
        "degistiren_norm_id": deg_norm_id,
        "degistiren_madde": deg_madde,
        "tarih": tarih,
    }


def parse_table_instrument(cell_text: str) -> dict[str, Any]:
    """Yürürlük tablosunun 1. sütunundaki değiştiren bilgisini (ör. '5635', 'KHK/703', 'AYM...') çözer."""
    t = re.sub(r"\s+", " ", cell_text).strip()
    if not t:
        return parse_amending_instrument("")
    if re.fullmatch(r"\d{3,4}", t):
        return {
            "degistiren_tur": "KANUN",
            "degistiren_no": t,
            "degistiren_norm_id": f"KANUN:{t}",
            "degistiren_madde": None,
            "tarih": None,
        }
    m_khk = re.fullmatch(r"KHK\s*[-/]\s*(\d{1,4})", t, re.IGNORECASE)
    if m_khk:
        no = m_khk.group(1)
        return {
            "degistiren_tur": "KHK",
            "degistiren_no": no,
            "degistiren_norm_id": f"KHK:{no}",
            "degistiren_madde": None,
            "tarih": None,
        }
    m_cbk = re.fullmatch(r"CBK\s*[-/]\s*(\d{1,4})", t, re.IGNORECASE)
    if m_cbk:
        no = m_cbk.group(1)
        return {
            "degistiren_tur": "CBK",
            "degistiren_no": no,
            "degistiren_norm_id": f"CBK:{no}",
            "degistiren_madde": None,
            "tarih": None,
        }
    return parse_amending_instrument(t)


# Bileşik satır içi parantez bölücü: AYM kararlarındaki "E.: 2024/85; K.: 2024/229"
# içindeki noktalı virgülü bölmez!
COMPOUND_SPLIT_RE = re.compile(r";\s*(?!\s*K\.?\s*:?\s*\d{4}/)", re.IGNORECASE)


def split_sequential_fn_digits(digits: str, target_label: str) -> bool:
    """'1011', '202122', '123' gibi bitişik üst simge dizisinin target_label içerip içermediğini kontrol eder."""
    if digits == target_label:
        return True
    if not digits.isdigit() or not target_label.isdigit() or len(digits) <= len(target_label):
        return False
    # Ardışık sayı ayrıştırması dene (n, n+1, n+2, ...)
    for start_len in range(1, min(4, len(digits))):
        n = int(digits[:start_len])
        if n == 0:
            continue
        seq_parts = [str(n)]
        cur = start_len
        while cur < len(digits):
            nxt = str(n + 1)
            if digits.startswith(nxt, cur):
                seq_parts.append(nxt)
                cur += len(nxt)
                n += 1
            else:
                break
        if cur == len(digits) and len(seq_parts) >= 2 and target_label in seq_parts:
            return True
    return False


def strip_inline_annotations(text: str) -> str:
    """Adım 4 atıf çıkarımı için satır içi değişiklik parantezlerini temizler."""
    cleaned = INLINE_ANNOTATION_RE.sub("", text)
    cleaned = re.sub(r"\[FN:\d+\]", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def resolve_footnote_target(
    fn: dict[str, Any],
    norm: dict[str, Any],
    step2_doc: dict[str, Any],
) -> tuple[str, str]:
    """Bir dipnotu (label, page) bilgisinden en özgül hedef düğüme eşler.

    Returns:
        (target_node_id, match_method)
    """
    label = fn["label"]
    page = fn["page"]
    norm_id = norm["norm_id"]

    # 1. Sayfa 1 başlık dipnotu mu?
    if page == 1 and label in norm.get("title_footnotes", []):
        return norm_id, "title_footnote"

    # 2. En özgül düğüm katmanı: Bent -> Fıkra -> Madde (aynı sayfa veya ±1 sayfa taşma)
    for page_delta in (0, -1, 1):
        target_p = page + page_delta
        for layer_name in ("bents", "fikras", "maddes"):
            for node in step2_doc[layer_name]:
                if node["kaynak_sayfa"] <= target_p <= node["bitis_sayfa"]:
                    fn_refs = node.get("fn_refs", [])
                    if label in fn_refs:
                        return node["id"], f"{layer_name[:-1]}_exact_p{page_delta:+d}"
                    for ref in fn_refs:
                        if split_sequential_fn_digits(ref, label):
                            return node["id"], f"{layer_name[:-1]}_merged_p{page_delta:+d}"

    # 3. 4+ basamaklı bitişik üst simgeler (örn. '1011', '202122', '242526') metne yapışık kaldıysa yakala
    for page_delta in (0, -1, 1):
        target_p = page + page_delta
        for layer_name in ("bents", "fikras", "maddes"):
            for node in step2_doc[layer_name]:
                if node["kaynak_sayfa"] <= target_p <= node["bitis_sayfa"]:
                    txt = (node.get("baslik") or "") + " " + (node.get("metin") or "")
                    for m in re.finditer(r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü\.\)\"’”])(\d{4,9})(?!\d)", txt):
                        if split_sequential_fn_digits(m.group(1), label):
                            return node["id"], f"{layer_name[:-1]}_glued_p{page_delta:+d}"

    # 4. Tüm kanunda benzersiz tek bir [FN:label] eşleşmesi varsa (çok sayfalı dipnot taşması)
    for layer_name in ("bents", "fikras", "maddes"):
        matches = [
            node["id"]
            for node in step2_doc[layer_name]
            if label in node.get("fn_refs", [])
            or any(split_sequential_fn_digits(r, label) for r in node.get("fn_refs", []))
        ]
        if len(matches) == 1:
            return matches[0], f"{layer_name[:-1]}_global_unique"

    # 5. Aynı sayfada yalnızca tek bir Madde varsa ve dipnot "bu madde / bu fıkra / bu bent" diyorsa ona bağla
    page_maddes = [
        m["id"]
        for m in step2_doc["maddes"]
        if m["kaynak_sayfa"] <= page <= m["bitis_sayfa"]
    ]
    if len(page_maddes) == 1 and re.search(
        r"\bbu\s+(?:madde|fıkra|ben[td]|alt\s+ben[td]|tanım|hük[üm]|hükm|sınıf|cetvel)", tr_lower(fn["text"])
    ):
        return page_maddes[0], "single_madde_on_page"

    return norm_id, "norm_fallback"


def process_norm_amendments(
    norm: dict[str, Any],
    step0_doc: dict[str, Any],
    step2_doc: dict[str, Any],
) -> dict[str, Any]:
    """Tek bir mevzuatın tüm 3 kanaldan değişiklik kayıtlarını çıkarır."""
    norm_id = norm["norm_id"]
    events: list[dict[str, Any]] = []
    clean_texts: dict[str, str] = {}
    seq = 0

    def next_id(channel: str) -> str:
        nonlocal seq
        seq += 1
        return f"DEG:{norm_id}:{channel.upper()}:{seq}"

    # ------------------------------------------------------------------
    # KANAL A: Satır içi parantez etiketleri (çift saymadan en özgül düğümde)
    # ------------------------------------------------------------------
    madde_has_fikra = {f["parent_id"] for f in step2_doc["fikras"]}

    # 1) Maddeler: yalnızca degisiklik_notu VEYA fıkrasız (Mülga/İptal) maddelerin metni
    for m in step2_doc["maddes"]:
        clean_texts[m["id"]] = strip_inline_annotations(m["metin"])
        sources_to_scan: list[str] = []
        if m.get("degisiklik_notu"):
            sources_to_scan.append(m["degisiklik_notu"])
        if m["id"] not in madde_has_fikra and m["metin"]:
            if not m.get("degisiklik_notu") or m["metin"].strip() != m["degisiklik_notu"].strip():
                sources_to_scan.append(m["metin"])

        for src_text in sources_to_scan:
            for match in INLINE_ANNOTATION_RE.finditer(src_text):
                raw_paren = match.group(0)
                inner = raw_paren[1:-1].strip()
                # Noktalı virgülle ayrılmış bileşik kayıtları böl (AYM E.; K. hariç!)
                for sub in [s.strip() for s in COMPOUND_SPLIT_RE.split(inner) if s.strip()]:
                    islem_turu, edge_type = classify_action(sub, is_footnote=False)
                    inst = parse_amending_instrument(sub)
                    events.append(
                        {
                            "id": next_id("inline"),
                            "norm_id": norm_id,
                            "target_node_id": m["id"],
                            "source_channel": "inline",
                            "islem_turu": islem_turu,
                            "edge_type": edge_type,
                            **inst,
                            "kaynak_sayfa": m["kaynak_sayfa"],
                            "raw_text": sub,
                        }
                    )

    # 2) Fıkralar ve Bentler
    for node in step2_doc["fikras"] + step2_doc["bents"]:
        clean_texts[node["id"]] = strip_inline_annotations(node["metin"])
        for match in INLINE_ANNOTATION_RE.finditer(node["metin"]):
            raw_paren = match.group(0)
            inner = raw_paren[1:-1].strip()
            for sub in [s.strip() for s in COMPOUND_SPLIT_RE.split(inner) if s.strip()]:
                islem_turu, edge_type = classify_action(sub, is_footnote=False)
                inst = parse_amending_instrument(sub)
                events.append(
                    {
                        "id": next_id("inline"),
                        "norm_id": norm_id,
                        "target_node_id": node["id"],
                        "source_channel": "inline",
                        "islem_turu": islem_turu,
                        "edge_type": edge_type,
                        **inst,
                        "kaynak_sayfa": node["kaynak_sayfa"],
                        "raw_text": sub,
                    }
                )

    inline_count = len(events)

    # ------------------------------------------------------------------
    # KANAL B: Dipnotlar (Adım 0 footnotes -> en özgül düğüme eşleme)
    # ------------------------------------------------------------------
    fn_matched_specific = 0
    fn_fallback = 0
    for fn in step0_doc.get("footnotes", []):
        target_id, match_method = resolve_footnote_target(fn, norm, step2_doc)
        if match_method == "norm_fallback":
            fn_fallback += 1
        else:
            fn_matched_specific += 1

        islem_turu, edge_type = classify_action(fn["text"], is_footnote=True)
        inst = parse_amending_instrument(fn["text"])
        events.append(
            {
                "id": next_id("fn"),
                "norm_id": norm_id,
                "target_node_id": target_id,
                "source_channel": "footnote",
                "footnote_id": fn["id"],
                "footnote_label": fn["label"],
                "match_method": match_method,
                "islem_turu": islem_turu,
                "edge_type": edge_type,
                **inst,
                "kaynak_sayfa": fn["page"],
                "raw_text": fn["text"],
            }
        )

    footnote_count = len(events) - inline_count

    # ------------------------------------------------------------------
    # KANAL C: Yürürlüğe Giriş / Değişiklik Listesi Tabloları
    # ------------------------------------------------------------------
    table_events_count = 0
    last_col0 = ""  # dikey birleştirilmiş hücre: alt satırlarda boş gelen değiştiren kanun üst satırdan miras alınır
    for tbl in step0_doc.get("tables", []):
        if not tbl.get("is_amendment_table"):
            continue
        rows = tbl.get("rows", [])
        # İlk satır başlık, sonraki satırlar veri
        # Devam sayfası tablosunda başlık satırı yoktur: ilk satır veridir
        data_rows = rows if tbl.get("is_amendment_continuation") else rows[1:]
        for row in data_rows:
            if not row or not any(c.strip() for c in row):
                continue
            col0 = row[0].strip() if len(row) > 0 else ""
            col1 = row[1].strip() if len(row) > 1 else ""
            col2 = row[2].strip() if len(row) > 2 else ""
            if col0:
                last_col0 = col0
            elif col1 or col2:
                col0 = last_col0

            # Başlık tekrarı (çok sayfalı tablolarda yeni sayfada başlık tekrar eder)
            if "değiştiren kanun" in tr_lower(col0) or "yürürlüğe giriş" in tr_lower(col2):
                continue
            if not col0 and not col1:
                continue

            inst = parse_table_instrument(col0)
            yururluk_tarihi = parse_tr_date(col2)
            if inst["tarih"] is None:
                inst["tarih"] = yururluk_tarihi

            islem_turu = "IPTAL" if inst["degistiren_tur"] == "AYM" else "DEGISIKLIK"
            edge_type = "ANNULLED_BY" if islem_turu == "IPTAL" else "AMENDED_BY"

            events.append(
                {
                    "id": next_id("tbl"),
                    "norm_id": norm_id,
                    "target_node_id": norm_id,
                    "source_channel": "amendment_table",
                    "table_id": tbl["table_id"],
                    "islem_turu": islem_turu,
                    "edge_type": edge_type,
                    **inst,
                    "yururluk_tarihi": yururluk_tarihi,
                    "etkilenen_maddeler_raw": col1,
                    "kaynak_sayfa": tbl["page"],
                    "raw_text": " | ".join(row),
                }
            )
            table_events_count += 1

    # Değiştiren dış mevzuat özeti (benzersiz norm_id'ler)
    unique_amenders = sorted(
        {e["degistiren_norm_id"] for e in events if e.get("degistiren_norm_id")}
    )
    resolved_inst = sum(1 for e in events if e.get("degistiren_norm_id"))

    return {
        "norm_id": norm_id,
        "file_id": norm["file_id"],
        "stats": {
            "total_events": len(events),
            "inline_events": inline_count,
            "footnote_events": footnote_count,
            "footnote_matched_specific": fn_matched_specific,
            "footnote_fallback": fn_fallback,
            "table_events": table_events_count,
            "resolved_instrument_events": resolved_inst,
            "unique_amending_instruments": len(unique_amenders),
            "clean_text_nodes": len(clean_texts),
        },
        "unique_amenders": unique_amenders,
        "events": events,
        "clean_texts": clean_texts,
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    norms = json.loads(STEP1_PATH.read_text(encoding="utf-8"))
    summary: list[dict[str, Any]] = []

    for norm in norms:
        fid = norm["file_id"]
        d0 = json.loads((STEP0_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d2 = json.loads((STEP2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        res = process_norm_amendments(norm, d0, d2)

        out_path = OUT_DIR / f"{fid}.json"
        out_path.write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        st = res["stats"]
        summary.append({"norm_id": res["norm_id"], "file_id": fid, **st})
        fn_rate = (
            f"{st['footnote_matched_specific']}/{st['footnote_events']}"
            if st["footnote_events"]
            else "0/0"
        )
        print(
            f"[OK] {res['norm_id']:11} | total={st['total_events']:4} "
            f"(inline={st['inline_events']:4}, fn={fn_rate:>7}, tbl={st['table_events']:3}) "
            f"| resolved={st['resolved_instrument_events']:4} | amenders={st['unique_amending_instruments']:3}"
        )

    (OUT_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    tot = sum(s["total_events"] for s in summary)
    tot_in = sum(s["inline_events"] for s in summary)
    tot_fn = sum(s["footnote_events"] for s in summary)
    tot_fn_ok = sum(s["footnote_matched_specific"] for s in summary)
    tot_tbl = sum(s["table_events"] for s in summary)
    tot_res = sum(s["resolved_instrument_events"] for s in summary)
    print(
        f"\nToplam 16 mevzuat -> Olay={tot} (inline={tot_in}, fn={tot_fn_ok}/{tot_fn} eşleşti, tbl={tot_tbl}), "
        f"değiştiren çözümlenen={tot_res}/{tot}"
    )


if __name__ == "__main__":
    main()
