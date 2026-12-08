"""Adım R3 – 8 Yönetmelik Üzerinde Değişiklik, Dipnot, Yürürlük Tablosu ve Temiz Metin Çıkarımı.

Ana hattaki `src/step3_amendments.py::process_norm_amendments` fonksiyonunu birebir
kullanarak 8 yönetmelikteki satır içi değişiklik ibarelerini (`(Değişik ibare:RG-...)`),
dipnotları, yürürlük tablolarını ve Adım R4 için `clean_texts` sözlüğünü üretir.

Çıktı:
  - `regulations/data/step_r3_amendments/<file_id>.json`
  - `regulations/data/step_r3_amendments/_summary.json`
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.step3_amendments import process_norm_amendments

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "regulations" / "data"
R0_DIR = DATA_DIR / "step_r0_parsed"
R1_PATH = DATA_DIR / "step_r1_norms.json"
R2_DIR = DATA_DIR / "step_r2_hierarchy"
OUT_DIR = DATA_DIR / "step_r3_amendments"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    norms = json.loads(R1_PATH.read_text(encoding="utf-8"))
    summary: list[dict[str, Any]] = []

    for norm in norms:
        fid = norm["file_id"]
        d0 = json.loads((R0_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        d2 = json.loads((R2_DIR / f"{fid}.json").read_text(encoding="utf-8"))
        res = process_norm_amendments(norm, d0, d2)

        (OUT_DIR / f"{fid}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        st = res["stats"]
        summary.append({"norm_id": res["norm_id"], "file_id": fid, **st})
        print(
            f"[OK] {res['norm_id']:22} | olay={st['total_events']:3} "
            f"(inline={st['inline_events']:3}, fn={st['footnote_matched_specific']}/{st['footnote_events']}, "
            f"tbl={st['table_events']:2}) | resolved={st['resolved_instrument_events']:3} "
            f"| clean={st['clean_text_nodes']:4}"
        )

    (OUT_DIR / "_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    tot = sum(s["total_events"] for s in summary)
    tot_in = sum(s["inline_events"] for s in summary)
    tot_fn = sum(s["footnote_events"] for s in summary)
    tot_tbl = sum(s["table_events"] for s in summary)
    print(f"\n[R3 TAMAMLANDI] Toplam olay={tot} (inline={tot_in}, fn={tot_fn}, tbl={tot_tbl})")


if __name__ == "__main__":
    main()
