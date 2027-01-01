"""Проверка адаптера Perplexity Agent API через LiteLLM (без прокси и без сети).

Нужен запущенный мок:  python tests/mock_agent_api.py 8765
Запуск теста:          python tests/test_adapter.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import litellm  # noqa: E402
from litellm.llms.custom_llm import CustomLLMError  # noqa: E402

from adapters.perplexity_agent import PerplexityAgentLLM  # noqa: E402

MOCK = "http://127.0.0.1:8765/v1/agent"
KEY = "test-key"

from litellm.utils import custom_llm_setup  # noqa: E402

litellm.custom_provider_map = [
    {"provider": "perplexity_agent", "custom_handler": PerplexityAgentLLM()}
]
custom_llm_setup()

MESSAGES = [
    {"role": "system", "content": "Отвечай кратко."},
    {"role": "user", "content": "Когда курьер привезёт заказ?"},
]

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("OK   " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))


def run_sync_completion() -> None:
    response = litellm.completion(
        model="perplexity_agent/medium",
        messages=MESSAGES,
        api_base=MOCK,
        api_key=KEY,
        max_tokens=200,
    )
    text = response.choices[0].message.content
    usage = response.usage
    check("sync completion: текст", "курьер" in (text or "").lower(), repr(text)[:90])
    check(
        "sync completion: usage",
        usage is not None and usage.prompt_tokens == 12 and usage.completion_tokens == 7,
        str(usage),
    )
    check("sync completion: модель", response.model == "openai/gpt-6.2-sol", str(response.model))
    check(
        "sync completion: finish_reason",
        response.choices[0].finish_reason == "stop",
        str(response.choices[0].finish_reason),
    )


def run_sync_stream() -> None:
    stream = litellm.completion(
        model="perplexity_agent/medium",
        messages=MESSAGES,
        api_base=MOCK,
        api_key=KEY,
        stream=True,
        max_tokens=200,
    )
    text = ""
    finish = None
    for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
            text += delta
        if chunk.choices and chunk.choices[0].finish_reason:
            finish = chunk.choices[0].finish_reason
    check("sync stream: текст", "курьер" in text.lower(), repr(text)[:90])
    check("sync stream: finish_reason", finish == "stop", str(finish))


async def run_async_completion() -> None:
    response = await litellm.acompletion(
        model="perplexity_agent/high",
        messages=MESSAGES,
        api_base=MOCK,
        api_key=KEY,
        max_tokens=200,
    )
    text = response.choices[0].message.content
    check("async completion: текст", "курьер" in (text or "").lower(), repr(text)[:90])


async def run_async_stream() -> None:
    stream = await litellm.acompletion(
        model="perplexity_agent/openai/gpt-6.2-sol",
        messages=MESSAGES,
        api_base=MOCK,
        api_key=KEY,
        stream=True,
        max_tokens=200,
    )
    text = ""
    async for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
            text += delta
    check("async stream (id модели): текст", "курьер" in text.lower(), repr(text)[:90])


def run_error_401() -> None:
    try:
        litellm.completion(
            model="perplexity_agent/medium",
            messages=MESSAGES,
            api_base=MOCK,
            api_key="wrong-key",
            max_tokens=200,
        )
        check("ошибка 401", False, "исключения не было")
    except litellm.AuthenticationError as exc:
        check("ошибка 401", True, f"{type(exc).__name__}: {exc.message}")
    except Exception as exc:  # noqa: BLE001
        check("ошибка 401", False, f"{type(exc).__name__}: {exc}")


def run_error_429() -> None:
    try:
        litellm.completion(
            model="perplexity_agent/medium",
            messages=[{"role": "user", "content": "FAIL429"}],
            api_base=MOCK,
            api_key=KEY,
            max_tokens=200,
        )
        check("ошибка 429", False, "исключения не было")
    except litellm.RateLimitError as exc:
        check("ошибка 429", True, f"{type(exc).__name__}: {exc.message}")
    except Exception as exc:  # noqa: BLE001
        check("ошибка 429", False, f"{type(exc).__name__}: {exc}")


def run_error_timeout() -> None:
    """Медленный поток + маленький timeout → адаптер отдаёт 504.

    LiteLLM не передаёт timeout в custom handler (адаптер берёт свой, 180 с),
    поэтому таймаут проверяем прямым вызовом handler.completion.
    """
    from litellm.types.utils import ModelResponse

    from adapters.perplexity_agent import CustomLLMError, handler

    try:
        handler.completion(
            "medium",
            [{"role": "user", "content": "SLOW"}],
            api_base=MOCK,
            api_key=KEY,
            model_response=ModelResponse(),
            timeout=0.01,
        )
        check("ошибка 504 (таймаут)", False, "исключения не было")
    except CustomLLMError as exc:
        check("ошибка 504 (таймаут)", exc.status_code == 504, f"{exc.status_code}: {str(exc.message)[:100]}")
    except Exception as exc:  # noqa: BLE001
        check("ошибка 504 (таймаут)", False, f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    run_sync_completion()
    run_sync_stream()
    asyncio.run(run_async_completion())
    asyncio.run(run_async_stream())
    run_error_401()
    run_error_429()
    run_error_timeout()

    failed = [name for name, ok, _ in results if not ok]
    print()
    print(f"Итого: {len(results) - len(failed)}/{len(results)} проверок пройдено")
    if failed:
        print("Провалено:", ", ".join(failed))
        sys.exit(1)
