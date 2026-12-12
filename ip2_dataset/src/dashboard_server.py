"""İP2 Canlı İzleme ve İnsan Doğrulama Paneli (http://localhost:8765).

Sıfır dış bağımlılıkla (yalnızca Python standart kütüphanesi `http.server`) çalışır.
`ip2_dataset/data/` altındaki canlı JSONL ve `pipeline_state.json` dosyalarını okuyarak:
  - Hangi iş paketinde / adımda (D0 → D1 → D2 → D3 → D4) olduğumuzu,
  - Üretilen / doğrulanan / elenen soru sayılarını ve 6 kategori dağılımını,
  - Model bazlı çağrı, token, kredi ve 429/retry durumunu,
  - Son üretilen soruları (soru, beklenen cevap, dayanak düğümler, kanıt alıntısı, jüri puanı)
    canlı olarak 2 saniyede bir yenileyerek gösterir;
  - D4 aşamasında tek tıkla İnsan Doğrulama (`Onayla / Düzelt / Reddet`) kaydı tutar.

Çalıştırma:
    python -m ip2_dataset.src.dashboard_server --port 8765
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ops.control import write_cmd

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "ip2_dataset" / "data"
STATE_PATH = DATA_DIR / "pipeline_state.json"
RAW_QA_PATH = DATA_DIR / "d1_raw_qa.jsonl"
VAL_GEMMA_PATH = DATA_DIR / "d2_val_gemma.jsonl"
VAL_QWEN_PATH = DATA_DIR / "d2_val_qwen.jsonl"
FINAL_QA_PATH = DATA_DIR / "dataset_qa_5000.jsonl"
ROB_TEST_PATH = DATA_DIR / "dataset_robustness_test_500.jsonl"
HUMAN_LOG_PATH = DATA_DIR / "d4_human_reviews.jsonl"


def read_jsonl_safe(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    rows.append(json.loads(s))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows


def build_status_payload(cat_filter: str = "", split_filter: str = "", search: str = "", source: str = "auto", limit: int = 40) -> dict[str, Any]:
    state: dict[str, Any] = {}
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    raw_rows = read_jsonl_safe(RAW_QA_PATH)
    gemma_rows = read_jsonl_safe(VAL_GEMMA_PATH)
    qwen_rows = read_jsonl_safe(VAL_QWEN_PATH)
    final_rows = read_jsonl_safe(FINAL_QA_PATH)
    rob_rows = read_jsonl_safe(ROB_TEST_PATH)
    human_rows = read_jsonl_safe(HUMAN_LOG_PATH)

    gemma_map = {r["id"]: r for r in gemma_rows if "id" in r}
    qwen_map = {r["id"]: r for r in qwen_rows if "id" in r}
    human_map = {r["id"]: r for r in human_rows if "id" in r}

    use_final = (source == "final") or (source == "auto" and len(final_rows) > 0)
    active_rows = final_rows if use_final else raw_rows

    by_cat = Counter(r.get("category", "unknown") for r in active_rows)
    by_split = Counter(r.get("split", "unknown") for r in active_rows)
    by_model = Counter(r.get("generator_model", "unknown") for r in active_rows)
    abstain_cnt = sum(1 for r in active_rows if r.get("must_abstain"))

    # Filtrelenmiş son sorular (en yeniler üstte)
    q_lower = search.strip().lower()
    filtered: list[dict[str, Any]] = []
    for r in reversed(active_rows):
        if cat_filter and r.get("category") != cat_filter:
            continue
        if split_filter and r.get("split") != split_filter:
            continue
        if q_lower:
            hay = f"{r.get('question','')} {r.get('expected_answer','')} {' '.join(r.get('gold_node_ids',[]))}".lower()
            if q_lower not in hay:
                continue
        rid = r.get("id", "")
        gm = gemma_map.get(rid)
        qw = qwen_map.get(rid)
        hm = human_map.get(rid)
        filtered.append(
            {
                "id": rid,
                "split": r.get("split"),
                "category": r.get("category"),
                "question": r.get("question"),
                "expected_answer": r.get("expected_answer"),
                "must_abstain": r.get("must_abstain", False),
                "gold_node_ids": r.get("gold_node_ids", []),
                "evidence_quote": r.get("evidence_quote", ""),
                "hop_count": r.get("hop_count", 0),
                "generator_model": r.get("generator_model", ""),
                "quote_verified": r.get("quote_verified", True),
                "gemma_score": gm.get("overall_score") if gm else r.get("gemma_score"),
                "qwen_score": qw.get("overall_score") if qw else r.get("qwen_score"),
                "human_status": hm.get("status") if hm else r.get("human_status", "pending"),
            }
        )
        if len(filtered) >= limit:
            break

    return {
        "server_time": time.strftime("%H:%M:%S"),
        "state": state,
        "counts": {
            "raw_qa": len(raw_rows),
            "val_gemma": len(gemma_map),
            "val_qwen": len(qwen_map),
            "final_qa": len(final_rows),
            "robustness_test": len(rob_rows),
            "human_reviewed": len(human_map),
            "abstain_count": abstain_cnt,
        },
        "active_source": "final" if use_final else "raw",
        "by_category": dict(by_cat),
        "by_split": dict(by_split),
        "by_model": dict(by_model),
        "recent_items": filtered,
    }


HTML_PAGE = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>İP2 Canlı Üretim & Doğrulama Paneli</title>
<style>
  :root {
    --bg: #0b1120; --card: #111827; --card2: #1e293b; --border: #263248;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --green: #22c55e;
    --amber: #f59e0b; --red: #ef4444; --purple: #a78bfa;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: 'Segoe UI', system-ui, sans-serif; background: var(--bg); color: var(--text); }
  .wrap { max-width: 1380px; margin: 0 auto; padding: 18px 22px 48px; }
  header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 14px; margin-bottom: 18px; }
  h1 { font-size: 20px; margin: 0; display: flex; align-items: center; gap: 10px; }
  .pill { font-size: 12px; padding: 4px 10px; border-radius: 999px; font-weight: 600; background: rgba(56,189,248,.15); color: var(--accent); border: 1px solid rgba(56,189,248,.35); }
  .pill.ok { background: rgba(34,197,94,.15); color: var(--green); border-color: rgba(34,197,94,.4); }
  .pill.warn { background: rgba(245,158,11,.15); color: var(--amber); border-color: rgba(245,158,11,.4); }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin-bottom: 16px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
  .k { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
  .v { font-size: 26px; font-weight: 700; margin-top: 4px; }
  .sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
  .phases { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }
  .phase { flex: 1; min-width: 140px; padding: 10px 12px; border-radius: 10px; background: var(--card); border: 1px solid var(--border); font-size: 13px; }
  .phase.active { border-color: var(--accent); background: rgba(56,189,248,.1); }
  .phase.done { border-color: var(--green); background: rgba(34,197,94,.08); }
  .bar-bg { height: 10px; background: var(--card2); border-radius: 999px; overflow: hidden; margin-top: 8px; }
  .bar-fg { height: 100%; background: linear-gradient(90deg, var(--accent), var(--purple)); transition: width .35s ease; }
  .cat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; margin-bottom: 18px; }
  .cat-item { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; font-size: 13px; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 14px; }
  input, select, button { background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; font-size: 13px; }
  button { cursor: pointer; font-weight: 600; }
  button:hover { border-color: var(--accent); }
  .q-list { display: flex; flex-direction: column; gap: 10px; }
  .q-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
  .q-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag { font-size: 11px; padding: 2px 8px; border-radius: 6px; background: var(--card2); color: #cbd5e1; border: 1px solid var(--border); }
  .tag.cat { color: var(--accent); border-color: rgba(56,189,248,.35); }
  .tag.abstain { color: var(--amber); border-color: rgba(245,158,11,.4); }
  .tag.ok { color: var(--green); border-color: rgba(34,197,94,.4); }
  .q-text { font-size: 15px; font-weight: 600; margin-bottom: 6px; color: #f8fafc; }
  .a-text { font-size: 13.5px; color: #cbd5e1; line-height: 1.48; margin-bottom: 8px; }
  .quote { font-size: 12px; color: var(--muted); border-left: 3px solid var(--border); padding-left: 10px; margin-bottom: 8px; }
  .nodes { font-family: ui-monospace, Consolas, monospace; font-size: 11.5px; color: var(--purple); }
  .actions { display: flex; gap: 6px; margin-top: 8px; }
  .btn-ok { border-color: rgba(34,197,94,.5); color: var(--green); }
  .btn-no { border-color: rgba(239,68,68,.5); color: var(--red); }
</style>
</head>
<body>
<div style="padding:6px 14px;background:#161b22;font-size:13px"><a href="/ops" style="color:#58a6ff">▶ Akış paneli: aşamalar, duraklat/durdur, model kullanımı, soru değişimi</a></div>
<div class="wrap">
  <header>
    <h1>⚡ İP2 Canlı Veri Seti Üretim & Doğrulama Paneli <span id="phaseBadge" class="pill">Yükleniyor...</span></h1>
    <div style="display:flex;gap:10px;align-items:center;font-size:13px;color:var(--muted)">
      <span id="liveNote">2 sn otomatik yenileme</span>
      <span id="clock">--:--:--</span>
    </div>
  </header>

  <div class="phases" id="phasesBar"></div>

  <div class="card" style="margin-bottom:16px">
    <div style="display:flex;justify-content:space-between;align-items:center;font-size:13px">
      <strong id="stepMsg">Başlatılıyor...</strong>
      <span id="pctLabel" style="font-weight:700;color:var(--accent)">0%</span>
    </div>
    <div class="bar-bg"><div id="mainBar" class="bar-fg" style="width:0%"></div></div>
    <div class="sub" id="apiMeta"></div>
  </div>

  <div class="grid">
    <div class="card"><div class="k">Ham Üretilen (D1)</div><div class="v" id="cRaw">0</div><div class="sub" id="cModels">-</div></div>
    <div class="card"><div class="k">Doğrulama (Gemma / Qwen)</div><div class="v" id="cVal">0 / 0</div><div class="sub">Çift-Aile Uzlaşı</div></div>
    <div class="card"><div class="k">Nihai Veri Seti (D2)</div><div class="v" style="color:var(--green)" id="cFinal">0</div><div class="sub" id="cSplit">Hedef: 5.000</div></div>
    <div class="card"><div class="k">Bilgi Yetersiz (%15)</div><div class="v" style="color:var(--amber)" id="cAbstain">0</div><div class="sub">Halüsinasyon Direnci</div></div>
    <div class="card"><div class="k">Dayanıklılık Test (D3)</div><div class="v" style="color:var(--purple)" id="cRob">0</div><div class="sub">4 Senaryo × 125 = 500</div></div>
    <div class="card"><div class="k">İnsan Onayı (D4)</div><div class="v" id="cHuman">0</div><div class="sub">Gold Test Kontrol</div></div>
  </div>

  <div class="cat-grid" id="catGrid"></div>

  <div class="toolbar">
    <input id="searchBox" type="text" placeholder="Soru, cevap veya madde ID ara (ör. 5202, KHK:375)..." style="flex:1;min-width:240px" />
    <select id="catSel">
      <option value="">Tüm Kategoriler</option>
      <option value="single_article">Tek-Madde (single_article)</option>
      <option value="definition">Tanım (definition)</option>
      <option value="multi_hop">Çok-Sekmeli (multi_hop)</option>
      <option value="law_regulation">Kanun + Yönetmelik (law_regulation)</option>
      <option value="authority_temporal">Yetki / Mülga (authority_temporal)</option>
      <option value="abstention">Bilgi Yetersiz (abstention)</option>
    </select>
    <select id="splitSel">
      <option value="">Tüm Bölümler</option>
      <option value="test">Gold Test</option>
      <option value="val">Val</option>
      <option value="train">Train</option>
    </select>
    <button id="toggleAuto" onclick="toggleAuto()">Duraklat</button>
    <button onclick="refresh()">Şimdi Yenile</button>
  </div>

  <div class="q-list" id="qList"></div>
</div>

<script>
const PHASES = [
  {id: "D0", label: "D0: Havuz & Embedding"},
  {id: "D1", label: "D1: 5.800 Ham Üretim"},
  {id: "D2", label: "D2: Çift-Aile Doğrulama → 5.000"},
  {id: "D3", label: "D3: Dayanıklılık & LoRA Üçlüsü"},
  {id: "D4", label: "D4: İnsan Kontrol Paketi"},
  {id: "D5", label: "D5: Tez & Push"}
];
const CAT_LABELS = {
  single_article: "1. Tek-Madde (%20)",
  definition: "2. Tanımlar (%10)",
  multi_hop: "3. Çok-Sekmeli 1-3 Hop (%25)",
  law_regulation: "4. Kanun + Yönetmelik (%20)",
  authority_temporal: "5. Kurum Yetki / Mülga (%10)",
  abstention: "6. Bilgi Yetersiz (%15)"
};
let autoOn = true;
function toggleAuto(){ autoOn = !autoOn; document.getElementById("toggleAuto").textContent = autoOn ? "Duraklat" : "Devam Et"; }
function esc(s){ return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }

async function vote(id, status){
  await fetch("/api/review", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({id, status})});
  refresh();
}

async function refresh(){
  const q = encodeURIComponent(document.getElementById("searchBox").value);
  const cat = encodeURIComponent(document.getElementById("catSel").value);
  const sp = encodeURIComponent(document.getElementById("splitSel").value);
  try {
    const r = await fetch(`/api/status?search=${q}&category=${cat}&split=${sp}&limit=35`);
    const d = await r.json();
    document.getElementById("clock").textContent = "Son güncelleme: " + d.server_time;
    const st = d.state || {};
    const cur = st.current_phase || "D0";
    document.getElementById("phaseBadge").textContent = cur + " · " + (st.status || "bekliyor");
    document.getElementById("phaseBadge").className = "pill " + (st.status === "done" ? "ok" : "warn");
    document.getElementById("stepMsg").textContent = st.message || "Hazırlanıyor...";
    const pct = Math.min(100, Math.round(st.progress_pct || 0));
    document.getElementById("pctLabel").textContent = pct + "%";
    document.getElementById("mainBar").style.width = pct + "%";

    const m = st.metrics || {};
    document.getElementById("apiMeta").textContent =
      `Çağrı: ${m.calls||0} | Token: ${(m.total_tokens||0).toLocaleString("tr-TR")} (Önbellek: ${(m.cached_tokens||0).toLocaleString("tr-TR")}) | Kredi: ${(m.credits||0).toFixed(3)} CR | 429/Retry: ${m.retries||0}`;

    const doneSet = new Set(st.completed_phases || []);
    document.getElementById("phasesBar").innerHTML = PHASES.map(p => {
      const cls = doneSet.has(p.id) ? "phase done" : (cur === p.id ? "phase active" : "phase");
      const icon = doneSet.has(p.id) ? "✅" : (cur === p.id ? "⏳" : "○");
      return `<div class="${cls}"><strong>${icon} ${p.label}</strong></div>`;
    }).join("");

    document.getElementById("cRaw").textContent = (d.counts.raw_qa||0).toLocaleString("tr-TR");
    document.getElementById("cVal").textContent = `${d.counts.val_gemma||0} / ${d.counts.val_qwen||0}`;
    document.getElementById("cFinal").textContent = (d.counts.final_qa||0).toLocaleString("tr-TR");
    document.getElementById("cAbstain").textContent = (d.counts.abstain_count||0).toLocaleString("tr-TR");
    document.getElementById("cRob").textContent = (d.counts.robustness_test||0).toLocaleString("tr-TR");
    document.getElementById("cHuman").textContent = (d.counts.human_reviewed||0).toLocaleString("tr-TR");
    document.getElementById("cModels").textContent = Object.entries(d.by_model||{}).map(([k,v])=>`${k}: ${v}`).join(" · ") || "-";
    document.getElementById("cSplit").textContent = Object.entries(d.by_split||{}).map(([k,v])=>`${k}=${v}`).join(" | ") || "Hedef: 5.000";

    const cats = d.by_category || {};
    document.getElementById("catGrid").innerHTML = Object.entries(CAT_LABELS).map(([k,lbl]) =>
      `<div class="cat-item"><div style="color:var(--muted);font-size:12px">${lbl}</div><div style="font-size:20px;font-weight:700;margin-top:2px">${(cats[k]||0).toLocaleString("tr-TR")}</div></div>`
    ).join("");

    const listEl = document.getElementById("qList");
    if(!d.recent_items || !d.recent_items.length){
      listEl.innerHTML = `<div class="card" style="color:var(--muted)">Henüz soru üretilmedi — D0 tamamlanınca sorular canlı olarak buraya akacak...</div>`;
    } else {
      listEl.innerHTML = d.recent_items.map(item => `
        <div class="q-card">
          <div class="q-head">
            <div class="tags">
              <span class="tag">${esc(item.id)}</span>
              <span class="tag cat">${esc(item.category)}</span>
              <span class="tag">${esc(item.split)}</span>
              <span class="tag">${esc(item.generator_model)}</span>
              ${item.hop_count > 0 ? `<span class="tag">Hop:${item.hop_count}</span>` : ""}
              ${item.must_abstain ? `<span class="tag abstain">BİLGİ YETERSİZ</span>` : ""}
              ${item.gemma_score != null ? `<span class="tag ok">Gemma:${item.gemma_score}/5</span>` : ""}
              ${item.qwen_score != null ? `<span class="tag ok">Qwen:${item.qwen_score}/5</span>` : ""}
              ${item.human_status && item.human_status !== "pending" ? `<span class="tag ok">İnsan:${esc(item.human_status)}</span>` : ""}
            </div>
          </div>
          <div class="q-text">${esc(item.question)}</div>
          <div class="a-text">${esc(item.expected_answer)}</div>
          ${item.evidence_quote ? `<div class="quote">Kanıt: "${esc(item.evidence_quote)}"</div>` : ""}
          <div class="nodes">Dayanak: ${esc((item.gold_node_ids||[]).join(" , ") || "(Boş / Kapsam Dışı)")}</div>
          <div class="actions">
            <button class="btn-ok" onclick="vote('${esc(item.id)}','approved')">✓ Onayla</button>
            <button class="btn-no" onclick="vote('${esc(item.id)}','rejected')">✗ Reddet</button>
          </div>
        </div>
      `).join("");
    }
  } catch(e) { console.error(e); }
}

document.getElementById("searchBox").addEventListener("input", () => refresh());
document.getElementById("catSel").addEventListener("change", () => refresh());
document.getElementById("splitSel").addEventListener("change", () => refresh());
refresh();
setInterval(() => { if(autoOn) refresh(); }, 2500);
</script>
</body>
</html>
"""


