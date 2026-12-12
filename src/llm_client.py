"""Evren OpenAI-uyumlu LLM istemcisi (deepseek-v4.1-flash).

`.env` dosyasından `LLM_API_KEY`, `LLM_BASE_URL` ve `LLM_MODEL` bilgilerini okur;
yapısal JSON çıktısı, otomatik yeniden deneme (exponential backoff) ve tez
raporlaması için token / reasoning_tokens / süre / kredi telemetrisi tutar.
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
from openai import OpenAI

from ops.control import check_control

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


def extract_json_payload(raw_text: str) -> Any:
    """Model yanıtından markdown kod bloğunu ayıklayıp JSON parse eder."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Boş LLM yanıtı")

    # ```json ... ``` bloğunu ayıkla
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # En dıştaki [...] veya {...} bloğunu bulmayı dene
        m_arr = re.search(r"(\[[\s\S]*\])", text)
        if m_arr:
            return json.loads(m_arr.group(1))
        m_obj = re.search(r"(\{[\s\S]*\})", text)
        if m_obj:
            return json.loads(m_obj.group(1))
        raise


class EvrenLLMClient:
    """Thread-safe OpenAI SDK sarmalayıcı + token/süre ölçümleyici."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 240.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("LLM_API_KEY")
        self.base_url = base_url or os.environ.get(
            "LLM_BASE_URL", "https://evren-llmapi.ssyz.org.tr/v1"
        )
        self.model = model or os.environ.get("LLM_MODEL", "deepseek-v4.1-flash")
        if not self.api_key:
            raise RuntimeError(
                "LLM_API_KEY tanımlı değil! Lütfen .env dosyasını kontrol edin."
            )

        self.client = OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=timeout,
        )
        self._lock = threading.Lock()
        self.metrics: dict[str, Any] = {
            "model": self.model,
            "base_url": self.base_url,
            "calls": 0,
            "failed_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
            "total_latency_sec": 0.0,
            "credits_charged": 0.0,
        }

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        retries: int = 5,
    ) -> Any:
        """Streaming (stream=True) yapısal JSON LLM çağrısı — proxy timeout'a takılmaz."""
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            check_control()  # ops/control.json: pause bekler, stop temiz çıkış ister
            t0 = time.time()
            try:
                stream = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_tokens=max_tokens,
                    temperature=temperature,
                    stream=True,
                    stream_options={"include_usage": True},
                )
                content_parts: list[str] = []
                usage = None
                for chunk in stream:
                    if getattr(chunk, "usage", None) is not None:
                        usage = chunk.usage
                    if chunk.choices:
                        delta = chunk.choices[0].delta
                        if delta and getattr(delta, "content", None):
                            content_parts.append(delta.content)

                dt = time.time() - t0
                content = "".join(content_parts)
                parsed = extract_json_payload(content)

                # Telemetri kaydı
                p_tok = getattr(usage, "prompt_tokens", 0) or 0 if usage else 0
                c_tok = getattr(usage, "completion_tokens", 0) or 0 if usage else 0
                t_tok = (getattr(usage, "total_tokens", 0) or (p_tok + c_tok)) if usage else 0
                r_tok = 0
                cr = 0.0
                if usage is not None:
                    cd = getattr(usage, "completion_tokens_details", None)
                    if cd is not None:
                        r_tok = getattr(cd, "reasoning_tokens", 0) or 0
                    extra = usage.model_dump() if hasattr(usage, "model_dump") else {}
                    evren_info = extra.get("evren") or {}
                    cr = float(evren_info.get("credits_charged_cr") or 0.0)

                with self._lock:
                    self.metrics["calls"] += 1
                    self.metrics["prompt_tokens"] += p_tok
                    self.metrics["completion_tokens"] += c_tok
                    self.metrics["reasoning_tokens"] += r_tok
                    self.metrics["total_tokens"] += t_tok
                    self.metrics["total_latency_sec"] = round(
                        self.metrics["total_latency_sec"] + dt, 2
                    )
                    self.metrics["credits_charged"] = round(
                        self.metrics["credits_charged"] + cr, 6
                    )

                return parsed
            except Exception as exc:
                last_err = exc
                with self._lock:
                    self.metrics["failed_calls"] += 1
                print(
                    f"    [LLM retry {attempt}/{retries}] {type(exc).__name__}: {str(exc)[:140]}",
                    flush=True,
                )
                if attempt < retries:
                    wait_s = 6.0 * attempt if "429" in str(exc) else 2.5 * attempt
                    time.sleep(wait_s)
        raise RuntimeError(f"LLM çağrısı {retries} denemede başarısız oldu: {last_err}")
