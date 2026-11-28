"""Tests for the model distillator and primary/fallback LLM router."""

from pathlib import Path
import httpx
import pytest

from app.config import Settings
from app.intelligence.llm_router import (
    call_llm_with_fallback,
    clear_model_cache,
    distill_and_rank_models,
    is_suitable_chat_model,
)


def test_distillator_filters_classifiers_embeddings_and_ranks_preferences():
    assert is_suitable_chat_model("text-embedding-004") is False
    assert is_suitable_chat_model("llama-guard-3-8b") is False
    assert is_suitable_chat_model("toxic-classifier-v1") is False
    assert is_suitable_chat_model("imagen-3.0-generate-002") is False
    assert is_suitable_chat_model("gemma-3-27b-it") is True

    raw_models = [
        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/imagen-3.0", "supportedGenerationMethods": ["predict"]},
        {"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemma-3-27b-it", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-hydrogen", "supportedGenerationMethods": ["generateContent"]},
    ]
    ranked = distill_and_rank_models(
        raw_models,
        preferred_families=["hydrogen", "gemma", "flash-lite", "flash"],
        default_model="gemma-3-27b-it",
    )
    assert "text-embedding-004" not in ranked
    assert "imagen-3.0" not in ranked
    assert ranked[0] == "gemini-hydrogen"
    assert ranked[1] == "gemma-3-27b-it"


@pytest.mark.asyncio
async def test_llm_router_falls_back_to_openrouter(monkeypatch, tmp_path: Path):
    clear_model_cache()
    calls = []

    class MockAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers=None, timeout=15.0):
            if "generativelanguage.googleapis.com" in url:
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {"name": "models/gemma-3-27b-it", "supportedGenerationMethods": ["generateContent"]},
                        ]
                    },
                    request=httpx.Request("GET", url),
                )
            return httpx.Response(
                200,
                json={"data": [{"id": "opencode/free", "architecture": {"output_modalities": ["text"]}}]},
                request=httpx.Request("GET", url),
            )

        async def post(self, url, json, headers=None, timeout=60.0):
            calls.append((url, json["model"]))
            if "generativelanguage.googleapis.com" in url:
                return httpx.Response(503, request=httpx.Request("POST", url))
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Cleaned summary from fallback."}}]},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)

    settings = Settings(
        data_dir=tmp_path,
        llm_api_key="primary-key",
        llm_fallback_api_key="fallback-key",
        llm_fallback_model="opencode/free",
    )
    result = await call_llm_with_fallback(settings, "sys", "user")
    assert result == "Cleaned summary from fallback."
    assert calls[0][1] == "gemma-3-27b-it"
    assert calls[1][1] == "opencode/free"
