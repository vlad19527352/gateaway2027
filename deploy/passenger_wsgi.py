"""Точка входа LiteLLM-шлюза для Passenger на хостинге Reg.ru.

Кладётся в корень сайта (llm.ушаковсветло.рф/passenger_wsgi.py).
Сам проект живёт в ~/litellm-gateway (config.yaml, adapters/, .env).

Passenger запускает только WSGI и системным Python, а LiteLLM — это ASGI
и пакеты из venv ~/litellm-env. Поэтому:
  1) перезапускаем себя интерпретатором venv;
  2) грузим .env и конфиг LiteLLM (lifespan Passenger не запускает);
  3) отдаём ASGI-приложение через мост a2wsgi.
"""
import os
import sys
from pathlib import Path

HOME = Path.home()
PROJECT = HOME / "litellm-gateway"
VENV = HOME / "litellm-env"

# --- 1. перезапуск интерпретатором venv -----------------------------------
_interpreter = VENV / "bin" / "python"
if _interpreter.exists() and sys.executable != str(_interpreter):
    os.execl(str(_interpreter), str(_interpreter), *sys.argv)

_packages = sorted((VENV / "lib").glob("python*/site-packages"))
if _packages and str(_packages[-1]) not in sys.path:
    sys.path.insert(0, str(_packages[-1]))

# --- 2. рабочая папка и .env ----------------------------------------------
os.chdir(PROJECT)
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

_env_file = PROJECT / ".env"
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip())

os.environ["CONFIG_FILE_PATH"] = str(PROJECT / "config.yaml")
os.environ.setdefault("PYTHONUTF8", "1")

# --- 3. приложение LiteLLM ------------------------------------------------
import asyncio  # noqa: E402

from a2wsgi import ASGIMiddleware  # noqa: E402
from litellm.proxy import proxy_server  # noqa: E402
from litellm.proxy.proxy_server import app  # noqa: E402

# Passenger не запускает ASGI-lifespan, поэтому конфиг (модели, master_key,
# custom_provider_map) загружаем сами — тем же initialize(), что и в lifespan.
asyncio.run(proxy_server.initialize(config=str(PROJECT / "config.yaml")))

application = ASGIMiddleware(app)
