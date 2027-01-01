"""Мок Perplexity Agent API для локальных проверок адаптера.

Запуск:  python tests/mock_agent_api.py 8765
Отвечает SSE-потоком в формате Agent API. Слово SLOW в запросе — медленный поток,
слово FAIL429 — ответ 429, слово FAIL500 — ответ 500.
"""

from __future__ import annotations

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWER = "Курьер привезёт заказ завтра до обеда."
MODEL = "openai/gpt-6.2-sol"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - тише в тестах
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {}

        body_text = json.dumps(payload, ensure_ascii=False)

        if "FAIL429" in body_text:
            self._json(429, {"error": {"message": "rate limit"}})
            return
        if "FAIL500" in body_text:
            self._json(500, {"error": {"message": "agent exploded"}})
            return

        if self.headers.get("Authorization") != "Bearer test-key":
            self._json(401, {"error": {"message": "bad key"}})
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        slow = "SLOW" in body_text
        chunks = [ANSWER[i:i + 9] for i in range(0, len(ANSWER), 9)]

        for part in chunks:
            self._event({"type": "response.output_text.delta", "delta": part})
            if slow:
                time.sleep(0.05)

        self._event(
            {
                "type": "response.completed",
                "response": {
                    "model": MODEL,
                    "usage": {
                        "input_tokens": 12,
                        "output_tokens": 7,
                        "total_tokens": 19,
                        "cost": {"total_cost": 0.00042},
                    },
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": ANSWER}],
                        }
                    ],
                },
            }
        )
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True

    def _event(self, event: dict) -> None:
        line = "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
