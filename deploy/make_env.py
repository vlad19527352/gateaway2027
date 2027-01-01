"""Создаёт ~/litellm-gateway/.env на хостинге: ключ Perplexity берётся из
PHP-конфига сайта текст.ушаковсветло.рф, master key генерируется случайно.
Запуск на сервере: ~/litellm-env/bin/python ~/make_env.py
"""
import re
import secrets
from pathlib import Path

HOME = Path.home()
PHP_CONFIG = HOME / "www/xn--e1akvbd.xn--80aeamwjrexmd4d.xn--p1ai/config.php"
ENV_PATH = HOME / "litellm-gateway/.env"


def php_value(text: str, name: str) -> str:
    m = re.search(rf"['\"]?{name}['\"]?\s*=>\s*['\"]([^'\"]+)['\"]", text)
    if not m:
        m = re.search(rf"\${name}\s*=\s*['\"]([^'\"]+)['\"]", text)
    return m.group(1) if m else ""


def main() -> None:
    php = PHP_CONFIG.read_text(encoding="utf-8", errors="replace")
    api_key = php_value(php, "api_key")
    if not api_key:
        # ключ может лежать строкой pplx-...
        m = re.search(r"(pplx-[A-Za-z0-9_\-]+)", php)
        api_key = m.group(1) if m else ""
    if not api_key:
        raise SystemExit("PERPLEXITY API KEY NOT FOUND in config.php")

    master = "sk-" + secrets.token_urlsafe(32)
    lines = [
        f"PERPLEXITY_API_KEY={api_key}",
        "PERPLEXITY_AGENT_URL=https://api.perplexity.ai/v1/agent",
        f"LITELLM_MASTER_KEY={master}",
    ]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ENV_PATH.chmod(0o600)
    print(f"ok: .env written, key_len={len(api_key)}, master_len={len(master)}")


if __name__ == "__main__":
    main()
