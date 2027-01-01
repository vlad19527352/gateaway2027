"""Custom-провайдер LiteLLM для Perplexity Agent API.

Порт логики PHP-прокси `regru-agent-proxy/index.php`:

* OpenAI-совместимые `messages` превращаются в `input` + `instructions`;
* effort-модели (fast/low/medium/high/xhigh/ultra) уходят как `effort`,
  остальные имена (например `openai/gpt-6.2-sol`) — как `model` + web_search;
* SSE-поток Agent API переводится в OpenAI-чанки и в обычный ответ.

Ключ Perplexity берётся из `api_key` (в LiteLLM это `os.environ/PERPLEXITY_API_KEY`).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx

from litellm.llms.custom_llm import CustomLLM, CustomLLMError
from litellm.types.utils import GenericStreamingChunk, ModelResponse, Usage

EFFORTS: tuple[str, ...] = ("fast", "low", "medium", "high", "xhigh", "ultra")
DEFAULT_API_BASE = "https://api.perplexity.ai/v1/agent"


def _text_of(content: Any) -> str:
    """Текст сообщения: строка или список частей вида {"text": ...}."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            elif part is not None:
                parts.append(str(part))
        return "\n".join(parts)
    return "" if content is None else str(content)


def build_payload(
    requested: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int | None = None,
    web_search: bool = True,
    max_steps: int = 8,
) -> dict[str, Any]:
    """Собрать тело запроса к Agent API (как в index.php → «Сборка запроса»)."""
    instructions_parts: list[str] = []
    items: list[dict[str, str]] = []

    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "user")
        content = _text_of(message.get("content"))
        if role in ("system", "developer"):
            instructions_parts.append(content)
            continue
        items.append(
            {"role": "assistant" if role == "assistant" else "user", "content": content}
        )

    payload: dict[str, Any] = {"input": items, "stream": True}
    if requested in EFFORTS:
        # effort сам подбирает модель и набор инструментов, включая веб-поиск
        payload["effort"] = requested
    else:
        payload["model"] = requested
        payload["max_steps"] = max(1, int(max_steps))
        if web_search:
            payload["tools"] = [{"type": "web_search"}]
    if instructions_parts:
        payload["instructions"] = "\n\n".join(p for p in instructions_parts if p)
    if max_tokens:
        payload["max_output_tokens"] = max(1, int(max_tokens))
    return payload


def extract_output_text(response: dict[str, Any]) -> str:
    """Текст ответа из финального объекта response (output → message → output_text)."""
    out: list[str] = []
    for item in response.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "output_text":
                out.append(str(part.get("text") or ""))
    return "".join(out)


