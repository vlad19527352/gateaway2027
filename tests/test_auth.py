"""Проверка ключей без БД (adapters/custom_auth.py) через HTTP.

Ожидается запущенный шлюз на 4010 (tests/config.test.yaml) с переменными:
    LITELLM_MASTER_KEY=sk-test
    D1_API_KEY=sk-d1-test
Запуск:  python tests/test_auth.py
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:4010"
MASTER = "sk-test"
D1 = "sk-d1-test"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("OK   " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))


def get(path: str, key: str | None) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {key}"} if key is not None else {}
    req = urllib.request.Request(BASE + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def post(path: str, payload: dict, key: str) -> tuple[int, str]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def main() -> int:
    # master key по-прежнему работает
    status, body = get("/v1/models", MASTER)
    check("master key: /v1/models 200", status == 200, f"{status}")
    ids = [m["id"] for m in json.loads(body).get("data", [])] if status == 200 else []
    check("master key: видит все модели", {"fast", "low", "ultra"} <= set(ids), str(ids[:8]))

    # ключ D1 работает
    status, body = get("/v1/models", D1)
    check("D1 key: /v1/models 200", status == 200, f"{status}")
    ids_d1 = [m["id"] for m in json.loads(body).get("data", [])] if status == 200 else []
    check("D1 key: видит модели", {"fast", "low", "ultra"} <= set(ids_d1), str(ids_d1[:8]))

    # неверный ключ и отсутствие ключа
    status, body = get("/v1/models", "sk-wrong")
    check("неверный ключ: 401", status == 401, f"{status}: {body[:120]}")
    status, body = get("/v1/models", None)
    check("без ключа: 401", status == 401, f"{status}: {body[:120]}")

    # запрос к модели с ключом D1
    status, body = post(
        "/v1/chat/completions",
        {
            "model": "low",
            "messages": [{"role": "user", "content": "Скажи ровно: ок"}],
            "max_tokens": 20,
        },
        D1,
    )
    check("D1 key: chat/completions 200", status == 200, f"{status}: {body[:120]}")

    # запрос к модели с неверным ключом
    status, body = post(
        "/v1/chat/completions",
        {"model": "low", "messages": [{"role": "user", "content": "ок"}], "max_tokens": 20},
        "sk-wrong",
    )
    check("неверный ключ: chat 401", status == 401, f"{status}: {body[:120]}")

    failed = [name for name, ok, _ in results if not ok]
    print(f"\nИтого: {len(results) - len(failed)}/{len(results)} OK")
    if failed:
        print("Провалено: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
