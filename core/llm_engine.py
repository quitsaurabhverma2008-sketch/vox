"""LLM engine — thin façade over the multi-provider gateway.

Keeps the historic ``generate()/health()`` surface so the voice bridge,
WhatsApp channel and REST layer don't care which of the ~20 providers
actually answered.
"""
from __future__ import annotations

import logging
from pathlib import Path

from core.providers import LLMGateway
from core.providers.catalog import get as get_provider

logger = logging.getLogger("vox.llm")

SYSTEM_FALLBACK_REPLY = (
    "I'm sorry, my language model is unreachable right now. "
    "Please check your configured providers in the Model Hub."
)


class LLMEngine:
    def __init__(self, secrets_path: Path,
                 temperature: float = 0.7,
                 max_tokens: int = 300,
                 timeout_s: float = 45.0):
        self.gateway = LLMGateway(Path(secrets_path), timeout_s=timeout_s)
        self.temperature = temperature
        self.max_tokens = max_tokens

    # ── generation ─────────────────────────────────────────────────────
    async def generate(
        self,
        user_text: str,
        system_prompt: str,
        history: list[dict] | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict:
        messages: list[dict] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if history:
            messages.extend(history[-8:])
        messages.append({"role": "user", "content": user_text})

        try:
            result = await self.gateway.chat(
                messages=messages,
                provider=(None if provider in (None, "auto") else provider),
                model=model,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
            )
        except RuntimeError as exc:
            logger.error("all providers failed: %s", exc)
            return {
                "text": SYSTEM_FALLBACK_REPLY,
                "provider": "none",
                "tokens": 0,
                "latency_ms": 0.0,
            }

        logger.info("LLM %s/%s %dms: %r",
                    result["provider"], result.get("model"),
                    result["latency_ms"], result["text"][:60])
        return {
            "text": result["text"],
            "provider": result["provider"],
            "model": result.get("model", ""),
            "tokens": result.get("tokens", 0),
            "latency_ms": result.get("latency_ms", 0.0),
        }

    # ── health ─────────────────────────────────────────────────────────
    async def probe_ollama(self) -> bool:
        ollama = get_provider("ollama")
        return bool(ollama and await self.gateway.probe(ollama))

    async def health(self) -> dict:
        providers = await self.gateway.health()
        groq_ok = providers.get("groq", {}).get("has_key", False)
        ollama_up = providers.get("ollama", {}).get("reachable", False)
        return {
            # legacy fields kept for dashboard compatibility
            "ollama_available": ollama_up,
            "ollama_model": self.gateway.model_for(get_provider("ollama")),
            "groq_configured": groq_ok,
            "primary": self.gateway.primary,
            "primary_model": self.gateway.primary_model,
            "chain": self.gateway.chain,
            "providers": providers,
        }

    # ── settings ───────────────────────────────────────────────────────
    def set_primary(self, pid: str, model: str | None = None) -> None:
        self.gateway.set_primary(pid, model)

    @property
    def default_provider(self) -> str:
        return self.gateway.primary

    @default_provider.setter
    def default_provider(self, value: str) -> None:
        if value == "auto":
            return                              # chain decides
        if value == "ollama":                   # legacy alias
            self.gateway.primary = "ollama"
        elif get_provider(value):
            self.gateway.primary = value

    async def close(self) -> None:
        await self.gateway.close()