def _parse_usage(usage: Any) -> dict[str, int] | None:
    if not isinstance(usage, dict):
        return None
    return {
        "prompt_tokens": int(usage.get("input_tokens") or 0),
        "completion_tokens": int(usage.get("output_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _parse_cost(usage: Any) -> float | None:
    if not isinstance(usage, dict):
        return None
    cost = usage.get("cost")
    if isinstance(cost, dict):
        value = cost.get("total_cost")
        if isinstance(value, (int, float)):
            return float(value)
    return None


class _Answer:
    """Состояние одного ответа Agent API: текст, usage, модель, finish_reason."""

    def __init__(self, requested: str) -> None:
        self.requested = requested
        self.model = requested
        self.text = ""
        self.sent = ""
        self.usage: dict[str, int] | None = None
        self.cost: float | None = None
        self.finish_reason = "stop"
        self.finished = False

    def feed(self, event: dict[str, Any]) -> str:
        """Обработать событие SSE; вернуть новый текст, который надо отправить."""
        kind = str(event.get("type") or "")

        if kind == "response.output_text.delta":
            delta = str(event.get("delta") or "")
            if not delta:
                return ""
            self.text += delta
            self.sent += delta
            return delta

        if kind in ("response.completed", "response.incomplete"):
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            if response.get("model"):
                self.model = str(response["model"])
            usage = response.get("usage")
            parsed = _parse_usage(usage)
            if parsed is not None:
                self.usage = parsed
            self.cost = _parse_cost(usage)

            # Если дельт не было — берём текст из финального объекта.
            final_text = extract_output_text(response)
            tail = ""
            if final_text:
                if not self.sent:
                    tail = final_text
                    self.sent = final_text
                elif final_text.startswith(self.sent):
                    tail = final_text[len(self.sent):]
                    self.sent += tail
            if tail:
                self.text += tail

            self.finish_reason = "stop" if kind == "response.completed" else "length"
            self.finished = True
            return tail

        if kind in ("response.failed", "response.cancelled"):
            error = event.get("error")
            if not isinstance(error, dict):
                response = event.get("response") if isinstance(event.get("response"), dict) else {}
                error = response.get("error")
            message = "ответ не сформирован"
            if isinstance(error, dict) and error.get("message"):
                message = str(error["message"])
            tail = f"\n\n[Ошибка Agent API: {message}]"
            self.text += tail
            self.sent += tail
            self.finished = True
            return tail

        return ""


def _iter_events(lines: Iterator[str]) -> Iterator[dict[str, Any]]:
    """Строки SSE → JSON-события (строки event:/комментарии пропускаем)."""
    for line in lines:
        line = line.strip()
        if not line or line.startswith(":") or line.startswith("event:"):
            continue
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


async def _aiter_events(lines: AsyncIterator[str]) -> AsyncIterator[dict[str, Any]]:
    async for line in lines:
        line = line.strip()
        if not line or line.startswith(":") or line.startswith("event:"):
            continue
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def _error_from_response(status: int, body: str) -> CustomLLMError:
    """Ошибка Agent API → CustomLLMError с понятным текстом."""
    message = ""
    try:
        decoded = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        decoded = None
    if isinstance(decoded, dict):
        error = decoded.get("error")
        if isinstance(error, dict) and error.get("message"):
            message = str(error["message"])
        elif isinstance(error, str):
            message = error
    if not message:
        if status == 429:
            message = "Превышен лимит запросов Perplexity (429). Повторите позже."
        else:
            message = f"Ошибка Agent API ({status})."
    return CustomLLMError(status_code=status, message=message)


class PerplexityAgentLLM(CustomLLM):
    """LiteLLM-провайдер `perplexity_agent/*` поверх Perplexity Agent API."""

    def __init__(
        self,
        *,
        api_base: str = DEFAULT_API_BASE,
        web_search: bool = True,
        max_steps: int = 8,
        default_model: str = "low",
    ) -> None:
        super().__init__()
        self.api_base = api_base
        self.web_search = web_search
        self.max_steps = max_steps
        self.default_model = default_model

    # --- helpers ---------------------------------------------------------

    def _prepare(
        self,
        model: str,
        messages: list[dict[str, Any]],
        optional_params: dict[str, Any] | None,
        api_base: str | None,
        api_key: str | None,
        timeout: float | httpx.Timeout | None,
    ) -> tuple[str, dict[str, Any], dict[str, str], float]:
        requested = (model or "").strip() or self.default_model
        params = optional_params or {}
        max_tokens = params.get("max_tokens") or params.get("max_output_tokens")
        payload = build_payload(
            requested,
            messages,
            max_tokens=int(max_tokens) if max_tokens else None,
            web_search=self.web_search,
            max_steps=self.max_steps,
        )
        headers = {
            "Authorization": f"Bearer {api_key or ''}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        url = api_base or self.api_base
        if isinstance(timeout, httpx.Timeout):
            seconds = timeout.read or 180.0
        else:
            seconds = float(timeout or 180.0)
        return url, payload, headers, seconds

    # --- non-streaming ---------------------------------------------------

    def completion(
        self,
        model,
        messages,
        api_base=None,
        custom_prompt_dict=None,
        model_response=None,
        print_verbose=None,
        encoding=None,
        api_key=None,
        logging_obj=None,
        optional_params=None,
        acompletion=None,
        litellm_params=None,
        logger_fn=None,
        headers=None,
        timeout=None,
        client=None,
        **kwargs,
    ) -> ModelResponse:
        url, payload, req_headers, seconds = self._prepare(
            model, messages, optional_params, api_base, api_key, timeout
        )
        answer = _Answer(str(payload.get("effort") or payload.get("model") or model))
        try:
            with httpx.Client(timeout=seconds) as http:
                with http.stream("POST", url, json=payload, headers=req_headers) as response:
                    if response.status_code >= 400:
                        raise _error_from_response(response.status_code, response.read().decode("utf-8", "replace"))
                    for event in _iter_events(response.iter_lines()):
                        answer.feed(event)
        except httpx.TimeoutException as exc:
            raise CustomLLMError(status_code=504, message=f"Нет ответа от Agent API: {exc}") from exc
        except httpx.HTTPError as exc:
            raise CustomLLMError(status_code=502, message=f"Нет ответа от Agent API: {exc}") from exc

        return self._to_model_response(answer, model_response)

    async def acompletion(
        self,
        model,
        messages,
        api_base=None,
        custom_prompt_dict=None,
        model_response=None,
        print_verbose=None,
        encoding=None,
        api_key=None,
        logging_obj=None,
        optional_params=None,
        acompletion=None,
        litellm_params=None,
        logger_fn=None,
        headers=None,
        timeout=None,
        client=None,
        **kwargs,
    ) -> ModelResponse:
        url, payload, req_headers, seconds = self._prepare(
            model, messages, optional_params, api_base, api_key, timeout
        )
        answer = _Answer(str(payload.get("effort") or payload.get("model") or model))
        try:
            async with httpx.AsyncClient(timeout=seconds) as http:
                async with http.stream("POST", url, json=payload, headers=req_headers) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")
                        raise _error_from_response(response.status_code, body)
                    async for event in _aiter_events(response.aiter_lines()):
                        answer.feed(event)
        except httpx.TimeoutException as exc:
            raise CustomLLMError(status_code=504, message=f"Нет ответа от Agent API: {exc}") from exc
        except httpx.HTTPError as exc:
            raise CustomLLMError(status_code=502, message=f"Нет ответа от Agent API: {exc}") from exc

        return self._to_model_response(answer, model_response)

    @staticmethod
    def _to_model_response(answer: _Answer, model_response: ModelResponse | None) -> ModelResponse:
        if model_response is None:
            model_response = ModelResponse()
        model_response.model = answer.model
        choice = model_response.choices[0]
        choice.message.content = answer.text
        choice.finish_reason = answer.finish_reason
        if answer.usage is not None:
            model_response.usage = Usage(**answer.usage)
        if answer.cost is not None:
            model_response._hidden_params["response_cost"] = answer.cost
        return model_response

    # --- streaming -------------------------------------------------------

    def streaming(
        self,
        model,
        messages,
        api_base=None,
        custom_prompt_dict=None,
        model_response=None,
        print_verbose=None,
        encoding=None,
        api_key=None,
        logging_obj=None,
        optional_params=None,
        acompletion=None,
        litellm_params=None,
        logger_fn=None,
        headers=None,
        timeout=None,
        client=None,
        **kwargs,
    ) -> Iterator[GenericStreamingChunk]:
        url, payload, req_headers, seconds = self._prepare(
            model, messages, optional_params, api_base, api_key, timeout
        )
        answer = _Answer(str(payload.get("effort") or payload.get("model") or model))
        try:
            with httpx.Client(timeout=seconds) as http:
                with http.stream("POST", url, json=payload, headers=req_headers) as response:
                    if response.status_code >= 400:
                        raise _error_from_response(response.status_code, response.read().decode("utf-8", "replace"))
                    for event in _iter_events(response.iter_lines()):
                        text = answer.feed(event)
                        if text:
                            yield {
                                "text": text,
                                "is_finished": False,
                                "finish_reason": "",
                                "usage": None,
                            }
                        if answer.finished:
                            yield {
                                "text": "",
                                "is_finished": True,
                                "finish_reason": answer.finish_reason,
                                "usage": answer.usage,
                            }
                            return
        except httpx.TimeoutException as exc:
            raise CustomLLMError(status_code=504, message=f"Нет ответа от Agent API: {exc}") from exc
        except httpx.HTTPError as exc:
            raise CustomLLMError(status_code=502, message=f"Нет ответа от Agent API: {exc}") from exc

        yield {
            "text": "",
            "is_finished": True,
            "finish_reason": answer.finish_reason,
            "usage": answer.usage,
        }

    async def astreaming(
        self,
        model,
        messages,
        api_base=None,
        custom_prompt_dict=None,
        model_response=None,
        print_verbose=None,
        encoding=None,
        api_key=None,
        logging_obj=None,
        optional_params=None,
        acompletion=None,
        litellm_params=None,
        logger_fn=None,
        headers=None,
        timeout=None,
        client=None,
        **kwargs,
    ) -> AsyncIterator[GenericStreamingChunk]:
        url, payload, req_headers, seconds = self._prepare(
            model, messages, optional_params, api_base, api_key, timeout
        )
        answer = _Answer(str(payload.get("effort") or payload.get("model") or model))
        try:
            async with httpx.AsyncClient(timeout=seconds) as http:
                async with http.stream("POST", url, json=payload, headers=req_headers) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")
                        raise _error_from_response(response.status_code, body)
                    async for event in _aiter_events(response.aiter_lines()):
                        text = answer.feed(event)
                        if text:
                            yield {
                                "text": text,
                                "is_finished": False,
                                "finish_reason": "",
                                "usage": None,
                            }
                        if answer.finished:
                            yield {
                                "text": "",
                                "is_finished": True,
                                "finish_reason": answer.finish_reason,
                                "usage": answer.usage,
                            }
                            return
        except httpx.TimeoutException as exc:
            raise CustomLLMError(status_code=504, message=f"Нет ответа от Agent API: {exc}") from exc
        except httpx.HTTPError as exc:
            raise CustomLLMError(status_code=502, message=f"Нет ответа от Agent API: {exc}") from exc

        yield {
            "text": "",
            "is_finished": True,
            "finish_reason": answer.finish_reason,
            "usage": answer.usage,
        }


handler = PerplexityAgentLLM()
