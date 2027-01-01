"""Добавляет D1_API_KEY в ~/litellm-gateway/.env (если её ещё нет).

Запуск на сервере: ~/litellm-env/bin/python ~/make_d1_key.py
Печатает готовый ключ — его нужно вставить в настройках ассистента D1.
"""
import secrets
from pathlib import Path

ENV_PATH = Path.home() / "litellm-gateway" / ".env"


def main() -> None:
    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    lines = text.splitlines()
    key = ""
    for line in lines:
        if line.startswith("D1_API_KEY="):
            key = line.split("=", 1)[1].strip()
    if not key:
        key = "sk-d1-" + secrets.token_urlsafe(24)
        lines.append(f"D1_API_KEY={key}")
        ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ENV_PATH.chmod(0o600)
    print("D1_API_KEY=" + key)


if __name__ == "__main__":
    main()
