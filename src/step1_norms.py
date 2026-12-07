"""Adım 1 – Kanun / CB Kararnamesi Künye ve Norm Tipi Çıkarımı.

Adım 0 çıktılarından (`data/step0_parsed/*.json`) tüm 16 mevzuatın künye
bilgilerini deterministik regex ile çıkarır, ISO tarihe normalize eder,
başlık dipnotlarını ve alias sözlüğünü üretir, her belge için gövdenin
başladığı `header_end_char` indeksini hesaplar.

Çıktı: `data/step1_norms.json`
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STEP0_DIR = ROOT_DIR / "data" / "step0_parsed"
OUT_PATH = ROOT_DIR / "data" / "step1_norms.json"

TR_LOWER_MAP = str.maketrans("IİÇĞÖŞÜÂÎÛ", "ıiçğöşüâîû")
TR_UPPER_MAP = str.maketrans("iıçğöşüâîû", "İIÇĞÖŞÜÂÎÛ")
LOWER_CONJUNCTIONS = {"ve", "ile", "veya", "ya", "da", "de", "için"}


def tr_lower(s: str) -> str:
    return s.translate(TR_LOWER_MAP).lower()


def tr_capitalize(word: str) -> str:
    if not word:
        return word
    first = word[0].translate(TR_UPPER_MAP).upper()
    rest = tr_lower(word[1:])
    return first + rest


def tr_title_case(text: str) -> str:
    """Türkçe kurallarına uygun başlık biçimlendirme (I/ı, İ/i ve bağlaçlar)."""
    words = re.split(r"(\s+)", text.strip())
    out: list[str] = []
    word_idx = 0
    for token in words:
        if not token or token.isspace():
            out.append(token)
            continue
        low = tr_lower(token)
        if word_idx > 0 and low in LOWER_CONJUNCTIONS:
            out.append(low)
        else:
            # Noktalı/tireli kelimeleri parça parça koru
            if "-" in token:
                out.append("-".join(tr_capitalize(p) for p in token.split("-")))
            else:
                out.append(tr_capitalize(token))
        word_idx += 1
    return "".join(out)


def parse_tr_date(date_str: str | None) -> str | None:
    """GG/AA/YYYY tarihini ISO YYYY-MM-DD biçimine çevirir."""
    if not date_str:
        return None
    m = re.match(r"^\s*(\d{1,2})[./](\d{1,2})[./](\d{4})\s*$", date_str)
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def expand_title_footnotes(
    raw_tokens: list[str], page1_fn_labels: set[str]
) -> list[str]:
    """Başlıktaki birleşik üst simge dipnotlarını (örn. '123' -> ['1','2','3']) ayırır."""
    result: list[str] = []
    for tok in raw_tokens:
        if tok in page1_fn_labels:
            result.append(tok)
        elif len(tok) > 1 and tok.isdigit():
            # Ardışık tek basamaklı dipnotlar birleşmişse (örn. 12 -> 1, 2; 123 -> 1, 2, 3)
            digits = list(tok)
            if all(d in page1_fn_labels for d in digits) or digits == [
                str(i) for i in range(1, len(digits) + 1)
            ]:
                result.extend(digits)
            else:
                result.append(tok)
        else:
            result.append(tok)
    # Tekilleştir (sırayı koruyarak)
    seen: set[str] = set()
    uniq: list[str] = []
    for x in result:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


def build_aliases(
    tur: str, no: str, ad: str, source_file: str, ad_uzun: str | None
) -> list[str]:
    """Atıf çözümleme (Adım 4) için norm eşanlamlı ad listesi oluşturur."""
    aliases: list[str] = []
    if tur == "KANUN":
        aliases.append(f"{no} sayılı Kanun")
        aliases.append(f"{no} sayılı {ad}")
        aliases.append(ad)
    elif tur == "CBK":
        aliases.append(f"{no} sayılı Cumhurbaşkanlığı Kararnamesi")
        aliases.append(f"{no} numaralı Cumhurbaşkanlığı Kararnamesi")
        aliases.append(ad)
    else:
        aliases.append(f"{no} sayılı {tur}")
        aliases.append(ad)

    if ad_uzun:
        aliases.append(ad_uzun)

    # Dosya adındaki eski/alternatif kanun adı farklıysa (örn. 244 sayılı Kanun) ekle
    stem = Path(source_file).stem
    m = re.match(r"^\d{3,4}\s+Sayılı\s+(.+)$", stem, re.IGNORECASE)
    if m:
        file_title = m.group(1).strip()
        if tr_lower(file_title) != tr_lower(ad):
            aliases.append(file_title)
            aliases.append(f"{no} sayılı {file_title}")

    # Sırayı koruyarak tekilleştir
    seen: set[str] = set()
    out: list[str] = []
    for a in aliases:
        key = tr_lower(a)
        if key not in seen:
            seen.add(key)
            out.append(a)
    return out


def extract_norm(doc: dict[str, Any]) -> dict[str, Any]:
    """Tek bir Adım 0 JSON çıktısından Norm künye nesnesini çıkarır."""
    body = doc["body_text"]
    head = body[:1200]

    # 1. Norm numarası ve türü (Kanun Numarası / Kanunun Numarası / Kararname Numarası)
    num_match = re.search(
        r"(Kanun(?:un)?|Kararname)\s+Numarası\s*\n?\s*:\s*(\d+)",
        head,
        re.IGNORECASE,
    )
    if not num_match:
        raise ValueError(f"Numara bloğu bulunamadı: {doc['norm_id']}")

    kind_word = tr_lower(num_match.group(1))
    no = num_match.group(2).strip()
    tur = "CBK" if "kararname" in kind_word else "KANUN"
    norm_id = f"{tur}:{no}"

    # 2. Başlık (numara satırından önceki kısım)
    ad_raw = re.sub(r"\s+", " ", head[: num_match.start()]).strip()

    # Başlık dipnotlarını çıkar ([FN:123] veya sondaki (1)(2))
    raw_fn_tokens = re.findall(r"\[FN:(\d+)\]", ad_raw)
    ad_clean = re.sub(r"\[FN:\d+\]", "", ad_raw)

    trailing_parens = re.search(r"((?:\s*\(\d+\))+)\s*$", ad_clean)
    if trailing_parens:
        raw_fn_tokens.extend(re.findall(r"\((\d+)\)", trailing_parens.group(1)))
        ad_clean = ad_clean[: trailing_parens.start()].strip()

    # 4749 gibi uzun parantezli alt başlığı ayrı alana ayır
    ad_uzun: str | None = None
    paren_sub = re.search(r"\(([^()]{40,})\)\s*$", ad_clean)
    if paren_sub:
        ad_uzun = re.sub(r"\s+", " ", paren_sub.group(1)).strip()
        ad_clean = ad_clean[: paren_sub.start()].strip()

    ad_clean = re.sub(r"\s+", " ", ad_clean).strip()
    ad = tr_title_case(ad_clean)

    # Sayfa 1 dipnot etiketleriyle başlık dipnotlarını doğrula/ayır
    p1_labels = {
        fn["label"] for fn in doc.get("footnotes", []) if fn.get("page") == 1
    }
    title_footnotes = expand_title_footnotes(raw_fn_tokens, p1_labels)

    # 3. Kabul Tarihi, Resmî Gazete, Düstur ve header_end_char
    header_end = num_match.end()

    kabul_m = re.search(
        r"Kabul\s+Tarihi\s*\n?\s*:\s*(\d{1,2}[./]\d{1,2}[./]\d{4})",
        head,
        re.IGNORECASE,
    )
    kabul_tarihi = parse_tr_date(kabul_m.group(1)) if kabul_m else None
    if kabul_m:
        header_end = max(header_end, kabul_m.end())

    rg_m = re.search(
        r"Yayımlandığı\s+(?:Resm[îi]\s+Gazete|R\.?\s*Gazete)\s*\n?\s*:\s*"
        r"Tarih\s*:\s*(\d{1,2}[./]\d{1,2}[./]\d{4})\s*\n?\s*"
        r"Sayı\s*:\s*(\d+(?:\s*\([^)]+\))?)",
        head,
        re.IGNORECASE,
    )
    rg_tarih = parse_tr_date(rg_m.group(1)) if rg_m else None
    rg_sayi = re.sub(r"\s+", " ", rg_m.group(2)).strip() if rg_m else None
    if rg_m:
        header_end = max(header_end, rg_m.end())

    dustur_m = re.search(
        r"Yayımlandığı\s+Düstur\s*\n?\s*:\s*"
        r"Tertip\s*:\s*(\d+)\s*\n?\s*"
        r"Cilt\s*:\s*(\d+)"
        r"(?:\s*\n?\s*Sayfa\s*:\s*(\d+))?",
        head,
        re.IGNORECASE,
    )
    dustur: dict[str, str | None] | None = None
    if dustur_m:
        dustur = {
            "tertip": dustur_m.group(1),
            "cilt": dustur_m.group(2),
            "sayfa": dustur_m.group(3),
        }
        header_end = max(header_end, dustur_m.end())

    # header_end sonrası boşluk/satır sonlarını atla ki tam ilk gövde karakterini göstersin
    while header_end < len(body) and body[header_end] in " \t\r\n":
        header_end += 1

    aliases = build_aliases(tur, no, ad, doc["source_file"], ad_uzun)

    return {
        "norm_id": norm_id,
        "file_id": doc["norm_id"],
        "source_file": doc["source_file"],
        "tur": tur,
        "no": no,
        "ad": ad,
        "ad_raw": ad_raw,
        "ad_uzun": ad_uzun,
        "kabul_tarihi": kabul_tarihi,
        "rg_tarih": rg_tarih,
        "rg_sayi": rg_sayi,
        "dustur": dustur,
        "title_footnotes": title_footnotes,
        "aliases": aliases,
        "header_end_char": header_end,
        "body_preview_after_header": body[header_end : header_end + 80].replace("\n", " | "),
        "is_stub": False,
    }


def validate_norms(norms: list[dict[str, Any]]) -> None:
    """16/16 künye doğrulama kuralları."""
    assert len(norms) == 16, f"Beklenen 16 norm, bulunan: {len(norms)}"
    ids = [n["norm_id"] for n in norms]
    assert len(ids) == len(set(ids)), "Tekrarlanan norm_id tespit edildi!"

    for n in norms:
        assert n["no"].isdigit(), f"Geçersiz numara: {n['norm_id']}"
        assert len(n["ad"]) >= 10, f"Çok kısa ad: {n['norm_id']} -> {n['ad']}"
        assert n["header_end_char"] > 20, f"Geçersiz header_end_char: {n['norm_id']}"
        if n["tur"] == "KANUN":
            assert n["kabul_tarihi"] is not None, f"Kabul tarihi eksik: {n['norm_id']}"
            assert n["rg_tarih"] is not None, f"RG tarihi eksik: {n['norm_id']}"
            assert n["rg_sayi"] is not None, f"RG sayısı eksik: {n['norm_id']}"
            assert n["dustur"] is not None, f"Düstur eksik: {n['norm_id']}"


def main() -> None:
    files = sorted(
        p for p in STEP0_DIR.glob("*.json") if not p.name.startswith("_")
    )
    if not files:
        print("Hata: data/step0_parsed içinde JSON bulunamadı.", file=sys.stderr)
        sys.exit(1)

    norms: list[dict[str, Any]] = []
    for path in files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        norm = extract_norm(doc)
        norms.append(norm)

    validate_norms(norms)

    OUT_PATH.write_text(
        json.dumps(norms, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    for n in norms:
        print(
            f"[OK] {n['norm_id']:11} | kabul={str(n['kabul_tarihi']):10} "
            f"| rg={str(n['rg_tarih']):10} ({str(n['rg_sayi']):>5}) "
            f"| fn={n['title_footnotes']} | {n['ad'][:48]}"
        )
        print(f"     -> body starts @{n['header_end_char']}: {n['body_preview_after_header']}")
    print(f"\n16/16 norm doğrulandı ve kaydedildi -> {OUT_PATH}")


if __name__ == "__main__":
    main()
