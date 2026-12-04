"""LLM provider abstraction with offline deterministic engine + real Anthropic/OpenAI/Bedrock/Vertex adapters."""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from typing import Any

import httpx

from src.config import Settings
from src.telemetry.tracer import estimate_tokens


class LLMResponse:
    """Normalized LLM generation response with token usage telemetry."""

    def __init__(
        self,
        text: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        duration_ms: float,
        structured: dict[str, Any] | None = None,
    ) -> None:
        self.text = text
        self.model = model
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.duration_ms = duration_ms
        self.structured = structured


class BaseLLMProvider(ABC):
    """Interface implemented by offline deterministic and cloud LLM providers."""

    provider_name: str = "base"

    @abstractmethod
    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        model_tier: str = "fast",
        deterministic_output: str | None = None,
    ) -> LLMResponse:
        """Generate completion text with accurate token and latency accounting."""


class DeterministicEngineProvider(BaseLLMProvider):
    """Zero-network deterministic reasoning provider with realistic BPE token & cost accounting.

    Uses Haiku-equivalent pricing for scoped fast stages and Sonnet-equivalent pricing
    when heavy monolithic prompts are requested.
    """

    provider_name = "deterministic"

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        model_tier: str = "fast",
        deterministic_output: str | None = None,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        model = "deterministic-haiku" if model_tier == "fast" else "deterministic-sonnet"
        output_text = deterministic_output or "{}"
        prompt_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
        completion_tokens = estimate_tokens(output_text)
        elapsed_ms = max(0.35, (time.perf_counter() - t0) * 1000.0)
        return LLMResponse(
            text=output_text,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_ms=elapsed_ms,
        )


class AnthropicProvider(BaseLLMProvider):
    """Production Anthropic Messages API adapter activated when ANTHROPIC_API_KEY is set."""

    provider_name = "anthropic"

    def __init__(self, api_key: str, model: str = "claude-3-5-haiku-20241022") -> None:
        self.api_key = api_key
        self.model = model

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        model_tier: str = "fast",
        deterministic_output: str | None = None,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        model = (
            self.model
            if model_tier == "fast"
            else "claude-3-5-sonnet-20241022"
        )
        resp = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 512,
                "temperature": 0.0,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            },
            timeout=20.0,
        )
        resp.raise_for_status()
        data = resp.json()
        text = "".join(
            blk.get("text", "") for blk in data.get("content", []) if blk.get("type") == "text"
        )
        usage = data.get("usage", {})
        return LLMResponse(
            text=text,
            model=model,
            prompt_tokens=int(usage.get("input_tokens", estimate_tokens(user_prompt))),
            completion_tokens=int(usage.get("output_tokens", estimate_tokens(text))),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )


class OpenAIProvider(BaseLLMProvider):
    """Production OpenAI Chat Completions API adapter activated when OPENAI_API_KEY is set."""

    provider_name = "openai"

    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        self.api_key = api_key
        self.model = model

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        model_tier: str = "fast",
        deterministic_output: str | None = None,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "temperature": 0.0,
                "max_tokens": 512,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=20.0,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return LLMResponse(
            text=text,
            model=self.model,
            prompt_tokens=int(usage.get("prompt_tokens", estimate_tokens(user_prompt))),
            completion_tokens=int(usage.get("completion_tokens", estimate_tokens(text))),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )


class BedrockProvider(BaseLLMProvider):
    """Production AWS Bedrock Runtime adapter (Converse API) activated via AWS_BEDROCK_MODEL_ID."""

    provider_name = "bedrock"

    def __init__(self, model_id: str, region: str = "us-east-1") -> None:
        self.model_id = model_id
        self.region = region

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        model_tier: str = "fast",
        deterministic_output: str | None = None,
    ) -> LLMResponse:
        import boto3  # Imported lazily so offline environments stay dependency-light

        t0 = time.perf_counter()
        client = boto3.client("bedrock-runtime", region_name=self.region)
        resp = client.converse(
            modelId=self.model_id,
            system=[{"text": system_prompt}],
            messages=[{"role": "user", "content": [{"text": user_prompt}]}],
            inferenceConfig={"maxTokens": 512, "temperature": 0.0},
        )
        blocks = resp.get("output", {}).get("message", {}).get("content", [])
        text = "".join(b.get("text", "") for b in blocks if "text" in b)
        usage = resp.get("usage", {})
        return LLMResponse(
            text=text,
            model=self.model_id,
            prompt_tokens=int(usage.get("inputTokens", estimate_tokens(user_prompt))),
            completion_tokens=int(usage.get("outputTokens", estimate_tokens(text))),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )


class VertexProvider(BaseLLMProvider):
    """Production Google Cloud Vertex AI (Gemini) adapter activated via VERTEX_PROJECT_ID."""

    provider_name = "vertex"

    def __init__(
        self,
        project_id: str,
        location: str = "us-central1",
        model: str = "gemini-2.0-flash",
    ) -> None:
        self.project_id = project_id
        self.location = location
        self.model = model

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        model_tier: str = "fast",
        deterministic_output: str | None = None,
    ) -> LLMResponse:
        from google import genai
        from google.genai import types

        t0 = time.perf_counter()
        client = genai.Client(vertexai=True, project=self.project_id, location=self.location)
        resp = client.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.0,
                max_output_tokens=512,
            ),
        )
        text = resp.text or ""
        usage = getattr(resp, "usage_metadata", None)
        p_tok = int(getattr(usage, "prompt_token_count", estimate_tokens(user_prompt)) or 0)
        c_tok = int(getattr(usage, "candidates_token_count", estimate_tokens(text)) or 0)
        return LLMResponse(
            text=text,
            model=self.model,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )


def create_llm_provider(settings: Settings) -> BaseLLMProvider:
    """Resolve the active LLM provider from environment credentials or default to offline engine."""
    mode = settings.llm_provider.lower()
    if mode == "deterministic":
        return DeterministicEngineProvider()
    if mode in {"auto", "anthropic"} and settings.anthropic_api_key:
        return AnthropicProvider(settings.anthropic_api_key, settings.anthropic_model)
    if mode in {"auto", "openai"} and settings.openai_api_key:
        return OpenAIProvider(settings.openai_api_key, settings.openai_model)
    if mode in {"auto", "bedrock"} and settings.aws_bedrock_model_id:
        return BedrockProvider(settings.aws_bedrock_model_id, settings.aws_region)
    if mode in {"auto", "vertex"} and settings.vertex_project_id:
        return VertexProvider(
            settings.vertex_project_id,
            settings.vertex_location,
            settings.vertex_model,
        )
    return DeterministicEngineProvider()


def safe_parse_json(raw: str) -> dict[str, Any] | None:
    """Parse JSON object from LLM output, stripping markdown code fences if present."""
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
