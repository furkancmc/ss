"""Hedefli yeniden bölme: train'deki küçük madde gruplarını (zor, çok maddeli sorular dahil) val/test'e taşır.

Kural: bir madde yalnızca tek sette olur. Aynı soruda geçen maddeler bir "grup" sayılır ve gruplar BÜTÜN
olarak taşınır, bu yüzden sızıntı doğmaz. Yeni soru üretimi YOK; yalnızca `split` alanları değişir.

Kullanım:  python -m ops.resplit            (kuru çalıştırma, hiçbir dosyaya yazmaz)
           python -m ops.resplit --apply    (yedek alır, d0_pools.json ve d1_raw_qa.jsonl'i günceller)
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
D = ROOT / "ip2_dataset" / "data"
BACKUP = ROOT / "ops" / "backup"
CATS = ["single_article", "definition", "multi_hop", "law_regulation", "authority_temporal", "abstention"]
MAX_COMPONENT_MADDE = 8  # dev gruba (1598 soru) dokunulmaz

# Taşınacak AZ OLAN sayılar (şimdiki seçili setten): hedef - mevcut. Kaynak: train
TARGET = {
    "test": {"multi_hop": 300, "authority_temporal": 150, "single_article": 230,
             "law_regulation": 68, "definition": 70, "abstention": 180},
    "val": {"multi_hop": 130, "authority_temporal": 80, "single_article": 166,
            "law_regulation": 20, "definition": 4, "abstention": 100},
}


def madde_of(g: str) -> str:
    return ":".join(g.split(":")[:4])


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--seed", type=int, default=2027)
    args = ap.parse_args()

    raw = load_jsonl(D / "d1_raw_qa.jsonl")
    sel = {q["id"]: q for q in load_jsonl(D / "dataset_qa_5000.jsonl")}
    pools = json.loads((D / "d0_pools.json").read_text(encoding="utf-8"))
    msplit: dict[str, str] = pools["madde_split"]

    # madde birleştirme (union-find) TÜM ham sorular üzerinden: seçilmemişler de aynı gruba girer
    par: dict[str, str] = {}

    def find(x: str) -> str:
        par.setdefault(x, x)
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for q in raw:
        ms = [madde_of(g) for g in q["gold_node_ids"] if g.count(":") >= 3]
        for m in ms:
            find(m)
        for m in ms[1:]:
            par[find(m)] = find(ms[0])

    group_of_task: dict[str, str] = {}
    group_qs: dict[str, list[dict]] = collections.defaultdict(list)
    group_maddes: dict[str, set[str]] = collections.defaultdict(set)
    for q in raw:
        ms = [madde_of(g) for g in q["gold_node_ids"] if g.count(":") >= 3]
        key = find(ms[0]) if ms else "ABS:" + q["task_id"]
        group_qs[key].append(q)
        for m in ms:
            group_maddes[key].add(m)

    def selected_cats(qs: list[dict]) -> collections.Counter:
        return collections.Counter(x["category"] for x in qs if x["id"] in sel)

    # bugünkü set sayıları
    cur = {s: collections.Counter(q["category"] for q in sel.values() if q["split"] == s) for s in ("train", "val", "test")}
    need = {s: {c: max(0, TARGET[s][c] - cur[s][c]) for c in CATS} for s in ("test", "val")}

    # yalnızca TAMAMEN train olan, küçük gruplar taşınabilir (içinde val/test sorusu olan grup, 6183 gibi, ayrı ele alınır)
    cand = []
    for k, qs in group_qs.items():
        if any(x["split"] != "train" for x in qs):
            continue
        if k.startswith("ABS:") or len(group_maddes[k]) <= MAX_COMPONENT_MADDE:
            cc = selected_cats(qs)
            if cc:
                cand.append((k, cc))
    rng = random.Random(args.seed)
    rng.shuffle(cand)

    moved: dict[str, str] = {}
    got = {s: collections.Counter() for s in need}
    # önce en zor/kıt kategorileri içeren gruplar
    scarce = ["definition", "law_regulation", "multi_hop", "authority_temporal", "single_article", "abstention"]
    cand.sort(key=lambda kc: min((scarce.index(c) for c in kc[1]), default=9))
    for k, cc in cand:
        for s in ("test", "val"):
            gain = sum(min(n, need[s][c] - got[s][c]) for c, n in cc.items() if need[s][c] - got[s][c] > 0)
            over = sum(max(0, n - max(0, need[s][c] - got[s][c])) for c, n in cc.items())
            if gain > 0 and over <= max(1, gain // 4):
                moved[k] = s
                got[s].update(cc)
                break

    new_cnt = {s: cur[s].copy() for s in cur}
    for k, s in moved.items():
        cc = selected_cats(group_qs[k])
        new_cnt["train"].subtract(cc)
        new_cnt[s].update(cc)

    # karışık gruplar (aynı maddeler birden fazla sette): hepsi çoğunluk setine toplanır (sızıntı kapanır)
    mixed: dict[str, str] = {}
    for k, qs in group_qs.items():
        sps = collections.Counter(x["split"] for x in qs)
        if len(sps) > 1 and not k.startswith("ABS:"):
            mixed[k] = sps.most_common(1)[0][0]
    for k, s in mixed.items():
        for q in group_qs[k]:
            if q["id"] in sel and q["split"] != s:
                new_cnt[q["split"]][q["category"]] -= 1
                new_cnt[s][q["category"]] += 1
    print("karışık grup (sızıntı kapatılan):", {k: v for k, v in mixed.items()})
    print(f"taşınan grup: {len(moved)} | soru (ham): {sum(len(group_qs[k]) for k in moved)}")
    for s in ("train", "val", "test"):
        tot = sum(new_cnt[s].values())
        print(f"{s:5s} {tot:5d}  " + "  ".join(f"{c[:5]}={new_cnt[s][c]}" for c in CATS))
    miss = {s: {c: need[s][c] - got[s][c] for c in CATS if need[s][c] - got[s][c] > 0} for s in need}
    print("karşılanamayan ihtiyaç:", miss)

    if not args.apply:
        print("(kuru çalıştırma: dosya yazılmadı)")
        return 0

    BACKUP.mkdir(parents=True, exist_ok=True)
    for name in ("d0_pools.json", "d1_raw_qa.jsonl", "dataset_qa_5000.jsonl"):
        shutil.copy2(D / name, BACKUP / (name + ".pre_resplit"))
    task_split: dict[str, str] = {}
    for k, s in mixed.items():
        for q in group_qs[k]:
            q["split"] = s
            task_split[q["task_id"]] = s
        for m in group_maddes[k]:
            msplit[m] = s
    for k, s in moved.items():
        for q in group_qs[k]:
            q["split"] = s
            task_split[q["task_id"]] = s
        for m in group_maddes[k]:
            msplit[m] = s
    for t in pools["tasks"]:
        if t["task_id"] in task_split:
            t["split"] = task_split[t["task_id"]]
    pools["stats"]["resplit"] = {"moved_groups": len(moved), "seed": args.seed}
    (D / "d0_pools.json").write_text(json.dumps(pools, ensure_ascii=False, indent=2), encoding="utf-8")
    with (D / "d1_raw_qa.jsonl").open("w", encoding="utf-8") as f:
        for q in raw:
            f.write(json.dumps(q, ensure_ascii=False) + "\n")
    print("yazıldı: d0_pools.json, d1_raw_qa.jsonl (yedekler ops/backup/*.pre_resplit)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
