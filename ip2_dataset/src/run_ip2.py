"""İP2 Tek Komutluk Kayıpsız (`--resume`) Orkestratörü: D0 → D1 → D2 → D3 → D4.

Herhangi bir aşamada kesinti/elektrik/ağ kopması olsa bile:
    python -m ip2_dataset.src.run_ip2 --resume
komutuyla tamamlanan görevleri atlayıp tam kaldığı satırdan sıfır kayıpla devam eder.
"""

from __future__ import annotations

import argparse
import sys

from ip2_dataset.src.evren_async import StateTracker
from ip2_dataset.src import d0_pools_and_embed, d1_generate_qa, d2_validate_dedup, d3_robustness, d4_human_export


PHASES = [
    ("D0", d0_pools_and_embed.main),
    ("D1", d1_generate_qa.main),
    ("D2", d2_validate_dedup.main),
    ("D3", d3_robustness.main),
    ("D4", d4_human_export.main),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="İP2 Kayıpsız Veri Seti Üretim Orkestratörü")
    parser.add_argument("--resume", action="store_true", default=True, help="Kaldığı yerden devam et (varsayılan)")
    parser.add_argument("--from-phase", type=str, default="", help="Belirli bir fazdan zorla başlat (D0..D4)")
    args = parser.parse_args()

    tracker = StateTracker()
    completed = set(tracker.state.get("completed_phases", []))
    force_started = False

    for pid, fn in PHASES:
        if args.from_phase and not force_started:
            if pid != args.from_phase.upper():
                continue
            force_started = True
        elif not args.from_phase and pid in completed:
            print(f"[RESUME] {pid} zaten tamamlanmış -> atlanıyor.", flush=True)
            continue

        print(f"\n================ {pid} BAŞLIYOR ================", flush=True)
        fn()

    print("\n[OK] İP2 D0 → D4 hattının tamamı kayıpsız olarak tamamlandı!", flush=True)


if __name__ == "__main__":
    main()
