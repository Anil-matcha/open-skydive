"""MartLLM: one key for chat models from many labs (it also sells picture, video and speech
models, which OpenSkydive does not use). Any model id its public list has works, e.g.
martllm:google/gemini-3.1-flash-lite (`openskydive models --provider martllm --vision --tools`
lists the ones that fit)."""

from __future__ import annotations

from .base import ProviderError
from .openai_compatible import OpenAICompatibleProvider


class MartLLMProvider(OpenAICompatibleProvider):
    vendor = "martllm"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no MartLLM API key (set MARTLLM_API_KEY)")
        h = super().headers()
        h["x-title"] = "OpenSkydive"
        return h


def create(model: str, config) -> MartLLMProvider:
    return MartLLMProvider(model, config.api_key("martllm"), config.base_url("martllm"))
