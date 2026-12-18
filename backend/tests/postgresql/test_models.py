from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models import (
    AnswerReceipt, Conflict, Conversation, DocumentVersion, Fact, FactEvidence,
    FactVersion, Message, ReceiptClaim, ReceiptClaimEvidence, SourceDocument,
)
from app.models.enums import (
    ClaimStatus, ConflictStatus, ConflictType, EvidenceRole, FactType,
    FactVerificationStatus, MessageRole, ProcessingStatus, ReceiptStatus, SourceStatus, ValueType,
)
from app.schemas.facts import FactVersionRead


def test_document_versions_and_search_preparation(db, document):
    first, chunk = document
    assert first.version_number == 1
    assert chunk.document_version is first
    assert chunk.embedding is None

    first.processing_status = ProcessingStatus.READY
    source_id = first.source_document_id
    revision = DocumentVersion(
        source_document_id=source_id,
        version_number=DocumentVersion.next_version_number(db, source_id),
        content_hash="synthetic-hash-b",
        extracted_text="Revised synthetic excerpt.",
        extractor_version="fixture-1",
        crawled_at=first.crawled_at,
    )
    db.add(revision)
    db.flush()
    assert db.scalar(DocumentVersion.current(source_id)) is first
    revision.processing_status = ProcessingStatus.READY

    reverted = DocumentVersion(
        source_document_id=source_id,
        version_number=DocumentVersion.next_version_number(db, source_id),
        content_hash=first.content_hash,
        extracted_text=first.extracted_text,
        extractor_version=first.extractor_version,
        crawled_at=first.crawled_at,
        processing_status=ProcessingStatus.READY,
    )
    db.add(reverted)
    first.source_document.status = SourceStatus.UNAVAILABLE
    chunk.embedding = [0.1, 0.2]
    chunk.embedding_model = "synthetic-fixture"
    chunk.embedding_version = "1"
    db.flush()
    db.expire_all()

    assert db.scalar(DocumentVersion.current(source_id)) is reverted
    assert [v.version_number for v in first.source_document.versions] == [1, 2, 3]
    assert first.extracted_text == "Résumé: synthetic excerpt."
    assert first.content_hash == reverted.content_hash
    assert list(chunk.embedding) == pytest.approx([0.1, 0.2])
    assert db.scalar(text("""
        SELECT search_vector @@ plainto_tsquery('simple', 'synthetic') FROM document_chunks
    """)) is True


def test_typed_decimal_values_and_scoping(db, fact_version):
    fact = fact_version.fact
    exact = Decimal("123.012345678901234567890123456789")
    candidate = FactVersion(
        fact=fact, version_number=2, value_type=ValueType.NUMERIC, numeric_value=exact,
        currency="XXX", effective_from=date(2030, 1, 1),
    )
    different_candidate = FactVersion(
        fact=fact, version_number=3, value_type=ValueType.NUMERIC, numeric_value=Decimal(0),
        currency="XXX", effective_from=date(2030, 1, 1),
    )
    scoped = Fact(
        fact_type=fact.fact_type, entity_key=fact.entity_key, entity_name=fact.entity_name,
        attribute=fact.attribute, scope_key="synthetic-waiver",
        applicability={"fixture_condition": "category-b"},
    )
    range_version = FactVersion(
        fact=scoped, version_number=1, value_type=ValueType.RANGE,
        numeric_min=Decimal("0.12"), numeric_max=Decimal("0.13"), unit="percent",
    )
    db.add_all([candidate, different_candidate, range_version])
    db.flush()
    db.expire_all()

    assert fact_version.numeric_value is None and fact_version.effective_from is None
    assert candidate.numeric_value == exact
    assert different_candidate.numeric_value == Decimal(0)
    assert len(fact.versions) == 3
    assert candidate.verification_status == FactVerificationStatus.UNVERIFIED
    assert (range_version.numeric_min, range_version.numeric_max) == (Decimal("0.12"), Decimal("0.13"))
    assert range_version.fact.applicability == {"fixture_condition": "category-b"}
    read = FactVersionRead.model_validate(candidate)
    assert read.model_dump(mode="json")["numeric_value"] == str(exact)
    assert "extraction_metadata" not in read.model_dump()


def test_reviews_can_resolve_conflicts(db, fact_version):
    next_version = FactVersion(
        fact=fact_version.fact, version_number=2, value_type=ValueType.BOOLEAN, boolean_value=False,
    )
    db.add(next_version)
    db.flush()
    conflict = Conflict(
        fact_id=fact_version.fact_id, first_fact_version_id=fact_version.id,
        second_fact_version_id=next_version.id, conflict_type=ConflictType.VALUE,
        description="Synthetic discrepancy",
    )
    db.add(conflict)
    db.flush()
    assert conflict.status == ConflictStatus.UNRESOLVED
    assert conflict.first_fact_version is fact_version
    assert conflict.second_fact_version is next_version

    conflict.status = ConflictStatus.RESOLVED
    conflict.resolved_at = conflict.detected_at
    conflict.resolution_reason = "Synthetic review"
    conflict.resolved_by = "synthetic-reviewer"
    db.flush()
    db.refresh(conflict)
    assert conflict.status == ConflictStatus.RESOLVED


