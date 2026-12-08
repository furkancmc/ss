"""Adım R1 + R2 – 8 Yönetmeliğin Künye, Dayanak (Normlar Hiyerarşisi) ve Kısım/Bölüm/Madde/Fıkra/Bent Ayrıştırması.

Ana hattaki `src/step2_hierarchy.py::parse_norm_hierarchy` fonksiyonunu birebir
kullanarak 8 yönetmeliği ayrıştırır, her yönetmeliğin:
  - `norm_seviyesi = 4` (Anayasa=1, Kanun/KHK=2, CBK=3, Yönetmelik=4)
  - `rg_tarih`, `rg_sayi`, `kabul_tarihi`
  - `dayanak_norms` ve `dayanak_targets` (Dayanak maddesinden çıkarılan üst kanun + madde hedefleri)
bilgilerini üretir ve 0 çakışma / 0 yetim doğrulaması yapar.

Çıktılar:
  - `regulations/data/step_r1_norms.json`
  - `regulations/data/step_r2_hierarchy/<file_id>.json`
  - `regulations/data/step_r2_hierarchy/_summary.json`
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from src.step2_hierarchy import parse_norm_hierarchy, tr_lower

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "regulations" / "data"
MANIFEST_PATH = DATA_DIR / "manifest.json"
PARSED_DIR = DATA_DIR / "step_r0_parsed"
R1_OUT = DATA_DIR / "step_r1_norms.json"
R2_DIR = DATA_DIR / "step_r2_hierarchy"


def parse_tr_date(s: str | None) -> str | None:
    if not s:
        return None
    m = re.search(r"(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4})", s)
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if 1 <= mo <= 12 and 1 <= d <= 31 and 1920 <= y <= 2035:
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def find_header_end_char(body_text: str) -> int:
    """İlk BÖLÜM, KISIM veya MADDE 1 başlangıcından hemen öncesini döndürür."""
    pats = [
        r"(?m)^\s*(?:BİRİNCİ|I\.?)\s+(?:KISIM|BÖLÜM)\b",
        r"(?m)^\s*(?:MADDE|Madde)\s+1\b",
    ]
    best = len(body_text)
    for p in pats:
        m = re.search(p, body_text[:4000])
        if m and m.start() < best:
            best = m.start()
    # Başlık satırı varsa (ör. "Amaç" hemen Madde 1'den önce) 1 satır geriye al
    if best < len(body_text):
        prefix = body_text[:best].rstrip()
        lines = prefix.splitlines()
        if lines and len(lines[-1].strip()) <= 60 and not re.search(r"(?:Tarih|Sayı|Yayımlandığı|Karar|YÖNETMELİK)", lines[-1], re.I):
            best = prefix.rfind(lines[-1])
    return best if best < len(body_text) else 0


def extract_metadata(item: dict[str, Any], step0: dict[str, Any]) -> dict[str, Any]:
    body = step0["body_text"]
    header_end = find_header_end_char(body)
    first_tbl_md = step0["tables"][0]["markdown"] if step0.get("tables") else ""
    header = body[: max(header_end, 1500)] + "\n" + first_tbl_md

    # Karar tarihi
    kabul_m = re.search(
        r"(?:Bakanlar\s+Kurulu|Cumhurbaşkanı)\s+Kararının\s+Tarihi\s*[:\-|]\s*([^\n,;|\]]+)",
        header,
        re.IGNORECASE,
    )
    kabul_tarihi = parse_tr_date(kabul_m.group(1)) if kabul_m else None

    # Resmî Gazete tarihi ve sayısı (hem "R. Gazete" hem "Resmî Gazete" hem tablo formatı)
    rg_t_m = re.search(
        r"Yayımlandığı\s+(?:R\.?\s*|Resm[iî]\s+)Gazetenin\s+Tarihi\s*[:\-|]\s*([^\n,;|\]]+)",
        header,
        re.IGNORECASE,
    )
    rg_s_m = re.search(
        r"Yayımlandığı\s+(?:R\.?\s*|Resm[iî]\s+)Gazetenin[^\n]{0,80}?Sayısı\s*[:\-|]\s*(\d{4,6})",
        header,
        re.IGNORECASE,
    )
    rg_tarih = (parse_tr_date(rg_t_m.group(1)) if rg_t_m else None) or item.get("rg_tarih_hint")
    rg_sayi = (rg_s_m.group(1) if rg_s_m else None) or item.get("rg_sayi_hint")

    title_fns = sorted({int(x) for x in re.findall(r"\[FN:(\d+)\]", header[:header_end])})

    return {
        "norm_id": item["norm_id"],
        "file_id": item["file_id"],
        "tur": "YONETMELIK",
        "norm_seviyesi": 4,
        "no": item["no"],
        "ad": item["ad"],
        "kabul_tarihi": kabul_tarihi,
        "rg_tarih": rg_tarih,
        "rg_sayi": rg_sayi,
        "source_url": item["source_url"],
        "aliases": item["aliases"],
        "dayanak_norms": list(item["dayanak_norms"]),
        "dayanak_targets": [],
        "header_end_char": header_end,
        "title_footnotes": title_fns,
    }


def extract_dayanak_targets(norm: dict[str, Any], hdoc: dict[str, Any]) -> list[str]:
    """Yönetmeliğin 'Dayanak' / 'Hukuki Dayanak' maddesinden üst kanun ve madde ID'lerini çıkarır."""
    targets: list[str] = []
    seen: set[str] = set()

    def add(tid: str) -> None:
        if tid not in seen:
            seen.add(tid)
            targets.append(tid)

    # Önce başlığında 'dayanak' geçen maddelere (yoksa ilk 4 maddeye) bak
    dayanak_maddes = [
        m for m in hdoc["maddes"] if "dayanak" in tr_lower(m.get("baslik") or "")
    ]
    if not dayanak_maddes:
        dayanak_maddes = hdoc["maddes"][:4]

    law_madde_re = re.compile(
        r"(\d{3,4})\s+sayılı\s+(?:[A-ZÇĞİÖŞÜa-zçğıöşüâîû'\"“”\s,\-]{0,160}?Kanun\w*)"
        r"(?:\s*(?:nun|nın|nün|nin|un|ün|ın|in)?\s*(?:(ek|geçici)\s+)?(\d+(?:/[A-Z])?)\s*(?:inci|ıncı|nci|uncu|üncü|ncı)?\s*madde\w*)?",
        re.IGNORECASE,
    )

    for m in dayanak_maddes:
        txt = m.get("metin", "")
        for lm in law_madde_re.finditer(txt):
            lno = lm.group(1)
            prefix = (lm.group(2) or "").strip().lower()
            mno = lm.group(3)
            nid = f"KANUN:{lno}"
            add(nid)
            if mno:
                tag = "EK_MADDE" if prefix == "ek" else ("GECICI_MADDE" if prefix == "geçici" else "MADDE")
                add(f"{nid}:{tag}:{mno.upper()}")

    for dn in norm["dayanak_norms"]:
        add(dn)
    return targets


