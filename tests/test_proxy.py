"""Проверка шлюза LiteLLM по HTTP (порт 4010, тестовый конфиг + мок Agent API).

Запуск:  python tests/test_proxy.py
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:4010"
KEY = "sk-test"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("OK   " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))


def post(path: str, payload: dict, *, key: str = KEY, timeout: int = 120):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


MESSAGES = [
    {"role": "system", "content": "Отвечай кратко."},
    {"role": "user", "content": "Когда курьер привезёт заказ?"},
]


def test_models() -> None:
    req = urllib.request.Request(BASE + "/models", headers={"Authorization": f"Bearer {KEY}"})
    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.load(response)
    ids = [m["id"] for m in data.get("data", [])]
    check("models: effort-алиасы", {"fast", "low", "medium", "high", "xhigh", "ultra"} <= set(ids), str(ids))


def test_non_stream(model: str, name: str) -> None:
    status, body = post(
        "/v1/chat/completions",
        {"model": model, "messages": MESSAGES, "max_tokens": 200},
    )
    if status != 200:
        check(f"{name}: HTTP 200", False, f"{status}: {body[:200]}")
        return
    data = json.loads(body)
    text = data["choices"][0]["message"]["content"]
    check(f"{name}: текст", "курьер" in text.lower(), repr(text)[:80])
    check(f"{name}: usage", data.get("usage", {}).get("total_tokens") == 19, str(data.get("usage")))


def test_stream(model: str, name: str) -> None:
    status, body = post(
        "/v1/chat/completions",
        {"model": model, "messages": MESSAGES, "max_tokens": 200, "stream": True},
    )
    if status != 200:
        check(f"{name}: HTTP 200", False, f"{status}: {body[:200]}")
        return
    text = ""
    chunks = 0
    finish = None
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        event = json.loads(raw)
        chunks += 1
        choices = event.get("choices") or []
        if choices:
            delta = choices[0].get("delta") or {}
            if delta.get("content"):
                text += delta["content"]
            if choices[0].get("finish_reason"):
                finish = choices[0]["finish_reason"]
    check(f"{name}: текст", "курьер" in text.lower(), repr(text)[:80])
    check(f"{name}: чанков > 1", chunks > 1, str(chunks))
    check(f"{name}: finish_reason", finish == "stop", str(finish))


def test_d1_like_stream() -> None:
    """Запрос ровно как у D1: temperature 0.3 + stream_options include_usage."""
    status, body = post(
        "/v1/chat/completions",
        {
            "model": "medium",
            "messages": MESSAGES,
            "temperature": 0.3,
            "max_tokens": 300,
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    )
    if status != 200:
        check("D1-подобный стрим: HTTP 200", False, f"{status}: {body[:200]}")
        return
    text = ""
    usage = None
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        event = json.loads(raw)
        if event.get("usage"):
            usage = event["usage"]
        choices = event.get("choices") or []
        if choices and (choices[0].get("delta") or {}).get("content"):
            text += choices[0]["delta"]["content"]
    check("D1-подобный стрим: текст", "курьер" in text.lower(), repr(text)[:80])
    check("D1-подобный стрим: usage в потоке", usage is not None and usage.get("total_tokens") == 19, str(usage))


def test_bad_key() -> None:
    status, body = post(
        "/v1/chat/completions",
        {"model": "medium", "messages": MESSAGES},
        key="sk-wrong",
    )
    # Без БД LiteLLM не может проверить виртуальный ключ и отвечает 400 no_db_connection
    check("неверный ключ отклонён", status in (400, 401), f"{status}: {body[:120]}")


def test_upstream_429() -> None:
    status, body = post(
        "/v1/chat/completions",
        {"model": "medium", "messages": [{"role": "user", "content": "FAIL429"}]},
    )
    check("ошибка Agent API 429 → 429", status == 429, f"{status}: {body[:160]}")


if __name__ == "__main__":
    test_models()
    test_non_stream("medium", "medium (не-стриминг)")
    test_non_stream("openai/gpt-6.2-sol", "id модели (не-стриминг)")
    test_stream("medium", "medium (стриминг)")
    test_stream("openai/gpt-6.2-sol", "id модели (стриминг)")
    test_d1_like_stream()
    test_bad_key()
    test_upstream_429()

    failed = [name for name, ok, _ in results if not ok]
    print()
    print(f"Итого: {len(results) - len(failed)}/{len(results)} проверок пройдено")
    if failed:
        print("Провалено:", ", ".join(failed))
        sys.exit(1)