def test_receipt_replays_after_source_and_fact_supersession(db, document, fact_version):
    version, chunk = document
    primary = FactEvidence(
        fact_version_id=fact_version.id, document_version_id=version.id, document_chunk_id=chunk.id,
        supporting_passage="synthetic", start_offset=8, end_offset=17,
        evidence_hash="synthetic-evidence-a", evidence_role=EvidenceRole.SUPPORTS,
        extraction_method="fixture",
    )
    secondary = FactEvidence(
        fact_version_id=fact_version.id, document_version_id=version.id,
        supporting_passage="excerpt", evidence_hash="synthetic-evidence-b",
        evidence_role=EvidenceRole.CONTRADICTS, extraction_method="fixture",
    )
    db.add_all([primary, secondary])
    db.flush()

    conversation = Conversation(language="en")
    user = Message(conversation=conversation, role=MessageRole.USER, content="Synthetic query", language="en")
    assistant = Message(
        conversation=conversation, role=MessageRole.ASSISTANT, content="Synthetic reply", language="en"
    )
    db.add(user)
    db.flush()
    db.add(assistant)
    db.flush()
    now = datetime.now(timezone.utc)
    receipt = AnswerReceipt(
        message=assistant, overall_status=ReceiptStatus.PARTIALLY_VERIFIED,
        model_identifier="synthetic-model", verification_pipeline_version="fixture-1",
        generated_at=now, checked_at=now,
    )
    checked = ReceiptClaim(
        answer_receipt=receipt, claim_index=0, claim_text="Synthetic checked claim",
        claim_type=FactType.FEE, verification_status=ClaimStatus.VERIFIED, fact_version=fact_version,
    )
    uncertain = ReceiptClaim(
        answer_receipt=receipt, claim_index=1, claim_text="Synthetic uncertain claim",
        claim_type=FactType.OTHER, verification_status=ClaimStatus.INSUFFICIENT_EVIDENCE,
    )
    db.add_all([checked, uncertain])
    db.flush()
    db.add_all([
        ReceiptClaimEvidence(receipt_claim=checked, fact_evidence_id=record.id)
        for record in (primary, secondary)
    ])
    db.flush()

    fact_version.verification_status = FactVerificationStatus.SUPERSEDED
    fact_version.superseded_at = now
    later = DocumentVersion(
        source_document_id=version.source_document_id, version_number=2, content_hash="later-synthetic",
        extracted_text="Synthetic replacement.", extractor_version="fixture-1",
        crawled_at=now, processing_status=ProcessingStatus.READY,
    )
    db.add(later)
    db.flush()
    db.expire_all()

    assert conversation.session_id.version == 4
    assert conversation.messages == [user, assistant]
    assert assistant.answer_receipt is receipt
    assert receipt.claims == [checked, uncertain]
    assert checked.fact_version.verification_status == FactVerificationStatus.SUPERSEDED
    assert receipt.overall_status == ReceiptStatus.PARTIALLY_VERIFIED
    assert checked.verification_status == ClaimStatus.VERIFIED
    assert {link.fact_evidence for link in checked.evidence_links} == {primary, secondary}
    assert set(fact_version.evidence) == {primary, secondary}
    assert primary.document_chunk is chunk
    assert primary.document_version is version
    assert db.scalar(DocumentVersion.current(version.source_document_id)) is later

    # A deliberate privacy purge removes conversation data and leaves source history.
    db.delete(conversation)
    db.flush()
    assert db.scalar(select(AnswerReceipt.id)) is None
    assert db.scalar(select(ReceiptClaimEvidence.fact_evidence_id)) is None
    assert db.scalar(select(FactEvidence.id).where(FactEvidence.id == primary.id)) == primary.id


def test_concurrent_document_writers_serialize_allocation(migrated_engine):
    with Session(migrated_engine) as seed, seed.begin():
        source = SourceDocument(
            canonical_url="https://bank.example/synthetic-lock",
            original_url="https://bank.example/synthetic-lock",
            document_type="html",
        )
        seed.add(source)
        seed.flush()
        source_id = source.id

    with Session(migrated_engine) as writer, writer.begin():
        number = DocumentVersion.next_version_number(writer, source_id)
        writer.add(DocumentVersion(
            source_document_id=source_id, version_number=number, content_hash="lock-fixture",
            extracted_text="Synthetic fixture", extractor_version="fixture",
            crawled_at=datetime(2030, 1, 1, tzinfo=timezone.utc), processing_status="ready",
        ))
        writer.flush()

        with Session(migrated_engine) as contender:
            assert contender.scalar(DocumentVersion.current(source_id)) is None
            contender.execute(text("SET LOCAL lock_timeout = '200ms'"))
            with pytest.raises(OperationalError) as error:
                DocumentVersion.next_version_number(contender, source_id)
            assert error.value.orig.sqlstate == "55P03"

    with Session(migrated_engine) as retried:
        assert retried.scalar(DocumentVersion.current(source_id)).version_number == 1
        assert DocumentVersion.next_version_number(retried, source_id) == 2
