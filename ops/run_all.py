"""Tek komutla baştan sona akış: IP1 (4B -> 5 -> Neo4j) ve IP2 (D0..D4, hedefli yenileme).

    python -m ops.run_all                 # kaldığı yerden devam eder
    python -m ops.run_all --force A2      # belirli aşamayı yeniden koştur
    python -m ops.run_all --only B2       # tek aşama

Durdurma: ops/control.json {"cmd": "pause" | "stop" | "run"} (panelden de yazılır).
Her aşama bittikten sonra, uzun aşamalarda ise 20 dakikada bir, değişen veri Hydrogen ile commit+push edilir.
Durum: ops/run_state.json (panel okur). Hata olursa akış durur, sessizce devam etmez.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ops.commit import has_changes, request_commit
from ops.control import StopRequested, check_control, read_cmd

ROOT_DIR = Path(__file__).resolve().parent.parent
OPS = ROOT_DIR / "ops"
STATE_PATH = OPS / "run_state.json"
PY = str(ROOT_DIR / ".venv" / "Scripts" / "python.exe")
NEO4J_BACKUP = Path(r"C:\Users\furka\Desktop\ss_neo4j_yedek")
CHECKPOINT_SECONDS = 20 * 60


# ───────────────────────── durum ─────────────────────────
def load_state() -> dict[str, Any]:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"stages": {}, "current": None, "message": "", "updated": ""}


def save_state(st: dict[str, Any]) -> None:
    st["updated"] = datetime.now().isoformat(timespec="seconds")
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)


# ───────────────────────── yardımcılar ─────────────────────────
def sh(cmd: list[str], log: Path, stage_paths: list[str] | None = None, label: str = "") -> None:
    """Alt süreci log'a yazarak çalıştırır; uzun sürerse periyodik checkpoint commit atar."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    with log.open("a", encoding="utf-8") as lf:
        lf.write(f"\n$ {' '.join(cmd)}\n")
        lf.flush()
        p = subprocess.Popen(cmd, cwd=ROOT_DIR, stdout=lf, stderr=subprocess.STDOUT, env=env)
        n = 0
        while True:
            try:
                rc = p.wait(timeout=CHECKPOINT_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if stage_paths and has_changes(stage_paths):
                    n += 1
                    try:
                        request_commit(
                            f"data: {label} checkpoint {n}",
                            "Periodic checkpoint while the stage is still running; the stage resumes from these files.",
                            stage_paths,
                        )
                    except RuntimeError as e:  # commit hatası koşuyu durdurmasın, aşama sonunda yeniden denenir
                        lf.write(f"[checkpoint commit başarısız: {e}]\n")
    if rc != 0:
        if read_cmd() == "stop":
            raise StopRequested("Durdurma istendi")
        raise RuntimeError(f"Komut hata verdi (kod {rc}): {' '.join(cmd)}  -> bkz. {log}")


def py(module: str, *args: str, log: Path, paths: list[str] | None = None, label: str = "") -> None:
    sh([PY, "-m", module, *args], log, paths, label)


def neo4j_session():
    from dotenv import load_dotenv
    from neo4j import GraphDatabase

    load_dotenv(ROOT_DIR / ".env")
    return GraphDatabase.driver(
        os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
    )


def wait_neo4j(timeout: int = 420) -> None:
    t0 = time.time()
    last: Exception | None = None
    while time.time() - t0 < timeout:
        try:
            d = neo4j_session()
            with d.session() as s:
                s.run("RETURN 1").consume()
            d.close()
            return
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(8)
    raise RuntimeError(f"Neo4j {timeout}s içinde hazır olmadı: {last}")


def dir_stats(p: Path) -> tuple[int, int]:
    files = [f for f in p.rglob("*") if f.is_file()]
    return len(files), sum(f.stat().st_size for f in files)


# ───────────────────────── aşamalar ─────────────────────────
def a1_backup(log: Path) -> None:
    """Neo4j'i durdur, neo4j_data klasörünü repo dışına kopyala, doğrula, yeniden başlat."""
    # Gerçek veri klasörü kapsayıcının /data bağ noktasından okunur (repo içindeki neo4j_data kopyası canlı DB olmayabilir!)
    mount = subprocess.run(
        ["docker", "inspect", "-f", '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}',
         "mevzuat_neo4j"], capture_output=True, text=True,
    ).stdout.strip()
    if not mount:
        raise RuntimeError("Kapsayıcının /data bağ noktası bulunamadı; yedek alınamaz")
    src = Path(mount).parent
    if NEO4J_BACKUP.exists() and dir_stats(NEO4J_BACKUP) == dir_stats(src):
        log.write_text("Yedek zaten var ve kaynakla eşit.\n", encoding="utf-8")
        return
    sh(["docker", "stop", "mevzuat_neo4j"], log)
    try:
        sh(["robocopy", str(src), str(NEO4J_BACKUP), "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/R:2", "/W:2"], log)
    except RuntimeError:
        pass  # robocopy 0-7 arası dönüş kodları başarıdır; doğrulamayı aşağıda sayıyla yaparız
    a, b = dir_stats(src), dir_stats(NEO4J_BACKUP)
    sh(["docker", "start", "mevzuat_neo4j"], log)
    if a != b:
        raise RuntimeError(f"Yedek doğrulanamadı: kaynak {a}, yedek {b}")
    wait_neo4j()


def a2_step4b(log: Path) -> None:
    cache = ROOT_DIR / "data" / "step4b_citations" / "_llm_cache.json"
    bk = OPS / "backup"
    if cache.exists() and not (bk / "_llm_cache.pre_audit.json").exists():
        # Atıf kimlikleri değiştiği için eski cevaplar yeniden kullanılmaz (git geçmişinde duruyor).
        # Bir kez yedeklendikten sonra önbellek korunur: sonraki turlar LLM'e yeniden sormaz.
        bk.mkdir(exist_ok=True)
        shutil.move(str(cache), str(bk / "_llm_cache.pre_audit.json"))
    py("src.step4b_llm_citations", log=log, paths=["data/step4b_citations", "data/step4b_stub_norms.json"], label="step4b")


def a3_step5(log: Path) -> None:
    py("src.step5_entities", log=log)
    py("src.verify_step4b", log=log)


def a4_neo4j(log: Path) -> None:
    wait_neo4j()
    py("src.step6_neo4j_load", "--dry-run", log=log)
    d = neo4j_session()
    with d.session() as s:
        before = {
            "nodes": s.run("MATCH (n) RETURN count(n) AS c").single()["c"],
            "edges": s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"],
        }
        (OPS / "neo4j_before.json").write_text(json.dumps(before), encoding="utf-8")
        s.run(
            "MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS"
        ).consume()
        left = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
    d.close()
    if left != 0:
        raise RuntimeError(f"Silme tamamlanmadı: {left} düğüm kaldı")
    py("src.step6_neo4j_load", "--load", log=log)
    py("src.verify_step6_neo4j", log=log)  # yalnız çekirdek graf için (16 norm, envanterle eşit sayı)
    py("regulations.src.r6_merge_neo4j", log=log)
    py("external_hydration.src.e6_merge_neo4j", log=log)
    d = neo4j_session()
    with d.session() as s:
        after = {
            "nodes": s.run("MATCH (n) RETURN count(n) AS c").single()["c"],
            "edges": s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"],
            "orphans": s.run("MATCH (n) WHERE NOT (n)--() RETURN count(n) AS c").single()["c"],
        }
    d.close()
    (OPS / "neo4j_after.json").write_text(json.dumps(after), encoding="utf-8")
    if after["orphans"] != 0:
        raise RuntimeError(f"Üç katman birleştirildikten sonra yetim düğüm var: {after}")


def b1_d0(log: Path) -> None:
    py("ip2_dataset.src.d0_pools_and_embed", "--incremental", log=log, paths=["ip2_dataset/data"], label="d0")


def b2_d1(log: Path) -> None:
    py("ip2_dataset.src.d1_generate_qa", log=log, paths=["ip2_dataset/data"], label="d1")
    # D1 tek tek görev hatalarını yutar; eksik görev varsa aşama "bitti" sayılmamalı
    pools = json.loads((ROOT_DIR / "ip2_dataset" / "data" / "d0_pools.json").read_text(encoding="utf-8"))
    done_path = ROOT_DIR / "ip2_dataset" / "data" / "d1_done_tasks.jsonl"
    done = {json.loads(x)["task_id"] for x in done_path.read_text(encoding="utf-8").splitlines() if x.strip()}
    missing = [t["task_id"] for t in pools["tasks"] if t["task_id"] not in done]
    if read_cmd() == "stop":
        raise StopRequested("Durdurma istendi")
    if missing:
        raise RuntimeError(f"D1: {len(missing)} görev üretilemedi (örnek: {missing[:3]}); aynı komutla yeniden denenir")


def b3_d2(log: Path) -> None:
    py("ip2_dataset.src.d2_validate_dedup", log=log, paths=["ip2_dataset/data"], label="d2")


def b4_d3(log: Path) -> None:
    wait_neo4j()
    py("ip2_dataset.src.d3_robustness", log=log, paths=["ip2_dataset/data"], label="d3")


def b5_d5(log: Path) -> None:
    wait_neo4j()
    for m in ("d5_layer1_deterministic", "d5_layer2_discriminative", "d5_layer3_4_clean_and_stats"):
        py(f"ip2_dataset.src.{m}", log=log, paths=["ip2_dataset/data"], label=m)


def b6_d4(log: Path) -> None:
    py("ip2_dataset.src.d4_human_export", log=log, paths=["ip2_dataset/data"], label="d4")


IP2_PATHS = ["ip2_dataset/data/d0_pools.json", "ip2_dataset/data/d0_node_index.json"]

# id, başlık, fonksiyon, (commit konusu, gövde, yollar) | None
STAGES: list[tuple[str, str, Callable[[Path], None], tuple[str, str, list[str]] | None]] = [
    ("A1", "Neo4j yedeği (repo dışı)", a1_backup, None),
    ("A2", "Adım 4B: LLM atıf çözümleme", a2_step4b,
     ("data(ip1): regenerate step4b with the corrected validator",
      "Clean run (old cache moved aside) of the LLM citation step on the regenerated step4a output, with the fixed validate_llm_target.",
      ["data/step4b_citations", "data/step4b_stub_norms.json"])),
    ("A3", "Adım 5: kurum/kavram çıkarımı", a3_step5,
     ("data(ip1): regenerate step5 entities with subject-aware ASSIGNS",
      "Regenerated with the fixed institution patterns and the deontic subject analysis.",
      ["data/step5_entities"])),
    ("A4", "Neo4j: sil, yükle (core + yönetmelik + dış), doğrula", a4_neo4j,
     ("data(ip1): reload the Neo4j graph from the corrected pipeline",
      "Graph wiped (backup kept outside the repo) and rebuilt with step6, the regulations merge and the external hydration merge; verify_step6_neo4j passed.",
      ["data/step6_graph_inventory.json"])),
    ("B1", "D0 hedefli yenileme (dondurulmuş bölünme)", b1_d0,
     ("data(ip2): incremental D0 pools with a frozen split",
      "Kept the tasks that are still clean, dropped the leaking, in-corpus, missing-node and repeated-topic ones, and added tasks only for the gaps.",
      ["ip2_dataset/data", "ops/question_changes.jsonl"])),
    ("B2", "D1 yeni soru üretimi (EVREN)", b2_d1,
     ("data(ip2): D1 raw questions for the replacement tasks",
      "Generated only the new tasks; kept tasks are skipped through d1_done_tasks.", ["ip2_dataset/data"])),
    ("B3", "D2 jüri + tekilleştirme + 5.000 seçim", b3_d2,
     ("data(ip2): D2 judging and final 5000 selection",
      "Judge cache reused, only new questions scored; selection by split and category targets.", ["ip2_dataset/data"])),
    ("B4", "D3 dayanıklılık + LoRA üçlüleri", b4_d3,
     ("data(ip2): D3 robustness set and LoRA triples",
      "Rebuilt on the new 5000 questions with the fixed negative selection.", ["ip2_dataset/data"])),
    ("B5", "D5 denetim katmanları", b5_d5,
     ("data(ip2): D5 audit layers and quality report",
      "Deterministic checks, reranker and decision-model audit, repairs and the split ROC-AUC metrics.", ["ip2_dataset/data"])),
    ("B6", "D4 insan kontrol paketleri", b6_d4,
     ("data(ip2): D4 human review exports",
      "Regenerated the human review CSV files.", ["ip2_dataset/data"])),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--force", default="")
    ap.add_argument("--from-stage", default="")
    args = ap.parse_args()

    st = load_state()
    started = not args.from_stage
    for sid, title, fn, commit in STAGES:
        if args.from_stage and sid == args.from_stage:
            started = True
        if not started or (args.only and sid != args.only):
            continue
        rec = st["stages"].get(sid, {})
        if rec.get("status") == "done" and sid != args.force and not args.only:
            continue
        try:
            check_control()
        except StopRequested:
            st["current"], st["message"] = None, "Durduruldu (aşama başlamadan önce)"
            save_state(st)
            return 0
        log = OPS / f"{sid}.log"
        st["current"] = sid
        st["stages"][sid] = {"title": title, "status": "running", "started": datetime.now().isoformat(timespec="seconds")}
        st["message"] = f"{sid} çalışıyor: {title}"
        save_state(st)
        try:
            fn(log)
            if sid in ("B1", "B2", "B3"):
                from ops.question_changes import build as build_changes

                build_changes()  # panelin "Soru Değişimi" sayfası için eski/yeni karşılaştırma kaydı
            if commit:
                subject, body, paths = commit
                sha = request_commit(subject, body, paths)
                st["stages"][sid]["commit"] = sha
            st["stages"][sid].update(status="done", ended=datetime.now().isoformat(timespec="seconds"))
            save_state(st)
        except StopRequested:
            st["stages"][sid].update(status="stopped")
            st["current"], st["message"] = None, f"{sid} durduruldu; aynı komutla devam edilir"
            save_state(st)
            return 0
        except Exception as e:  # noqa: BLE001
            st["stages"][sid].update(status="failed", error=str(e)[:600])
            st["current"], st["message"] = None, f"{sid} HATA: {str(e)[:200]}"
            save_state(st)
            print(f"[HATA] {sid}: {e}", file=sys.stderr)
            return 1
    st["current"], st["message"] = None, "Tüm aşamalar tamamlandı"
    save_state(st)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
