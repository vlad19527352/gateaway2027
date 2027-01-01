"""Проверка ключей шлюза без базы данных.

Виртуальные ключи LiteLLM (таблица LiteLLM_VerificationToken) требуют Postgres,
которого на виртуальном хостинге Reg.ru нет. Поэтому ключи сверяются здесь:

  * LITELLM_MASTER_KEY — полный доступ (администрирование шлюза);
  * D1_API_KEY         — ключ приложения D1 «Научный текст».

Ключ D1 можно отозвать в любой момент: убрать строку D1_API_KEY из .env
и перезапустить Passenger (touch tmp/restart.txt).

Подключается в config.yaml:

    general_settings:
      custom_auth: adapters.custom_auth.user_api_key_auth
"""
from __future__ import annotations

import hmac
import os

from fastapi import HTTPException
from litellm.proxy._types import LitellmUserRoles, UserAPIKeyAuth


def _match(api_key: str | None, expected: str | None) -> bool:
    """Сравнение ключей за постоянное время."""
    if not api_key or not expected:
        return False
    return hmac.compare_digest(api_key, expected)


async def user_api_key_auth(request, api_key: str | None = None) -> UserAPIKeyAuth:
    """LiteLLM вызывает эту функцию на каждый запрос к /v1/*."""
    if _match(api_key, os.environ.get("LITELLM_MASTER_KEY")):
        return UserAPIKeyAuth(
            api_key=api_key,
            user_role=LitellmUserRoles.PROXY_ADMIN,
            user_id="master",
        )

    if _match(api_key, os.environ.get("D1_API_KEY")):
        return UserAPIKeyAuth(
            api_key=api_key,
            user_role=LitellmUserRoles.INTERNAL_USER,
            user_id="d1-assistant",
        )

    raise HTTPException(
        status_code=401,
        detail={"error": "Invalid API key", "code": "invalid_api_key"},
    )
