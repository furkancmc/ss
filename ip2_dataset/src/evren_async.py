"""İP2 Çoklu-Model EVREN API İstemcisi ve Kayıpsız Durum (State) Yöneticisi.

Özellikler:
  - Hesap toplamı (`<= 7`) ve model bazlı semaforlarla 429 limitine takılmadan paralel çalışma
    (`glm-5.3`: 2, `deepseek-v4.1-flash`: 4, `gemma-4-31b`: 4, `qwen3.8-flash-next`: 2, `qwen3-embedding-8b`: 4).
  - HTTP 429 / 503 durumlarında `Retry-After` başlığına uyarak otomatik bekleme + yeniden deneme.
  - `thinking: False` + `response_format={"type": "json_object"}` desteğiyle hızlı, temiz JSON çıktısı.
  - `pipeline_state.json` dosyasını canlı güncelleyerek `dashboard_server.py` panelini besler.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import APIStatusError, OpenAI

from ops.control import check_control

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

DATA_DIR = ROOT_DIR / "ip2_dataset" / "data"
STATE_PATH = DATA_DIR / "pipeline_state.json"

DEFAULT_MODEL_CONCURRENCY: dict[str, int] = {
    "glm-5.3": 2,
    "deepseek-v4.1-flash": 2,
    "gemma-4-31b": 2,
    "qwen3.8-flash-next": 2,
    "qwen3-embedding-8b": 4,
}

# Resmi EVREN normal saat (1M token başı CR) fiyat tablosu — yanıt başlığı yoksa canlı maliyet tahmini için
MODEL_PRICING_PER_1M: dict[str, tuple[float, float, float]] = {
    "deepseek-v4.1-flash": (0.567, 0.011, 2.268),
    "glm-5.3": (5.293, 0.982, 16.635),
    "gemma-4-31b": (0.378, 0.045, 1.285),
    "qwen3.8-flash-next": (0.567, 0.060, 1.776),
    "qwen3-embedding-8b": (0.037, 0.037, 0.0),
}


class StateTracker:
    """Canlı izleme panelinin okuduğu `pipeline_state.json` dosyasını thread-safe günceller."""

    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if STATE_PATH.exists():
            try:
                self.state: dict[str, Any] = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            except Exception:
                self.state = {}
        else:
            self.state = {}
        self.state.setdefault("completed_phases", [])
        self.state.setdefault(
            "metrics",
            {"calls": 0, "total_tokens": 0, "cached_tokens": 0, "credits": 0.0, "retries": 0},
        )
        self._flush()

    def _flush(self) -> None:
        raw = json.dumps(self.state, ensure_ascii=False, indent=2)
        tmp = STATE_PATH.with_suffix(".tmp")
        for _ in range(6):
            try:
                tmp.write_text(raw, encoding="utf-8")
                tmp.replace(STATE_PATH)
                return
            except PermissionError:
                time.sleep(0.06)
        try:
            STATE_PATH.write_text(raw, encoding="utf-8")
        except OSError:
            pass

    def set_phase(self, phase: str, status: str, message: str, progress_pct: float = 0.0) -> None:
        with self._lock:
            self.state["current_phase"] = phase
            self.state["status"] = status
            self.state["message"] = message
            self.state["progress_pct"] = round(progress_pct, 1)
            self.state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._flush()

    def mark_phase_done(self, phase: str, message: str) -> None:
        with self._lock:
            if phase not in self.state["completed_phases"]:
                self.state["completed_phases"].append(phase)
            self.state["current_phase"] = phase
            self.state["status"] = "done"
            self.state["message"] = message
            self.state["progress_pct"] = 100.0
            self.state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._flush()

    def add_model_metrics(self, model: str, tokens: int, cached: int, credits: float) -> None:
        """Model bazlı kümülatif sayaç (panel ve tezdeki "hangi model nerede" tablosu için)."""
        with self._lock:
            m = self.state.setdefault("models", {}).setdefault(
                model, {"calls": 0, "total_tokens": 0, "cached_tokens": 0, "credits": 0.0}
            )
            m["calls"] += 1
            m["total_tokens"] += tokens
            m["cached_tokens"] += cached
            m["credits"] = round(m["credits"] + credits, 6)
            self._flush()

    def add_metrics(self, calls: int = 0, total_tokens: int = 0, cached_tokens: int = 0, credits: float = 0.0, retries: int = 0) -> None:
        with self._lock:
            m = self.state["metrics"]
            m["calls"] = m.get("calls", 0) + calls
            m["total_tokens"] = m.get("total_tokens", 0) + total_tokens
            m["cached_tokens"] = m.get("cached_tokens", 0) + cached_tokens
            m["credits"] = round(m.get("credits", 0.0) + credits, 6)
            m["retries"] = m.get("retries", 0) + retries
            self._flush()


def extract_json_object(raw_text: str) -> Any:
    """Model yanıtından temiz JSON nesnesi veya dizisi ayıklar."""
    txt = (raw_text or "").strip()
    if not txt:
        raise ValueError("Boş model yanıtı")
    # Kod çiti temizle
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt).strip()
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        # En dış { ... } veya [ ... ] bloğunu yakala
        m = re.search(r"(\{.*\}|\[.*\])", txt, re.DOTALL)
        if m:
            return json.loads(m.group(1))
        raise


class MultiModelEvrenClient:
    """Semaforlu, `Retry-After` uyumlu çoklu-model EVREN istemcisi."""

    def __init__(self, tracker: StateTracker | None = None, global_limit: int = 4) -> None:
        base_url = os.environ.get("LLM_BASE_URL", "https://evren-llmapi.ssyz.org.tr/v1")
        api_key = os.environ["LLM_API_KEY"]
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=180.0, max_retries=0)
        self.tracker = tracker
        self._global_sem = threading.Semaphore(global_limit)
        self._model_sems = {m: threading.Semaphore(lim) for m, lim in DEFAULT_MODEL_CONCURRENCY.items()}
        self._lock = threading.Lock()
        self.stats: dict[str, dict[str, Any]] = {}

    def _get_sem(self, model: str) -> threading.Semaphore:
        with self._lock:
            if model not in self._model_sems:
                self._model_sems[model] = threading.Semaphore(2)
            return self._model_sems[model]

    def _record_usage(self, model: str, resp: Any) -> None:
        usage = getattr(resp, "usage", None)
        tot = getattr(usage, "total_tokens", 0) or 0
        cached = 0
        credits = 0.0
        if usage is not None:
            ptd = getattr(usage, "prompt_tokens_details", None)
            if ptd is not None:
                cached = getattr(ptd, "cached_tokens", 0) or 0
            ev = getattr(usage, "evren", None)
            if isinstance(ev, dict):
                try:
                    credits = float(ev.get("credits_charged") or 0.0)
                except (TypeError, ValueError):
                    credits = 0.0
            if credits == 0.0 and model in MODEL_PRICING_PER_1M:
                p_in, p_cache, p_out = MODEL_PRICING_PER_1M[model]
                pt = getattr(usage, "prompt_tokens", 0) or 0
                ct = getattr(usage, "completion_tokens", 0) or 0
                uncached = max(0, pt - cached)
                credits = (uncached * p_in + cached * p_cache + ct * p_out) / 1_000_000.0
        with self._lock:
            st = self.stats.setdefault(model, {"calls": 0, "total_tokens": 0, "cached_tokens": 0, "credits": 0.0})
            st["calls"] += 1
            st["total_tokens"] += tot
            st["cached_tokens"] += cached
            st["credits"] = round(st["credits"] + credits, 6)
        if self.tracker:
            self.tracker.add_metrics(calls=1, total_tokens=tot, cached_tokens=cached, credits=credits)
            self.tracker.add_model_metrics(model, tot, cached, credits)

    def chat_json(
        self,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 3072,
        temperature: float = 0.4,
        thinking: bool = False,
        seed: int | None = None,
        max_attempts: int = 10,
    ) -> dict[str, Any]:
        m_sem = self._get_sem(model)
        last_err: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            check_control()  # ops/control.json: pause bekler, stop temiz çıkış ister
            with self._global_sem, m_sem:
                try:
                    kwargs: dict[str, Any] = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                        "response_format": {"type": "json_object"},
                        "extra_body": {"thinking": thinking},
                    }
                    if seed is not None:
                        kwargs["seed"] = seed
                    resp = self.client.chat.completions.create(**kwargs)
                    self._record_usage(model, resp)
                    content = resp.choices[0].message.content or ""
                    parsed = extract_json_object(content)
                    if isinstance(parsed, list):
                        return {"items": parsed}
                    return parsed
                except APIStatusError as e:
                    last_err = e
                    if self.tracker:
                        self.tracker.add_metrics(retries=1)
                    retry_after = 0.0
                    if e.response is not None:
                        ra = e.response.headers.get("Retry-After")
                        if ra:
                            try:
                                retry_after = float(ra)
                            except ValueError:
                                retry_after = 0.0
                    wait_s = max(retry_after, min(30.0, 2.5 * attempt))
                    if e.status_code in (429, 500, 502, 503, 504):
                        time.sleep(wait_s)
                        continue
                    raise
                except Exception as e:
                    last_err = e
                    if self.tracker:
                        self.tracker.add_metrics(retries=1)
                    time.sleep(min(15.0, 2.0 * attempt))
        raise RuntimeError(f"{model} çağrısı {max_attempts} denemede başarısız: {last_err}")

    def embed_batch(self, texts: list[str], model: str = "qwen3-embedding-8b", dimensions: int = 1024, max_attempts: int = 6) -> list[list[float]]:
        m_sem = self._get_sem(model)
        last_err: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            with self._global_sem, m_sem:
                try:
                    resp = self.client.embeddings.create(
                        model=model,
                        input=texts,
                        dimensions=dimensions,
                    )
                    self._record_usage(model, resp)
                    return [d.embedding for d in sorted(resp.data, key=lambda x: x.index)]
                except APIStatusError as e:
                    last_err = e
                    if self.tracker:
                        self.tracker.add_metrics(retries=1)
                    ra = float(e.response.headers.get("Retry-After", 0) or 0) if e.response else 0.0
                    time.sleep(max(ra, min(25.0, 2.0 * attempt)))
                except Exception as e:
                    last_err = e
                    if self.tracker:
                        self.tracker.add_metrics(retries=1)
                    time.sleep(min(15.0, 2.0 * attempt))
        raise RuntimeError(f"Embedding batch başarısız: {last_err}")
