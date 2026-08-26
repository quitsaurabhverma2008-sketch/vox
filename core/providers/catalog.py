"""Provider catalog — every LLM source VOX can speak to.

Every entry speaks the OpenAI ``/chat/completions`` wire format (Ollama,
Gemini and Anthropic all expose OpenAI-compatible endpoints), so one
code path drives all of them. Free/paid status reflects public tier
info as of Aug 2026 — always confirm on the provider's own console.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    kind: str                      # local | cloud | gateway
    tier: str                      # free | freemium | paid
    base_url: str
    key_env: str = ""              # env var that supplies the key ("" = none)
    signup_url: str = ""           # where to get a key
    note: str = ""
    default_model: str = ""
    models: tuple[str, ...] = field(default_factory=tuple)
    needs_extra: dict[str, str] = field(default_factory=dict)  # e.g. account id


CATALOG: dict[str, Provider] = {p.id: p for p in [

    # ── LOCAL — ₹0, no internet needed ──────────────────────────────────
    Provider(
        id="ollama", name="Ollama", kind="local", tier="free",
        base_url="http://localhost:11434/v1",
        note="Runs on your machine. `ollama pull llama3:8b` then go.",
        default_model="llama3:8b",
        models=("llama3:8b", "llama3.2:3b", "qwen2.5:7b", "mistral", "gemma2"),
    ),
    Provider(
        id="lmstudio", name="LM Studio", kind="local", tier="free",
        base_url="http://localhost:1234/v1",
        note="Start the LM Studio local server (Developer tab).",
        default_model="local-model",
    ),
    Provider(
        id="llamacpp", name="llama.cpp server", kind="local", tier="free",
        base_url="http://127.0.0.1:8080/v1",
        note="llama-server binary; any dummy API key works.",
        default_model="local-model",
    ),
    Provider(
        id="vllm", name="vLLM", kind="local", tier="free",
        base_url="http://localhost:8000/v1",
        note="GPU serving: `vllm serve <model>`.",
        default_model="meta-llama/Llama-3.1-8B-Instruct",
    ),

    # ── CLOUD FREE TIER — key chahiye, paisa nahi ───────────────────────
    Provider(
        id="groq", name="Groq", kind="cloud", tier="free",
        base_url="https://api.groq.com/openai/v1",
        key_env="GROQ_API_KEY", signup_url="https://console.groq.com/keys",
        note="Free tier ~30 RPM / 14.4K req/day. Blazing fast LPU inference.",
        default_model="llama-3.3-70b-versatile",
        models=("llama-3.3-70b-versatile", "llama-3.1-8b-instant",
                "gpt-oss-120b", "gpt-oss-20b", "qwen/qwen3-32b"),
    ),
    Provider(
        id="gemini", name="Google Gemini", kind="cloud", tier="free",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        key_env="GEMINI_API_KEY", signup_url="https://aistudio.google.com/apikey",
        note="Free daily quota on Flash models, no card required.",
        default_model="gemini-2.5-flash",
        models=("gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-pro"),
    ),
    Provider(
        id="cerebras", name="Cerebras", kind="cloud", tier="free",
        base_url="https://api.cerebras.ai/v1",
        key_env="CEREBRAS_API_KEY", signup_url="https://cloud.cerebras.ai",
        note="Free ~1M tokens/day at extreme speed (~2000 tok/s).",
        default_model="llama-3.3-70b",
        models=("llama-3.3-70b", "llama3.1-8b", "gpt-oss-120b"),
    ),
    Provider(
        id="mistral", name="Mistral AI", kind="cloud", tier="free",
        base_url="https://api.mistral.ai/v1",
        key_env="MISTRAL_API_KEY", signup_url="https://console.mistral.ai/api-keys",
        note="Free experiment tier, no credit card.",
        default_model="mistral-small-latest",
        models=("mistral-small-latest", "mistral-medium-latest",
                "codestral-latest"),
    ),
    Provider(
        id="nvidia", name="NVIDIA NIM", kind="cloud", tier="freemium",
        base_url="https://integrate.api.nvidia.com/v1",
        key_env="NVIDIA_API_KEY", signup_url="https://build.nvidia.com",
        note="Free dev access ~40 RPM across 70+ models.",
        default_model="meta/llama-3.3-70b-instruct",
        models=("meta/llama-3.3-70b-instruct",
                "nvidia/llama-3.1-nemotron-70b-instruct",
                "deepseek-ai/deepseek-r1"),
    ),
    Provider(
        id="openrouter", name="OpenRouter", kind="gateway", tier="freemium",
        base_url="https://openrouter.ai/api/v1",
        key_env="OPENROUTER_API_KEY", signup_url="https://openrouter.ai/keys",
        note="Aggregator: `:free` suffix models are $0 (20 RPM / 200 RPD). "
             "Any upstream model reachable through it.",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        models=("meta-llama/llama-3.3-70b-instruct:free",
                "deepseek/deepseek-chat-v3-0324:free",
                "google/gemini-2.0-flash-exp:free",
                "qwen/qwen-2.5-72b-instruct:free"),
    ),
    Provider(
        id="sambanova", name="SambaNova Cloud", kind="cloud", tier="freemium",
        base_url="https://api.sambanova.ai/v1",
        key_env="SAMBANOVA_API_KEY", signup_url="https://cloud.sambanova.ai",
        note="Free tier ~200K tokens/day/model (fast custom silicon).",
        default_model="Meta-Llama-3.3-70B-Instruct",
        models=("Meta-Llama-3.3-70B-Instruct", "Llama-4-Maverick-17B-128E-Instruct"),
    ),
    Provider(
        id="cohere", name="Cohere", kind="cloud", tier="freemium",
        base_url="https://api.cohere.ai/compatibility/v1",
        key_env="COHERE_API_KEY", signup_url="https://dashboard.cohere.com/api-keys",
        note="Trial: 1,000 calls/month, non-commercial.",
        default_model="command-r7b-12-2024",
        models=("command-r7b-12-2024", "command-a-03-2025"),
    ),
    Provider(
        id="huggingface", name="HuggingFace Router", kind="gateway", tier="freemium",
        base_url="https://router.huggingface.co/v1",
        key_env="HF_TOKEN", signup_url="https://huggingface.co/settings/tokens",
        note="Monthly free inference credits, thousands of open models.",
        default_model="meta-llama/Llama-3.1-8B-Instruct",
    ),
    Provider(
        id="deepseek", name="DeepSeek", kind="cloud", tier="freemium",
        base_url="https://api.deepseek.com/v1",
        key_env="DEEPSEEK_API_KEY", signup_url="https://platform.deepseek.com",
        note="Signup bonus tokens; after that very cheap paid.",
        default_model="deepseek-chat",
        models=("deepseek-chat", "deepseek-reasoner"),
    ),
    Provider(
        id="together", name="Together AI", kind="cloud", tier="freemium",
        base_url="https://api.together.xyz/v1",
        key_env="TOGETHER_API_KEY", signup_url="https://api.together.ai",
        note="Signup credits; wide open-model catalogue.",
        default_model="meta-llama/Llama-3.3-70B-Instruct-Turbo",
    ),

    # ── KEYLESS (no sign-up at all — best effort) ───────────────────────
    Provider(
        id="pollinations", name="Pollinations", kind="gateway", tier="free",
        base_url="https://text.pollinations.ai/openai",
        note="Anonymous & free, best-effort reliability. No key needed.",
        default_model="openai",
        models=("openai", "mistral", "llama"),
    ),

    # ── PAID — full quality, billing enabled ────────────────────────────
    Provider(
        id="openai", name="OpenAI", kind="cloud", tier="paid",
        base_url="https://api.openai.com/v1",
        key_env="OPENAI_API_KEY", signup_url="https://platform.openai.com/api-keys",
        note="No free API tier; card required.",
        default_model="gpt-4o-mini",
        models=("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"),
    ),
    Provider(
        id="anthropic", name="Anthropic Claude", kind="cloud", tier="paid",
        base_url="https://api.anthropic.com/v1",
        key_env="ANTHROPIC_API_KEY", signup_url="https://console.anthropic.com",
        note="Paid only. OpenAI-compatible endpoint supported.",
        default_model="claude-sonnet-4-5",
        models=("claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-5"),
    ),
    Provider(
        id="xai", name="xAI Grok", kind="cloud", tier="paid",
        base_url="https://api.x.ai/v1",
        key_env="XAI_API_KEY", signup_url="https://console.x.ai",
        note="Paid; Grok family.",
        default_model="grok-3-fast",
        models=("grok-3-fast", "grok-4", "grok-3-mini"),
    ),

    # ── CUSTOM GATEWAY — LiteLLM proxy, your own router, anything ───────
    Provider(
        id="custom", name="Custom Gateway", kind="gateway", tier="free",
        base_url="",                                   # user provides
        key_env="CUSTOM_LLM_API_KEY",
        note="ANY OpenAI-compatible endpoint: LiteLLM proxy, OmniRoute "
             "(localhost:20128/v1), OpenWebUI, corporate router… Set the "
             "base URL below + optional key + model name.",
        default_model="auto",
    ),
]}

TIER_LABELS = {
    "free": "FREE", "freemium": "FREE TIER", "paid": "PAID",
}


def get(pid: str) -> Provider | None:
    return CATALOG.get(pid)


def list_all() -> list[dict]:
    return [
        {
            "id": p.id, "name": p.name, "kind": p.kind, "tier": p.tier,
            "tier_label": TIER_LABELS[p.tier], "base_url": p.base_url,
            "key_env": p.key_env, "signup_url": p.signup_url,
            "note": p.note, "default_model": p.default_model,
            "models": list(p.models),
            "needs_base_url": p.id == "custom" or not p.base_url,
            "needs_extra": p.needs_extra,
        }
        for p in sorted(CATALOG.values(),
                        key=lambda x: ({"local": 0, "gateway": 1}.get(x.kind, 1),
                                       {"free": 0, "freemium": 1, "paid": 2}[x.tier],
                                       x.name))
    ]


DEFAULT_CHAIN = ["ollama", "groq", "cerebras", "gemini", "mistral", "nvidia", "openrouter"]