OPS_DIR = ROOT_DIR / "ops"


def build_ops_payload() -> dict[str, Any]:
    """Akış (ops/run_state.json), kontrol komutu, model sayaçları ve aktif aşama log kuyruğu."""
    def _load(p: Path, default: Any) -> Any:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    run = _load(OPS_DIR / "run_state.json", {"stages": {}, "current": None, "message": "Akış henüz başlamadı"})
    ctrl = _load(OPS_DIR / "control.json", {"cmd": "run"})
    st = _load(STATE_PATH, {})
    tail: list[str] = []
    cur = run.get("current")
    if cur:
        try:
            tail = (OPS_DIR / f"{cur}.log").read_text(encoding="utf-8", errors="replace").splitlines()[-14:]
        except OSError:
            tail = []
    return {
        "run": run, "control": ctrl.get("cmd", "run"), "tail": tail,
        "models": st.get("models", {}), "metrics": st.get("metrics", {}),
        "phase": st.get("current_phase"), "message": st.get("message"),
    }


def build_changes_payload(status: str, category: str, split: str, search: str, limit: int) -> dict[str, Any]:
    rows = read_jsonl_safe(OPS_DIR / "question_changes.jsonl")
    counts = Counter(r["status"] for r in rows)
    reasons = Counter(r["reason"] for r in rows if r["status"] == "elenen")
    sel = [
        r for r in rows
        if (not status or r["status"] == status) and (not category or r["category"] == category)
        and (not split or r["split"] == split)
        and (not search or search.lower() in (r["question"] + " " + r["id"]).lower())
    ]
    return {"counts": dict(counts), "reasons": dict(reasons), "total": len(sel), "items": sel[:limit]}


