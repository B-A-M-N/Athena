"""Verify-before-persist extraction proposals (audit item 15, P0)."""

from __future__ import annotations

import hashlib

import pytest

from athena.research.models import SourceRecord
from athena.research.service import ResearchService
from athena.research.span_verification import (
    verify_extraction_proposals,
)
from athena.research.store import ResearchStore
from athena.state.database import Database


class _StubArtifacts:
    def __init__(self, content: bytes):
        self.content = content
        self.loaded = 0

    async def load(self, ref):
        self.loaded += 1
        return self.content


class _StubRequest:
    task_id = "task_1"


class _StubContext:
    workspace = None


def _source_record(content: bytes, *, artifact_uri="artifact://test/blob"):
    return SourceRecord(
        id="src_test",
        canonical_uri="https://example.com/page",
        content_hash=hashlib.sha256(content).hexdigest(),
        artifact_uri=artifact_uri,
        task_id="task_1",
    )


@pytest.fixture
async def db():
    database = Database(":memory:")
    await database._ensure_ready()
    yield database
    await database.close()


async def test_valid_excerpt_is_verified_and_persisted(db):
    content = b"the quick brown fox jumps over the lazy dog"
    store = ResearchStore(db)
    await store.save_source(_source_record(content))
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    request = _StubRequest()
    context = _StubContext()
    proposals = [
        {
            "source_id": "src_test",
            "claim": "The fox is quick",
            "span": {"text": "quick brown fox", "locator": {}},
        }
    ]
    outcome = await verify_extraction_proposals(
        ports, request, context, proposals, {"https://example.com/page": {"id": "src_test"}}
    )
    assert not outcome["errors"]
    assert len(outcome["evidence_records"]) == 1
    record = outcome["evidence_records"][0]
    assert record["metadata"]["verification_status"] == "verified"


async def test_invented_excerpt_is_rejected(db):
    content = b"the quick brown fox jumps over the lazy dog"
    store = ResearchStore(db)
    await store.save_source(_source_record(content))
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    proposals = [
        {
            "source_id": "src_test",
            "claim": "Invented claim",
            "span": {"text": "purple elephant rides a bicycle"},
        }
    ]
    outcome = await verify_extraction_proposals(
        ports, _StubRequest(), _StubContext(), proposals, {}
    )
    assert not outcome["evidence_records"]
    assert any("does not occur" in item["error"] for item in outcome["errors"])


async def test_altered_source_hash_is_rejected(db):
    content = b"the quick brown fox jumps over the lazy dog"
    altered = b"the slow brown fox jumps over the lazy dog"
    source = SourceRecord(
        id="src_test",
        canonical_uri="https://example.com/page",
        content_hash=hashlib.sha256(altered).hexdigest(),  # different from actual content
        artifact_uri="artifact://test/blob",
        task_id="task_1",
    )
    store = ResearchStore(db)
    await store.save_source(source)
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    proposals = [
        {
            "source_id": "src_test",
            "claim": "Claim",
            "span": {"text": "quick brown fox"},
        }
    ]
    outcome = await verify_extraction_proposals(
        ports, _StubRequest(), _StubContext(), proposals, {}
    )
    assert not outcome["evidence_records"]
    assert any("hash mismatch" in item["error"] for item in outcome["errors"])


async def test_invisible_source_is_rejected(db):
    content = b"hello world"
    source = SourceRecord(
        id="src_other",
        canonical_uri="https://other.com/page",
        content_hash=hashlib.sha256(content).hexdigest(),
        artifact_uri="artifact://test/blob",
        task_id="some_other_task",  # different task: invisible
    )
    store = ResearchStore(db)
    await store.save_source(source)
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    proposals = [
        {
            "source_id": "src_other",
            "claim": "Claim",
            "span": {"text": "hello"},
        }
    ]
    outcome = await verify_extraction_proposals(
        ports, _StubRequest(), _StubContext(), proposals, {}
    )
    assert not outcome["evidence_records"]
    assert any("unknown source" in item["error"] for item in outcome["errors"])


async def test_wrong_locator_is_rejected(db):
    content = b"line one\nline two\nline three"
    store = ResearchStore(db)
    await store.save_source(_source_record(content))
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    proposals = [
        {
            "source_id": "src_test",
            "claim": "Claim",
            "span": {"text": "line two", "locator": {"line": 1}},  # actual line 2
        }
    ]
    outcome = await verify_extraction_proposals(
        ports, _StubRequest(), _StubContext(), proposals, {}
    )
    assert not outcome["evidence_records"]
    assert any("locator" in item["error"] for item in outcome["errors"])


async def test_valid_uri_resolution(db):
    content = b"hello world"
    store = ResearchStore(db)
    await store.save_source(_source_record(content))
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    proposals = [
        {
            "uri": "https://example.com/page",
            "claim": "Claim",
            "span": {"text": "hello"},
        }
    ]
    outcome = await verify_extraction_proposals(
        ports,
        _StubRequest(),
        _StubContext(),
        proposals,
        {"https://example.com/page": {"id": "src_test"}},
    )
    assert not outcome["errors"]
    assert len(outcome["evidence_records"]) == 1


async def test_stale_source_revision_hash_mismatch(db):
    """A revision change without a hash update fails the hash check."""
    content = b"original text"
    stale_source = SourceRecord(
        id="src_test",
        canonical_uri="https://example.com/page",
        content_hash="0" * 64,  # intentionally stale hash
        artifact_uri="artifact://test/blob",
        revision="rev_1",
        task_id="task_1",
    )
    store = ResearchStore(db)
    await store.save_source(stale_source)
    service = ResearchService(store, artifact_store=_StubArtifacts(content))
    ports = service.span_verification_ports()
    proposals = [
        {
            "source_id": "src_test",
            "claim": "Claim",
            "span": {"text": "original"},
        }
    ]
    outcome = await verify_extraction_proposals(
        ports, _StubRequest(), _StubContext(), proposals, {}
    )
    assert not outcome["evidence_records"]
    assert any("hash mismatch" in item["error"] for item in outcome["errors"])
