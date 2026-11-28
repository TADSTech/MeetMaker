"""Model distillator and primary/fallback LLM router."""

import logging
import re
import time
from dataclasses import dataclass
import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

# Patterns for models that must NEVER be selected for meeting text generation
EXCLUDED_MODEL_PATTERNS = re.compile(
    r"(embed|embedding|classifier|moderation|guard|shield|rerank|"
    r"imagen|veo|lyria|tts|whisper|audio|transcribe|robotics|"
    r"computer-use|deep-research|aqa|bison|gecko|vision-only)",
    re.IGNORECASE,
)


@dataclass
class _CachedModels:
    models: list[str]
    fetched_at: float


_MODEL_CACHE: dict[str, _CachedModels] = {}
CACHE_TTL_SECONDS = 3600.0


def clear_model_cache() -> None:
    """Clear the in-memory model discovery cache (useful for tests)."""
    _MODEL_CACHE.clear()


def is_suitable_chat_model(model_id: str, metadata: dict | None = None) -> bool:
    """Return True if a model ID and optional metadata represent a text chat model."""
    if not model_id or EXCLUDED_MODEL_PATTERNS.search(model_id):
        return False

    if metadata:
        # Gemini /models format
        methods = metadata.get("supportedGenerationMethods")
        if isinstance(methods, list) and "generateContent" not in methods:
            return False

        # OpenRouter /models format
        arch = metadata.get("architecture")
        if isinstance(arch, dict):
            out_mods = arch.get("output_modalities")
            if isinstance(out_mods, list) and "text" not in out_mods:
                return False

    return True


def _extract_version_score(model_id: str) -> tuple[int, ...]:
    """Extract numeric version tuple so newer models sort higher (e.g., 3 > 2.5 > 2.0)."""
    nums = re.findall(r"\d+", model_id)
    return tuple(int(n) for n in nums[:3]) if nums else (0,)


def distill_and_rank_models(
    raw_models: list[dict],
    preferred_families: list[str],
    default_model: str,
) -> list[str]:
    """Filter out unsuitable/classifier models and rank by efficiency & preference."""
    suitable: list[str] = []
    for item in raw_models:
        raw_id = str(item.get("id") or item.get("name") or "").strip()
        # Gemini /v1beta/models returns "models/gemini-2.5-flash"
        clean_id = raw_id.removeprefix("models/")
        if is_suitable_chat_model(clean_id, item):
            suitable.append(clean_id)

    if not suitable:
        return [default_model] if is_suitable_chat_model(default_model) else []

    def rank_key(model_id: str) -> tuple[int, tuple[int, ...], str]:
        lower = model_id.lower()
        family_rank = len(preferred_families)
        for idx, fam in enumerate(preferred_families):
            if fam.strip().lower() in lower:
                family_rank = idx
                break
        # Negate version tuple isn't needed if we sort reverse, so invert rank
        return (-family_rank, _extract_version_score(lower), lower)

    ranked = sorted(dict.fromkeys(suitable), key=rank_key, reverse=True)
    return ranked


async def fetch_available_models(
    client: httpx.AsyncClient,
    api_base: str,
    api_key: str,
    preferred_families: list[str],
    default_model: str,
) -> list[str]:
    """Query the provider's /models endpoint, distill suitable models, and cache."""
    cache_key = f"{api_base}:{api_key[:8]}"
    cached = _MODEL_CACHE.get(cache_key)
    if cached and (time.monotonic() - cached.fetched_at) < CACHE_TTL_SECONDS:
        return cached.models

    base = api_base.rstrip("/")
    raw_models: list[dict] = []

    try:
        if "generativelanguage.googleapis.com" in base:
            # Query Gemini's native /v1beta/models endpoint for live supportedGenerationMethods
            models_url = "https://generativelanguage.googleapis.com/v1beta/models"
            resp = await client.get(models_url, headers={"x-goog-api-key": api_key}, timeout=15.0)
            if resp.status_code == 200:
                raw_models = resp.json().get("models", [])
        else:
            resp = await client.get(
                f"{base}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15.0,
            )
            if resp.status_code == 200:
                raw_models = resp.json().get("data", [])
    except Exception as exc:
        logger.debug("Model discovery failed for %s: %s", base, exc)

    distilled = distill_and_rank_models(raw_models, preferred_families, default_model)
    _MODEL_CACHE[cache_key] = _CachedModels(models=distilled, fetched_at=time.monotonic())
    return distilled


async def _invoke_chat(
    client: httpx.AsyncClient,
    api_base: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
) -> str:
    url = f"{api_base.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    resp = await client.post(url, json=payload, headers=headers, timeout=60.0)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip()


async def call_llm_with_fallback(
    settings: Settings,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
) -> str | None:
    """Call primary LLM (with live model distillation), falling back to secondary provider."""
    providers: list[tuple[str, str, str, list[str]]] = []

    if settings.llm_api_key.strip():
        families = [f.strip() for f in settings.llm_preferred_families.split(",") if f.strip()]
        providers.append((
            settings.llm_api_base,
            settings.llm_api_key.strip(),
            settings.llm_model,
            families,
        ))

    if settings.llm_fallback_api_key.strip():
        providers.append((
            settings.llm_fallback_api_base,
            settings.llm_fallback_api_key.strip(),
            settings.llm_fallback_model,
            ["opencode/free", "openrouter/free", "gemma", "flash"],
        ))

    if not providers:
        return None

    async with httpx.AsyncClient() as client:
        for api_base, api_key, default_model, families in providers:
            candidates = await fetch_available_models(
                client, api_base, api_key, families, default_model
            )
            # Ensure explicit default_model is included if suitable and not already listed
            if is_suitable_chat_model(default_model) and default_model not in candidates:
                candidates = [default_model] + candidates

            # Try up to top 2 distilled candidates per provider
            for model in candidates[:2]:
                try:
                    return await _invoke_chat(
                        client, api_base, api_key, model, system_prompt, user_prompt, temperature
                    )
                except Exception as exc:
                    logger.warning("LLM call failed on %s (%s): %s", api_base, model, exc)

    return None
