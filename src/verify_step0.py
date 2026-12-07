"""Adım 0 çıktıları için otomatik kalite ve tutarlılık doğrulama betiği."""

from __future__ import annotations

import json
import re
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "step0_parsed"


def main() -> None:
    # 1. 657 kontrolü
    d657 = json.loads((OUT_DIR / "kanun_657.json").read_text(encoding="utf-8"))
    print("=== 657 BAŞLIK ===")
    print(d657["body_text"][:160])

    print("\n=== 657 SAYFA 1 -> 2 GEÇİŞİ ===")
    p1_end = d657["page_offsets"][0]["end_char"]
    print(repr(d657["body_text"][p1_end - 110 : p1_end + 110]))

    print("\n=== 657 SAYFA 16 TABLOSU ===")
    t16 = [t for t in d657["tables"] if t["page"] == 16]
    if t16:
        print(t16[0]["markdown"][:360])

    # 2. 3238 kontrolü
    d3238 = json.loads((OUT_DIR / "kanun_3238.json").read_text(encoding="utf-8"))
    maddes_3238 = re.findall(
        r"(?:Ek\s+|Geçici\s+|GEÇİCİ\s+)?Madde\s+\d+\s*[–-]",
        d3238["body_text"],
        re.IGNORECASE,
    )
    print(f"\n=== 3238 GÖVDEDEKİ MADDELER ({len(maddes_3238)}) ===")
    print(maddes_3238)
    print("\n=== 3238 DİPNOTLAR ===")
    for fn in d3238["footnotes"]:
        print(f"  {fn['id']} (label={fn['label']}, p{fn['page']}): {fn['text'][:100]}")

    # 3. cbk_7 kontrolü
    dcbk = json.loads((OUT_DIR / "cbk_7.json").read_text(encoding="utf-8"))
    maddes_cbk = re.findall(r"MADDE\s+\d+", dcbk["body_text"])
    print(f"\n=== CBK_7 MADDELER ({len(maddes_cbk)}) ===")
    print(maddes_cbk)
    print("\n=== CBK_7 İLK 280 KARAKTER ===")
    print(dcbk["body_text"][:280])

    # 4. Tüm 16 dosya üzerinde global tutarlılık taraması
    print("\n=== TÜM 16 BELGE GLOBAL TUTARLILIK DENETİMİ ===")
    issues = 0
    for path in sorted(OUT_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        d = json.loads(path.read_text(encoding="utf-8"))
        q_fns = [fn for fn in d["footnotes"] if fn["label"] == "?"]
        madde_in_fn = [
            fn
            for fn in d["footnotes"]
            if re.search(r"(?:^|\s)Madde\s+\d+\s*[–-]", fn["text"], re.IGNORECASE)
        ]
        # Sayfa offset tutarlılığı
        offsets_ok = (
            d["page_offsets"][-1]["end_char"] == len(d["body_text"])
            if d["page_offsets"]
            else False
        )
        if q_fns or madde_in_fn or not offsets_ok:
            issues += 1
            print(
                f"  [WARN] {d['norm_id']}: unknown_label_fns={len(q_fns)}, "
                f"madde_in_fn={len(madde_in_fn)}, offsets_ok={offsets_ok}"
            )
            for x in q_fns[:3]:
                print(f"    q_fn p{x['page']}: {x['text'][:110]}")
            for x in madde_in_fn[:3]:
                print(f"    madde_fn p{x['page']}: {x['text'][:110]}")
    if issues == 0:
        print("  Hiçbir yapısal anomali bulunmadı.")


if __name__ == "__main__":
    main()
