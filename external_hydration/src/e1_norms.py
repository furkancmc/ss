"""Adım E1 – İndirilen Dış Mevzuatların Künye ve Norm Tipi Çıkarımı.

`external_hydration/data/step_e0_parsed/*.json` içindeki her indirilen dış
Kanun / KHK / CBK belgesinin künyesini (`ad`, `kabul_tarihi`, `rg_tarih`,
`rg_sayi`, `dustur`, `aliases`, `header_end_char`, `source_url`) çıkarır.

Çıktı: `external_hydration/data/step_e1_norms.json`
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.step1_norms import (
    build_aliases,
    expand_title_footnotes,
    extract_norm,
    parse_tr_date,
    tr_title_case,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "external_hydration" / "data"
PARSED_DIR = DATA_DIR / "step_e0_parsed"
OUT_PATH = DATA_DIR / "step_e1_norms.json"


def extract_external_norm(doc: dict[str, Any]) -> dict[str, Any]:
    """Standart extract_norm'u dener; KHK / eski kanun şablonlarında esnek fallback uygular."""
    canonical_id = doc["canonical_norm_id"]
    parts = canonical_id.split(":")
    tur_expected = parts[0]
    no_expected = parts[1] if len(parts) > 1 else ""

    try:
        norm = extract_norm(doc)
        # Canonical ID'yi koru (ör. Anayasa 2709 vs ANAYASA:1982, KHK vs KANUN)
        norm["norm_id"] = canonical_id
        norm["tur"] = tur_expected
        norm["no"] = no_expected
        norm["source_url"] = doc.get("source_url")
        norm["source_layer"] = "external_hydrated"
        return norm
    except Exception:
        pass

    # Esnek KHK / eski kanun künye ayrıştırıcı
    body = doc["body_text"]
    head = body[:1400]

    num_m = re.search(
        r"(?:KHK(?:'nin|’nin)?|Kanun\s+Hükmünde\s+Kararname(?:nin)?|Kanun(?:un)?|Kararname(?:nin)?)\s+Numarası\s*\n?\s*:\s*(\d+)",
        head,
        re.IGNORECASE,
    )
    if num_m:
        ad_raw = re.sub(r"\s+", " ", head[: num_m.start()]).strip()
        header_end = num_m.end()
    else:
        # İlk Madde başlangıcına kadar olan üst satırları başlık kabul et
        first_m = re.search(r"(?m)^(?:BİRİNCİ\s+KISIM|BİRİNCİ\s+BÖLÜM|Madde\s+1\b|MADDE\s+1\b)", head)
        cut = first_m.start() if first_m else min(160, len(head))
        ad_raw = re.sub(r"\s+", " ", head[:cut].splitlines()[0] if head[:cut].splitlines() else "").strip()
        header_end = cut

    raw_fn_tokens = re.findall(r"\[FN:(\d+)\]", ad_raw)
    ad_clean = re.sub(r"\[FN:\d+\]", "", ad_raw)
    ad_clean = re.sub(r"(?:\s*\(\d+\))+\s*$", "", ad_clean).strip()
    ad = tr_title_case(ad_clean) if len(ad_clean) >= 5 else f"{no_expected} sayılı {tur_expected}"

    kabul_m = re.search(
        r"(?:Kabul|Karar)\s+Tarihi\s*\n?\s*:\s*(\d{1,2}[./]\d{1,2}[./]\d{4})",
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
        r"Yayımlandığı\s+Düstur\s*\n?\s*:\s*Tertip\s*:\s*(\d+)\s*\n?\s*Cilt\s*:\s*(\d+)(?:\s*\n?\s*Sayfa\s*:\s*(\d+))?",
        head,
        re.IGNORECASE,
    )
    dustur = None
    if dustur_m:
        dustur = {
            "tertip": dustur_m.group(1),
            "cilt": dustur_m.group(2),
            "sayfa": dustur_m.group(3),
        }
        header_end = max(header_end, dustur_m.end())

    # KHK'lerde "Yetki Kanununun..." satırını da atla
    yetki_m = re.search(r"Yetki\s+Kanununun[^\n]*(?:\n[^\n]*Sayı\s*:\s*\d+)?", head, re.IGNORECASE)
    if yetki_m:
        header_end = max(header_end, yetki_m.end())

    while header_end < len(body) and body[header_end] in " \t\r\n":
        header_end += 1

    p1_labels = {fn["label"] for fn in doc.get("footnotes", []) if fn.get("page") == 1}
    title_footnotes = expand_title_footnotes(raw_fn_tokens, p1_labels)
    aliases = build_aliases(tur_expected, no_expected, ad, doc["source_file"], None)

    return {
        "norm_id": canonical_id,
        "file_id": doc["norm_id"],
        "source_file": doc["source_file"],
        "source_url": doc.get("source_url"),
        "source_layer": "external_hydrated",
        "tur": tur_expected,
        "no": no_expected,
        "ad": ad,
        "ad_raw": ad_raw,
        "ad_uzun": None,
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


def extract_all_external_norms() -> list[dict[str, Any]]:
    files = sorted(PARSED_DIR.glob("*.json"))
    norms: list[dict[str, Any]] = []
    for p in files:
        doc = json.loads(p.read_text(encoding="utf-8"))
        norms.append(extract_external_norm(doc))
    norms.sort(key=lambda x: x["norm_id"])
    OUT_PATH.write_text(json.dumps(norms, ensure_ascii=False, indent=2), encoding="utf-8")
    return norms


def main() -> None:
    norms = extract_all_external_norms()
    with_rg = sum(1 for n in norms if n.get("rg_tarih"))
    print(f"[E1 ÖZET] {len(norms)} dış norm künyesi çıkarıldı (RG tarihli: {with_rg}/{len(norms)}) -> {OUT_PATH}")
    for n in norms[:8]:
        print(f"  {n['norm_id']:12} | kabul={str(n['kabul_tarihi']):10} | rg={str(n['rg_tarih']):10} | {n['ad'][:55]}")


if __name__ == "__main__":
    main()
