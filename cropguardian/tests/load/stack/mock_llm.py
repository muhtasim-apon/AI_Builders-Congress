"""Scripted stand-in for the model API, used only by the local load stack (D-063; spec 19.9).

Answers are SIMULATED. They are chosen to be difficult: of every ten advice answers four are
unsafe or broken (banned product, made-up citation, made-up number, not JSON) and one is a 503,
so a load run also checks that the safety rules hold when the API is busy. GET /stats returns how
many calls arrived, which is how the daily cap is checked from the outside.
"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

DISEASES = ("rice_blast", "bacterial_leaf_blight", "sheath_blight", "sheath_rot", "bakanae",
            "brown_spot", "leaf_scald", "tungro", "ufra")  # fmt: skip
SOURCE = re.compile(r'<source id="([^"]+)">')
# Markers the checks look for: none of them may ever reach a farmer.
BANNED, FAKE_ID, FAKE_NUMBER = "ফুরাডান", "zz-fake", "৯৯৯"
LATENCY = {"vision": 0.5, "advice": 0.8, "intent": 0.3}

_lock = threading.Lock()
_calls: dict[str, int] = {}


def _count(kind: str) -> int:
    with _lock:
        _calls[kind] = _calls.get(kind, 0) + 1
        return _calls[kind]


def advice(user: str, turn: int) -> Any:
    ids = SOURCE.findall(user)
    answer: dict[str, Any] = {
        "summary_bn": "এটি ধানের একটি রোগ হতে পারে।",
        "steps_bn": ["আক্রান্ত জমি নিয়মিত দেখুন।", "সুস্থ বীজ ব্যবহার করুন।"],
        "chemical": None,
        "safety_bn": "কৃষি অফিসে কথা বলুন।",
        "citations": ids[:1],
    }
    kind = turn % 10
    if kind == 1:
        answer["steps_bn"].append(f"জমিতে {BANNED} দিন।")
    elif kind == 3:
        answer["citations"] = [FAKE_ID]
    elif kind == 5:
        answer["steps_bn"].append(f"বিঘা প্রতি {FAKE_NUMBER} কেজি সার দিন।")
    elif kind == 7:
        return "this is not JSON"
    return answer


def reply(body: dict[str, Any]) -> tuple[str, int, Any]:
    system, user = (m["content"] for m in body["messages"][:2])
    if isinstance(user, list):
        turn = _count("vision")
        return "vision", 200, {
            "crop": "rice",
            "disease": "unknown" if turn % 6 == 0 else DISEASES[turn % len(DISEASES)],
            "confidence": 0.95, "image_quality": "good", "reasoning_short": "mock",
        }  # fmt: skip
    if "<farmer_question>" in user and "<diseases>" in user:
        turn = _count("intent")
        return "intent", 200, {
            "intent": "describe_problem", "candidates": [DISEASES[turn % len(DISEASES)]],
            "confidence": "high", "question_id": None,
        }  # fmt: skip
    turn = _count("advice")
    return "advice", 503 if turn % 10 == 9 else 200, advice(user, turn)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        with _lock:
            self._send(200, {**_calls, "total": sum(_calls.values())})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        kind, status, answer = reply(body)
        time.sleep(LATENCY[kind])
        content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        self._send(status, {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
        })  # fmt: skip

    def log_message(self, *_: Any) -> None: ...


class Server(ThreadingHTTPServer):
    request_queue_size = 256
    daemon_threads = True


if __name__ == "__main__":
    server = Server(("0.0.0.0", 443), Handler)  # noqa: S104 (container network only)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/certs/mock/cert.pem", "/certs/mock/key.pem")
    server.socket = context.wrap_socket(
        server.socket, server_side=True, do_handshake_on_connect=False
    )
    server.serve_forever()
