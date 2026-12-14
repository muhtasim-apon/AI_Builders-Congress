"""ScanService with the hybrid retriever: order, gate, degradation (spec 10.4; D-060)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from sqlalchemy.exc import ProgrammingError

from app.domain.rag_fusion import Gate
from app.rag.retriever import Retrieval
from app.services.llm import LlmUnavailableError
from app.services.scans import ScanService


class Llm:
    async def advice(self, *_a, **_k):
        raise LlmUnavailableError("offline")


class Fake:
    def __init__(self, ids=(), passed=True, exc=None):
        self.ids, self.passed, self.exc, self.calls = list(ids), passed, exc, []

    async def retrieve(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        gate = Gate(self.passed, "x", None, len(self.ids))
        return Retrieval(self.ids, "hybrid", gate)


def service(retriever=None):
    svc = ScanService(engine=None, llm=Llm(), max_upload_mb=5)  # type: ignore[arg-type]
    svc.retriever = retriever
    return svc


def hit_ids(svc, question=None):
    return [h.chunk.id for h in asyncio.run(svc.retrieve("tungro", question))]


def test_hybrid_order_and_question_are_used():
    fake = Fake(["fs09-tun-p1-management", "fs09-tun-p1-symptoms"])
    assert hit_ids(service(fake), "কী করব") == fake.ids
    assert fake.calls[0]["disease"] == "tungro" and fake.calls[0]["question"] == "কী করব"


def test_error_gives_no_advice_so_a_retired_document_cannot_return():
    assert hit_ids(service(Fake(exc=OSError("db down")))) == []


def test_only_missing_kb_tables_use_the_bundled_search():
    def failure(state):
        return ProgrammingError("SELECT", {}, SimpleNamespace(sqlstate=state))

    assert hit_ids(service(Fake(exc=failure("42P01")))) == hit_ids(service()) != []
    assert hit_ids(service(Fake(exc=failure("42501")))) == []  # permission denied: fail closed


def test_failed_gate_gives_no_advice_even_if_the_event_cannot_be_stored():
    # engine=None: recording the kb.gap event fails, and the farmer still gets a clean "none"
    svc = service(Fake([], passed=False))
    assert asyncio.run(svc.make_advice("tungro")) == ({}, [], "none")


def test_chunk_ids_unknown_to_the_bundled_kb_are_dropped():
    assert hit_ids(service(Fake(["ghost", "fs09-tun-p1-overview"]))) == ["fs09-tun-p1-overview"]
    assert asyncio.run(service(Fake(["ghost"])).make_advice("tungro")) == ({}, [], "none")
