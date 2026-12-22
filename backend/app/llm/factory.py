"""Builds the router from settings: Gemini keys first, then OpenRouter keys."""

import httpx
from redis.asyncio import Redis

from app.core.settings import Settings, split_list
from app.llm.pool import KeyPool, pool_keys
from app.llm.providers import GeminiProvider, OpenRouterProvider, Provider
from app.llm.router import LlmRouter, RouterConfig
from app.llm.types import PoolKey, Price


def build_router(
    settings: Settings,
    redis: Redis,
    client: httpx.AsyncClient,
    extra_keys: list[PoolKey] | None = None,
) -> LlmRouter:
    """`extra_keys` go before the configured ones; the live check uses it for a bad key."""
    providers: list[Provider] = [
        GeminiProvider(
            client,
            settings.gemini_model,
            Price(settings.gemini_price_input_per_m, settings.gemini_price_output_per_m),
            thinking_level=(
                None
                if settings.gemini_thinking_level == "default"
                else settings.gemini_thinking_level
            ),
        ),
        OpenRouterProvider(
            client,
            split_list(settings.openrouter_models),
            Price(settings.openrouter_price_input_per_m, settings.openrouter_price_output_per_m),
        ),
    ]
    keys = [
        *(extra_keys or []),
        *pool_keys("gemini", split_list(settings.gemini_api_keys)),
        *pool_keys("openrouter", split_list(settings.openrouter_api_keys)),
    ]
    config = RouterConfig(
        attempt_timeout_s=settings.llm_attempt_timeout_s,
        turn_budget_s=settings.llm_turn_budget_s,
    )
    return LlmRouter(providers, KeyPool(redis, keys), config)