OPS_PAGE = """<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>İP1 + İP2 Akış Paneli</title>
<style>
body{font-family:system-ui,Segoe UI,sans-serif;background:#0f1419;color:#e6edf3;margin:0;padding:18px}
a{color:#58a6ff}h1{font-size:20px;margin:0 0 4px}.muted{color:#8b949e;font-size:13px}
.row{display:flex;gap:14px;flex-wrap:wrap;margin:12px 0}.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:12px;flex:1;min-width:300px}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:5px 8px;border-bottom:1px solid #21262d;text-align:left;vertical-align:top}
.s-done{color:#3fb950}.s-running{color:#d29922}.s-failed{color:#f85149}.s-stopped{color:#8b949e}
button{background:#238636;color:#fff;border:0;border-radius:6px;padding:7px 14px;cursor:pointer;margin-right:6px;font-size:14px}
button.warn{background:#9e6a03}button.stop{background:#da3633}
pre{background:#010409;padding:8px;border-radius:6px;font-size:12px;overflow:auto;max-height:230px;white-space:pre-wrap}
select,input{background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:6px;padding:5px}
.tag{padding:1px 7px;border-radius:10px;font-size:12px}.t-korunan{background:#12261e;color:#3fb950}.t-elenen{background:#3d1d20;color:#f85149}.t-yeni{background:#102a43;color:#58a6ff}
</style></head><body>
<h1>İP1 + İP2 Akış Paneli</h1>
<div class="muted"><a href="/">Soru paneli</a> · <span id="msg"></span> · son yenileme <span id="ts"></span></div>
<div class="row"><div class="card"><b>Kontrol</b> <span id="ctrl" class="muted"></span><br><br>
<button onclick="ctl('pause')" class="warn">⏸ Duraklat</button><button onclick="ctl('run')">▶ Devam</button><button onclick="ctl('stop')" class="stop">⏹ Durdur</button>
<p class="muted">Duraklat: çağrılar bekler, veri kaybolmaz. Durdur: temiz çıkış; aynı komutla kaldığı yerden devam edilir.</p></div>
<div class="card"><b>Model kullanımı</b><table id="models"></table></div></div>
<div class="row"><div class="card"><b>Aşamalar</b><table id="stages"></table></div>
<div class="card"><b>Aktif aşama günlüğü</b><pre id="tail"></pre></div></div>
<div class="card"><b>Soru değişimi</b> <span id="counts" class="muted"></span><br><br>
<select id="f_status" onchange="loadCh()"><option value="">tümü</option><option>korunan</option><option>elenen</option><option>yeni</option></select>
<select id="f_cat" onchange="loadCh()"><option value="">kategori</option><option>single_article</option><option>definition</option><option>multi_hop</option><option>law_regulation</option><option>authority_temporal</option><option>abstention</option></select>
<select id="f_split" onchange="loadCh()"><option value="">bölünme</option><option>train</option><option>val</option><option>test</option></select>
<input id="f_q" placeholder="ara..." oninput="loadCh()"> <span id="reasons" class="muted"></span>
<table id="ch" style="margin-top:10px"></table></div>
<script>
const esc=s=>String(s??"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
async function ctl(cmd){await fetch("/api/control",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({cmd})});load();}
async function load(){const d=await (await fetch("/api/ops")).json();
 document.getElementById("msg").textContent=d.run.message||"";document.getElementById("ts").textContent=new Date().toLocaleTimeString();
 document.getElementById("ctrl").textContent="durum: "+d.control;
 const st=d.run.stages||{};document.getElementById("stages").innerHTML="<tr><th>Aşama</th><th>Durum</th><th>Commit</th></tr>"+Object.entries(st).map(([k,v])=>`<tr><td>${k} ${esc(v.title)}</td><td class="s-${v.status}">${v.status}${v.error?"<br>"+esc(v.error):""}</td><td>${esc(v.commit||"")}</td></tr>`).join("");
 document.getElementById("tail").textContent=(d.tail||[]).join("\\n");
 const m=d.models||{};document.getElementById("models").innerHTML="<tr><th>Model</th><th>Çağrı</th><th>Token</th><th>Kredi</th></tr>"+Object.entries(m).map(([k,v])=>`<tr><td>${esc(k)}</td><td>${v.calls}</td><td>${v.total_tokens}</td><td>${v.credits}</td></tr>`).join("")+`<tr><td><b>Toplam</b></td><td>${d.metrics.calls||0}</td><td>${d.metrics.total_tokens||0}</td><td>${d.metrics.credits||0}</td></tr>`;}
async function loadCh(){const q=new URLSearchParams({status:f_status.value,category:f_cat.value,split:f_split.value,search:f_q.value,limit:60});
 const d=await (await fetch("/api/changes?"+q)).json();
 document.getElementById("counts").textContent=Object.entries(d.counts).map(([k,v])=>k+": "+v).join(" · ");
 document.getElementById("reasons").textContent=Object.entries(d.reasons).map(([k,v])=>k+": "+v).join(" · ");
 document.getElementById("ch").innerHTML="<tr><th>Durum</th><th>Kategori/Bölünme</th><th>Soru</th><th>Model</th><th>Son sette</th></tr>"+d.items.map(r=>`<tr><td><span class="tag t-${r.status}">${r.status}</span>${r.reason?"<br><span class=muted>"+esc(r.reason)+"</span>":""}</td><td>${esc(r.category)}<br><span class="muted">${esc(r.split)}</span></td><td>${esc(r.question)}</td><td>${esc(r.model)}</td><td>${r.in_final?"✓":""}</td></tr>`).join("");}
load();loadCh();setInterval(load,3000);setInterval(loadCh,15000);
</script></body></html>"""


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return  # Konsolu HTTP loglarıyla kirletme

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            raw = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if parsed.path == "/ops":
            raw = OPS_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if parsed.path == "/api/ops":
            self._send_json(build_ops_payload())
            return
        if parsed.path == "/api/changes":
            qs = parse_qs(parsed.query)
            self._send_json(
                build_changes_payload(
                    qs.get("status", [""])[0], qs.get("category", [""])[0], qs.get("split", [""])[0],
                    qs.get("search", [""])[0], int(qs.get("limit", ["60"])[0]),
                )
            )
            return
        if parsed.path == "/api/status":
            qs = parse_qs(parsed.query)
            payload = build_status_payload(
                cat_filter=qs.get("category", [""])[0],
                split_filter=qs.get("split", [""])[0],
                search=qs.get("search", [""])[0],
                source=qs.get("source", ["auto"])[0],
                limit=int(qs.get("limit", ["35"])[0]),
            )
            self._send_json(payload)
            return
        self.send_error(404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/control":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            cmd = body.get("cmd")
            if cmd not in ("run", "pause", "stop"):
                self._send_json({"ok": False, "error": "geçersiz komut"}, 400)
                return
            write_cmd(cmd)
            self._send_json({"ok": True, "cmd": cmd})
            return
        if parsed.path == "/api/review":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            rec = {
                "id": body.get("id"),
                "status": body.get("status"),
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            with HUMAN_LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._send_json({"ok": True})
            return
        self.send_error(404)


def main() -> None:
    parser = argparse.ArgumentParser(description="İP2 Canlı İzleme Paneli")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", type=str, default="127.0.0.1")
    args = parser.parse_args()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"[İP2 CANLI PANEL] http://{args.host}:{args.port} adresinde çalışıyor...", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