def main() -> None:
    R2_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    norms_out: list[dict[str, Any]] = []
    summary: list[dict[str, Any]] = []

    for item in manifest:
        fid = item["file_id"]
        step0 = json.loads((PARSED_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        norm = extract_metadata(item, step0)
        hdoc = parse_norm_hierarchy(norm, step0)

        norm["dayanak_targets"] = extract_dayanak_targets(norm, hdoc)
        norms_out.append(norm)

        (R2_DIR / f"{fid}.json").write_text(
            json.dumps(hdoc, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        st = hdoc["stats"]
        summary.append(
            {
                "norm_id": norm["norm_id"],
                "file_id": fid,
                "rg_tarih": norm["rg_tarih"],
                "rg_sayi": norm["rg_sayi"],
                "dayanak_targets": norm["dayanak_targets"],
                **st,
            }
        )
        print(
            f"[OK] {norm['norm_id']:22} | RG={norm['rg_sayi'] or '-':6} | "
            f"K={st['kisim_count']:2} B={st['bolum_count']:2} M={st['madde_count']:3} "
            f"(mulga={st['madde_mulga']:2}) F={st['fikra_count']:4} Bent={st['bent_count']:4} "
            f"| coll={st['id_collisions']} | dayanak={norm['dayanak_targets'][:3]}"
        )

    R1_OUT.write_text(json.dumps(norms_out, ensure_ascii=False, indent=2), encoding="utf-8")
    (R2_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    tot_m = sum(s["madde_count"] for s in summary)
    tot_f = sum(s["fikra_count"] for s in summary)
    tot_b = sum(s["bent_count"] for s in summary)
    tot_c = sum(s["id_collisions"] for s in summary)
    print(f"\n[R1+R2 TAMAMLANDI] 8 Yönetmelik -> Madde={tot_m}, Fıkra={tot_f}, Bent={tot_b}, Çakışma={tot_c}")
    if tot_c > 0:
        print("UYARI: ID çakışması tespit edildi!", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
