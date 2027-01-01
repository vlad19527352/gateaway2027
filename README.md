# LiteLLM Gateway

Шлюз к языковым моделям на LiteLLM Proxy. Помимо учебного маршрута `support-external`
(OpenAI-совместимый провайдер ProxyAPI), здесь живёт адаптер **Perplexity Agent API**:
он заменил PHP-прокси, через который работал ассистент D1 «Научный текст».

Боевой шлюз: **https://llm.ушаковсветло.рф** (виртуальный хостинг Reg.ru, Passenger).

## Структура

- `config.yaml` — рабочий конфиг шлюза: `support-external` + effort-модели D1,
  catch-all и `custom_auth` (ключи без БД).
- `adapters/perplexity_agent.py` — custom-провайдер LiteLLM `perplexity_agent/*`
  (порт логики PHP-прокси: `messages` → `input`/`instructions`, `effort`/`model`,
  SSE Agent API → OpenAI-чанки, usage и стоимость в ответе).
- `adapters/custom_auth.py` — проверка ключей без Postgres: master key и `D1_API_KEY`.
- `deploy/` — файлы выкладки на хостинг: `passenger_wsgi.py` (точка входа
  Passenger), `prod_config.yaml` (конфиг боевого шлюза без учебного маршрута),
  `make_env.py` (сборка `.env`), `make_d1_key.py` (генерация ключа D1).
- `tests/mock_agent_api.py` — мок Perplexity Agent API для локальных проверок.
- `tests/config.test.yaml` — конфиг шлюза для тестов (указывает на мок).
- `tests/test_adapter.py` — проверка адаптера через LiteLLM (11 проверок).
- `tests/test_proxy.py` — проверка шлюза по HTTP (15 проверок).
- `tests/test_auth.py` — проверка ключей без БД (8 проверок).
- `tests/test_live.py` — проверка боевого шлюза запросами D1 (13 проверок).
- `paid_check.py` — проверка маршрута `support-external` (ProxyAPI).
- `docs/index.html` — интерактивная схема шлюза (публикуется на GitHub Pages).

## Модели для D1

| Имя в запросе | Что уходит в Agent API |
|---|---|
| `fast`, `low`, `medium`, `high`, `xhigh`, `ultra` | `effort: <имя>` |
| любое другое (`openai/gpt-6.2-sol`, …) | `model: <имя>` + `tools: [web_search]`, `max_steps: 8` |

`temperature` из запроса игнорируется: Agent API его не принимает.
`stream_options.include_usage` поддерживается — usage приходит в потоке.
Неизвестная модель Agent API → `400` с текстом ошибки провайдера.

## Переменные окружения (`.env`)

| Переменная | Назначение |
|---|---|
| `LITELLM_MASTER_KEY` | административный ключ шлюза |
| `D1_API_KEY` | ключ приложения D1 «Научный текст» (отзывается удалением строки) |
| `LITELLM_CORS_ORIGINS` | разрешённые Origin через запятую (`https://vlad19527352.github.io`) |
| `PROXYAPI_API_KEY`, `PROXYAPI_BASE_URL` | маршрут `support-external` |
| `PERPLEXITY_API_KEY` | ключ Perplexity для адаптера |
| `PERPLEXITY_AGENT_URL` | адрес Agent API (пусто → `https://api.perplexity.ai/v1/agent`) |

## Запуск локально

```bash
PYTHONUTF8=1 .venv/Scripts/litellm.exe --config config.yaml --port 4000
```

`PYTHONUTF8=1` нужен на Windows: без него баннер LiteLLM падает с `UnicodeEncodeError` в cp1251.

## Боевой хостинг (Reg.ru, Passenger)

Фоновые процессы хостинг убивает после отключения SSH, поэтому шлюз работает через
**Passenger**: сайт `llm.ушаковсветло.рф` (обработчик Python 3.14) вызывает
`~/www/llm.xn--80aeamwjrexmd4d.xn--p1ai/passenger_wsgi.py`.

- Проект на сервере: `~/litellm-gateway` (`config.yaml`, `adapters/`, `.env`), venv `~/litellm-env`.
- `passenger_wsgi.py` перезапускает себя интерпретатором venv, читает `.env`,
  вызывает `proxy_server.initialize()` (Passenger не запускает ASGI-lifespan) и отдаёт
  приложение через `a2wsgi`.
- Перезапуск после правок: `touch ~/www/llm.xn--80aeamwjrexmd4d.xn--p1ai/tmp/restart.txt`.
- Сертификат Let's Encrypt, CORS для GitHub Pages и локальной разработки.
- Старый PHP-прокси на `текст.ушаковсветло.рф` отключён: правила `^v1/` в `.htaccess`
  закомментированы, `client_token` очищен (бэкапы `.bak-php-proxy`).

## Проверки

```bash
# адаптер через LiteLLM (нужен мок Agent API на 8765)
.venv/Scripts/python.exe tests/mock_agent_api.py 8765 &
.venv/Scripts/python.exe tests/test_adapter.py

# шлюз по HTTP + ключи (мок 8765 + прокси на 4010 с tests/config.test.yaml)
PERPLEXITY_API_KEY=test-key PERPLEXITY_AGENT_URL=http://127.0.0.1:8765/v1/agent \
LITELLM_MASTER_KEY=sk-test D1_API_KEY=sk-d1-test \
.venv/Scripts/litellm.exe --config tests/config.test.yaml --port 4010 &
.venv/Scripts/python.exe tests/test_proxy.py
.venv/Scripts/python.exe tests/test_auth.py

# боевой шлюз (расходует токены Perplexity)
D1_API_KEY=sk-d1-... .venv/Scripts/python.exe tests/test_live.py
```

## Ограничения

- Виртуальные ключи и бюджеты LiteLLM требуют Postgres; на хостинге его нет,
  поэтому ключи проверяет `adapters/custom_auth.py` (master key и `D1_API_KEY`).
  Бюджетов и лимитов RPM на ключ нет — отзыв только удалением строки из `.env`.
- `request_timeout` из `litellm_settings` не доходит до custom handler: адаптер
  берёт свой таймаут 180 с (`adapters/perplexity_agent.py`).
- Стоимость Agent API LiteLLM не знает: адаптер кладёт `total_cost` из ответа
  в `response_cost`, отдельного прайса в `model_cost` нет; заголовок
  `x-litellm-response-cost` приходит в ответе.
