"""Unified LLM gateway — one wire format, every provider.

Key resolution order: secrets file → environment variable.
Every call is OpenAI ``POST {base_url}/chat/completions``; providers that
differ only in headers (Anthropic) are patched here.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import httpx

from core.providers import catalog
from core.providers.catalog import Provider

logger = logging.getLogger("vox.gateway")


class SecretsStore:
    """API keys persisted to data/secrets.json with 0600 perms."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text())
            except Exception:
                logger.exception("secrets file corrupt — starting fresh")
                self._data = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=2))
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get(self, pid: str, field: str = "api_key") -> str | None:
        return self._data.get(pid, {}).get(field) or None

    def set(self, pid: str, **fields: str) -> None:
        self._data.setdefault(pid, {}).update(fields)
        self._save()

    def delete(self, pid: str) -> None:
        self._data.pop(pid, None)
        self._save()

    def configured_ids(self) -> list[str]:
        return [pid for pid, v in self._data.items()
                if isinstance(v, dict) and v.get("api_key")]


class LLMGateway:
    CACHE_TTL_S = 24 * 3600

    def __init__(self, secrets_path: Path, timeout_s: float = 45.0,
                 cache_path: Path | None = None):
        self.secrets = SecretsStore(secrets_path)
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s))
        self.primary: str = "ollama"
        self.primary_model: str | None = None
        self.chain: list[str] = list(catalog.DEFAULT_CHAIN)
        self.cache_path = Path(cache_path) if cache_path else \
            Path(secrets_path).parent / "models_cache.json"
        self.model_cache: dict[str, dict] = {}
        self._load_model_cache()

    # ── key resolution ────────────────────────────────────────────────
    def resolve_key(self, p: Provider) -> str | None:
        return self.secrets.get(p.id, "api_key") or (
            os.getenv(p.key_env) if p.key_env else None)

    def base_url(self, p: Provider) -> str:
        override = self.secrets.get(p.id, "base_url")
        return (override or p.base_url).rstrip("/")

    def model_for(self, p: Provider, model: str | None = None) -> str:
        if p.id == "ollama":
            import config
            return model or self.secrets.get(p.id, "model") or config.OLLAMA_MODEL
        return (model or self.secrets.get(p.id, "model")
                or p.default_model or "local-model")

    # ── availability & health ─────────────────────────────────────────
    async def probe(self, p: Provider) -> bool:
        """Cheap liveness check per provider kind."""
        url = self.base_url(p)
        key = self.resolve_key(p)
        try:
            if p.id == "ollama":                      # native tags endpoint
                r = await self.client.get(url.replace("/v1", "") + "/api/tags",
                                          timeout=2.5)
                return r.status_code == 200
            if not url:
                return False
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            r = await self.client.get(f"{url}/models", headers=headers,
                                      timeout=3.0)
            return r.status_code in (200, 401)        # 401 = reachable+locked
        except Exception:
            return False

    async def health(self) -> dict:
        out = {}
        for p in catalog.CATALOG.values():
            has_key = bool(self.resolve_key(p)) or p.kind == "local"
            reachable = await self.probe(p) if (has_key and p.base_url) \
                or (p.id == "custom" and self.base_url(p)) else False
            out[p.id] = {"has_key": has_key, "reachable": reachable}
        return out

    # ── the one call ───────────────────────────────────────────────────
    async def chat(
        self,
        messages: list[dict],
        provider: str | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 300,
        fallback: bool = True,
    ) -> dict:
        """Try primary (or explicit) provider; walk the chain on failure."""
        tried: list[str] = []
        order: list[str] = []

        first = provider or self.primary
        if first != "auto":
            order.append(first)
        if fallback:
            order += [pid for pid in ([self.primary] + self.chain
                                      if provider in (None, "auto") else self.chain)
                      if pid not in order]

        last_err: Exception | None = None
        for pid in order:
            p = catalog.get(pid)
            if not p or pid in tried:
                continue
            tried.append(pid)
            if p.key_env and not self.resolve_key(p):
                continue                               # no key → skip silently
            try:
                result = await self._chat_one(p, messages, self.model_for(p, model),
                                              temperature, max_tokens)
                result["provider"] = pid
                result["tried"] = tried
                return result
            except Exception as exc:
                last_err = exc
                logger.warning("provider %s failed: %s", pid, exc)

        raise RuntimeError(
            f"No LLM provider answered (tried: {', '.join(tried) or 'none'}). "
            f"Last error: {last_err}")

    async def _chat_one(self, p: Provider, messages: list[dict], model: str,
                        temperature: float, max_tokens: int) -> dict:
        url = self.base_url(p)
        if not url:
            raise RuntimeError(f"{p.name}: no base URL configured")
        key = self.resolve_key(p)

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if p.id == "anthropic":
            headers["anthropic-version"] = "2023-06-01"

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        t0 = time.monotonic()
        r = await self.client.post(f"{url}/chat/completions",
                                   json=payload, headers=headers)
        latency_ms = round((time.monotonic() - t0) * 1000, 1)

        if r.status_code != 200:
            detail = r.text[:180]
            raise RuntimeError(f"HTTP {r.status_code}: {detail}")

        data = r.json()
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        usage = data.get("usage", {})
        tokens = usage.get("total_tokens") or (
            (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0))
        logger.info("%s/%s %dms tokens=%s", p.id, model, latency_ms, tokens)
        return {"text": (text or "").strip(), "tokens": int(tokens or 0),
                "latency_ms": latency_ms, "model": model}

    # ── model discovery (full lists, cached) ──────────────────────────
    def _load_model_cache(self) -> None:
        if self.cache_path.exists():
            try:
                self.model_cache = json.loads(self.cache_path.read_text())
            except Exception:
                self.model_cache = {}

    def _save_model_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.model_cache))
        except OSError as exc:
            logger.warning("model cache write failed: %s", exc)

    async def refresh_provider(self, p: Provider) -> dict:
        """Fetch the FULL live model list and cache it. No truncation."""
        url = self.base_url(p)
        key = self.resolve_key(p)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        entry = {"fetched_at": time.time(), "source": "static",
                 "models": list(p.models)}
        if url:
            try:
                r = await self.client.get(f"{url}/models", headers=headers,
                                          timeout=8)
                if r.status_code == 200:
                    ids = [m.get("id") for m in r.json().get("data", [])
                           if m.get("id")]
                    if ids:
                        entry = {
                            "fetched_at": time.time(),
                            "source": "live",
                            "models": sorted(ids),
                        }
            except Exception as exc:
                logger.debug("model fetch failed for %s: %s", p.id, exc)
        self.model_cache[p.id] = entry
        self._save_model_cache()
        return self._cache_entry_out(entry)

    async def get_models(self, p: Provider, force: bool = False) -> dict:
        """Cached full list; live-refresh when stale/missing or forced."""
        entry = self.model_cache.get(p.id)
        stale = (not entry
                 or time.time() - entry.get("fetched_at", 0) > self.CACHE_TTL_S)
        if force or stale:
            entry = await self.refresh_provider(p)
        return self._cache_entry_out(entry)

    @staticmethod
    def _cache_entry_out(entry: dict) -> dict:
        models = entry.get("models", [])
        return {
            "source": entry.get("source", "static"),
            "fetched_at": entry.get("fetched_at"),
            "count": len(models),
            "models": [
                {"id": m, "tier": "free" if ":free" in m else "standard"}
                for m in models
            ],
        }

    async def refresh_all(self, only: set[str] | None = None) -> dict[str, int]:
        """Background warm-up: every provider that could answer /models."""
        counts: dict[str, int] = {}
        for p in catalog.CATALOG.values():
            if not p.base_url and p.id != "custom":
                continue
            if p.id == "custom" and not self.base_url(p):
                continue
            has_key = bool(self.resolve_key(p)) or p.key_env == ""
            if only and p.id not in only:
                continue
            # keyless public listings still worth trying (openrouter/pollinations)
            if p.key_env and not has_key and p.id not in ("openrouter",):
                continue
            try:
                out = await self.refresh_provider(p)
                counts[p.id] = out["count"]
            except Exception as exc:
                logger.debug("refresh_all skip %s: %s", p.id, exc)
        logger.info("model cache warmed: %s", counts)
        return counts

    # ── quick test used by dashboard button ───────────────────────────
    async def test_provider(self, pid: str, model: str | None = None) -> dict:
        p = catalog.get(pid)
        if not p:
            raise RuntimeError("unknown provider")
        result = await self.chat(
            messages=[{"role": "user", "content": "Reply with exactly: OK"}],
            provider=pid, model=model, max_tokens=10, fallback=False)
        return result

    # ── settings helpers ──────────────────────────────────────────────
    def set_primary(self, pid: str, model: str | None = None) -> None:
        if pid == "auto":
            # pick best available: primary stays ollama unless absent
            return
        if catalog.get(pid):
            self.primary = pid
        if model:
            self.primary_model = model
            self.secrets.set(pid, model=model)

    async def close(self) -> None:
        await self.client.aclose()
