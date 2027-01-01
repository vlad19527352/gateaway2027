"""Проверка боевого шлюза https://llm.ушаковсветло.рф теми же запросами,
что шлёт приложение D1 «Научный текст».

Запуск (ключ D1 берётся из переменной окружения D1_API_KEY):
    D1_API_KEY=sk-d1-... python tests/test_live.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "https://llm.xn--80aeamwjrexmd4d.xn--p1ai/v1"
KEY = os.environ.get("D1_API_KEY", "")

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("OK   " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""), flush=True)


def post(payload: dict, *, key: str = KEY, timeout: int = 240):
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8"), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8"), dict(exc.headers)


def test_connection_button() -> None:
    """Точная копия testOpenAI из app/src/lib/assistant/openai.ts."""
    started = time.time()
    status, body, headers = post(
        {
            "model": "low",
            "messages": [{"role": "user", "content": "Ответь одним словом: работает"}],
            "max_tokens": 32,
            "temperature": 0,
        }
    )
    ok = status == 200
    model = ""
    if ok:
        try:
            model = json.loads(body).get("model", "")
        except json.JSONDecodeError:
            pass
    check("кнопка «Проверить подключение» (D1): 200", ok, f"{status} {round(time.time() - started, 1)}s model={model}")
    check("кнопка: шлюз вернул model", bool(model), model)
    cost = headers.get("x-litellm-response-cost") or headers.get("X-Litellm-Response-Cost")
    if cost:
        print(f"     стоимость запроса: {cost}", flush=True)


def test_d1_stream() -> None:
    """Точная копия streamOpenAI из app/src/lib/assistant/openai.ts."""
    payload = {
        "model": "low",
        "messages": [{"role": "user", "content": "Перечисли два плюса шлюза"}],
        "max_tokens": 200,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    )
    t0 = time.time()
    first = None
    deltas = 0
    usage = None
    try:
        with urllib.request.urlopen(req, timeout=240) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    parsed = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = (parsed.get("choices") or [{}])[0].get("delta", {}).get("content")
                if isinstance(delta, str) and delta:
                    deltas += 1
                    if first is None:
                        first = round(time.time() - t0, 2)
                if parsed.get("usage"):
                    usage = parsed["usage"]
        check("стриминг D1: пришли дельты", deltas > 0, f"дельт={deltas} первый={first}s")
        check("стриминг D1: usage в последнем чанке", bool(usage), str(usage))
    except Exception as exc:  # noqa: BLE001
        check("стриминг D1: пришли дельты", False, f"{type(exc).__name__}: {exc}")


def test_effort(model: str) -> None:
    status, body, _ = post(
        {
            "model": model,
            "messages": [{"role": "user", "content": "Скажи ровно: ок"}],
            "max_tokens": 16,
        },
        timeout=240,
    )
    ok = status == 200
    usage = ""
    if ok:
        try:
            parsed = json.loads(body)
            usage = str(parsed.get("usage"))
        except json.JSONDecodeError:
            pass
    check(f"effort-модель {model}: 200", ok, f"{status} usage={usage}" if ok else f"{status}: {body[:150]}")


def test_catch_all() -> None:
    """id модели не из списка алиасов уходит в Agent API как есть."""
    status, body, _ = post(
        {
            "model": "openai/gpt-6.2-sol",
            "messages": [{"role": "user", "content": "Скажи ровно: ок"}],
            "max_tokens": 16,
        },
        timeout=240,
    )
    model = ""
    if status == 200:
        try:
            model = json.loads(body).get("model", "")
        except json.JSONDecodeError:
            pass
    check(
        "catch-all (openai/gpt-6.2-sol): 200",
        status == 200 and model == "openai/gpt-6.2-sol",
        f"{status} model={model}" if status == 200 else f"{status}: {body[:150]}",
    )

    # неизвестная модель — Agent API отвечает 400, шлюз пробрасывает ошибку
    status, body, _ = post(
        {
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "ок"}],
            "max_tokens": 16,
        },
        timeout=240,
    )
    check(
        "неизвестная модель: 400 с текстом ошибки",
        status == 400 and "not supported" in body,
        f"{status}: {body[:120]}",
    )


def test_bad_key() -> None:
    status, body, _ = post(
        {"model": "low", "messages": [{"role": "user", "content": "ок"}], "max_tokens": 16},
        key="sk-wrong",
    )
    check("неверный ключ: 401", status == 401, f"{status}: {body[:120]}")


def main() -> int:
    if not KEY:
        print("D1_API_KEY не задан")
        return 2
    test_connection_button()
    test_d1_stream()
    for model in ("fast", "low", "medium", "high", "xhigh", "ultra"):
        test_effort(model)
    test_catch_all()
    test_bad_key()

    failed = [name for name, ok, _ in results if not ok]
    print(f"\nИтого: {len(results) - len(failed)}/{len(results)} OK")
    if failed:
        print("Провалено: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
