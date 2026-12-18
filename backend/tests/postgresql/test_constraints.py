from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, update
from sqlalchemy.exc import IntegrityError

from app.models import (
    AnswerReceipt, Conflict, Conversation, CrawlJob, DocumentChunk, DocumentVersion,
    Fact, FactEvidence, FactVersion, Message, ReceiptClaim, ReceiptClaimEvidence, SourceDocument,
)


@contextmanager
def rejected(db, constraint):
    with pytest.raises(IntegrityError) as error, db.begin_nested():
        yield
        db.flush()
    assert error.value.orig.diag.constraint_name == constraint


def test_source_and_document_keys(db, document):
    version, chunk = document
    with rejected(db, "uq_source_documents_canonical_url"):
        db.execute(insert(SourceDocument), [{
            "canonical_url": version.source_document.canonical_url,
            "original_url": "https://bank.example/other", "document_type": "html",
        }])
    with rejected(db, "uq_document_versions_source_document_id"):
        db.execute(insert(DocumentVersion), [{
            "source_document_id": version.source_document_id, "version_number": 1,
            "content_hash": "different", "extracted_text": "Synthetic text",
            "extractor_version": "fixture", "crawled_at": version.crawled_at,
        }])
    with rejected(db, "uq_document_chunks_document_version_id"):
        db.execute(insert(DocumentChunk), [{
            "document_version_id": version.id, "chunk_index": chunk.chunk_index,
            "content": chunk.content, "content_hash": chunk.content_hash,
        }])
    with rejected(db, "guard_document_versions_history"):
        version.extracted_text = "Overwritten text"
    with rejected(db, "guard_document_chunks_history"):
        chunk.content = "Overwritten chunk"
    version.processing_status = "ready"
    db.flush()
    with rejected(db, "guard_ready_document_version"):
        version.processing_status = "failed"


@pytest.mark.parametrize(("fields", "constraint"), [
    ({"start_offset": 8}, "ck_document_chunks_offset_range"),
    ({"start_offset": 12, "end_offset": 11}, "ck_document_chunks_offset_range"),
    ({"page_number": 0}, "ck_document_chunks_page_number_positive"),
    ({"start_offset": 1, "end_offset": 4}, "check_document_chunks_excerpt"),
    ({"embedding": [0.1]}, "ck_document_chunks_embedding_identity"),
])
def test_invalid_chunks(db, document, fields, constraint):
    version, _ = document
    with rejected(db, constraint):
        db.execute(insert(DocumentChunk), [{
            "document_version_id": version.id, "chunk_index": 1,
            "content": "synthetic", "content_hash": "synthetic-chunk-hash", **fields,
        }])


def test_fact_identity_key(db, fact_version):
    fact = fact_version.fact
    with rejected(db, "uq_fact_identity"):
        db.execute(insert(Fact), [{
            "fact_type": fact.fact_type, "entity_key": fact.entity_key, "entity_name": "Another label",
            "scope_key": fact.scope_key, "attribute": fact.attribute,
        }])
    with rejected(db, "guard_facts_history"):
        fact.scope_key = "changed-scope"


@pytest.mark.parametrize(("fields", "constraint"), [
    ({"effective_from": date(2030, 2, 1), "effective_until": date(2030, 1, 1)},
     "ck_fact_versions_effective_range"),
    ({"value_type": "range", "numeric_min": Decimal(2), "numeric_max": Decimal(1)},
     "ck_fact_versions_numeric_range"),
    ({"value_type": "numeric"}, "ck_fact_versions_typed_value"),
    ({"value_type": "numeric", "numeric_value": Decimal("NaN")}, "ck_fact_versions_finite_numeric_values"),
    ({"verification_status": "verified"}, "ck_fact_versions_verification_times"),
])
def test_invalid_fact_versions(db, fact_version, fields, constraint):
    with rejected(db, constraint):
        db.execute(insert(FactVersion), [{
            "fact_id": fact_version.fact_id, "version_number": 2, "value_type": "unknown", **fields,
        }])


def evidence_fields(document, fact_version):
    version, chunk = document
    return {
        "fact_version_id": fact_version.id, "document_version_id": version.id,
        "document_chunk_id": chunk.id, "supporting_passage": "synthetic",
        "start_offset": 8, "end_offset": 17, "evidence_hash": "synthetic-evidence-hash",
        "evidence_role": "supports", "extraction_method": "fixture",
    }


def test_evidence_requires_correct_document_version_and_excerpt(db, document, fact_version):
    first, _ = document
    second = DocumentVersion(
        source_document_id=first.source_document_id, version_number=2, content_hash="synthetic-hash-2",
        extracted_text=first.extracted_text, extractor_version="fixture", crawled_at=first.crawled_at,
    )
    db.add(second)
    db.flush()
    fields = evidence_fields(document, fact_version)

    for invalid, constraint in [
        ({"fact_version_id": uuid4()}, "fk_fact_evidence_fact_version_id_fact_versions"),
        ({"document_version_id": second.id}, "fk_fact_evidence_document_chunk_id_document_chunks"),
        ({"start_offset": 0, "end_offset": 9}, "check_fact_evidence_excerpt"),
        ({"supporting_passage": "Résumé", "start_offset": 0, "end_offset": 6}, "check_fact_evidence_excerpt"),
    ]:
        with rejected(db, constraint):
            db.execute(insert(FactEvidence), [{**fields, **invalid}])


def test_conflict_versions_are_distinct_unordered_and_from_one_fact(db, fact_version):
    candidate = FactVersion(fact_id=fact_version.fact_id, version_number=2, value_type="unknown")
    other_fact = Fact(
        fact_type="fee", entity_key="other-synthetic", entity_name="Other synthetic",
        attribute="example", scope_key="other",
    )
    other_version = FactVersion(fact=other_fact, version_number=1, value_type="unknown")
    db.add_all([candidate, other_version])
    db.flush()

    fields = {
        "fact_id": fact_version.fact_id, "first_fact_version_id": fact_version.id,
        "second_fact_version_id": candidate.id, "conflict_type": "value", "description": "Fixture",
    }
    for invalid, constraint in [
        ({"second_fact_version_id": fact_version.id}, "ck_conflicts_distinct_versions"),
        ({"second_fact_version_id": other_version.id}, "fk_conflicts_second_fact_version_id_fact_versions"),
        ({"status": "resolved"}, "ck_conflicts_resolution_metadata"),
    ]:
        with rejected(db, constraint):
            db.execute(insert(Conflict), [{**fields, **invalid}])

    db.execute(insert(Conflict), [fields])
    with rejected(db, "uq_conflicts_unordered_pair"):
        db.execute(insert(Conflict), [{
            **fields, "first_fact_version_id": candidate.id, "second_fact_version_id": fact_version.id,
        }])


def test_receipt_claim_protects_historical_inputs(db, document, fact_version):
    assistant = Message(
        conversation=Conversation(language="en"), role="assistant", content="Synthetic answer", language="en",
    )
    user = Message(conversation=assistant.conversation, role="user", content="Synthetic question", language="en")
    db.add_all([assistant, user])
    db.flush()

    now = datetime.now(timezone.utc)
    fields = {
        "message_id": assistant.id, "overall_status": "verified", "model_identifier": "fixture-model",
        "verification_pipeline_version": "fixture-1", "generated_at": now, "checked_at": now,
    }
    with rejected(db, "fk_answer_receipts_message_id_messages"):
        db.execute(insert(AnswerReceipt), [{**fields, "message_id": user.id}])
    receipt = AnswerReceipt(**fields)
    db.add(receipt)
    db.flush()
    with rejected(db, "uq_answer_receipts_message_id"):
        db.execute(insert(AnswerReceipt), [fields])

    claim_fields = {
        "answer_receipt_id": receipt.id, "claim_index": 0, "claim_text": "Synthetic claim",
        "claim_type": "fee", "verification_status": "verified",
    }
    with rejected(db, "ck_receipt_claims_verified_claim_fact"):
        db.execute(insert(ReceiptClaim), [claim_fields])
    claim = ReceiptClaim(**claim_fields, fact_version_id=fact_version.id)
    evidence = FactEvidence(**evidence_fields(document, fact_version))
    next_version = FactVersion(fact_id=fact_version.fact_id, version_number=2, value_type="unknown")
    db.add_all([claim, evidence, next_version])
    db.flush()
    unrelated_evidence = FactEvidence(**evidence_fields(document, next_version))
    db.add(unrelated_evidence)
    db.flush()

    with rejected(db, "uq_receipt_claims_answer_receipt_id"):
        db.execute(insert(ReceiptClaim), [{**claim_fields, "fact_version_id": fact_version.id}])
    link_fields = {"receipt_claim_id": claim.id, "fact_version_id": fact_version.id}
    with rejected(db, "fk_receipt_claim_evidence_fact_evidence_id_fact_evidence"):
        db.execute(insert(ReceiptClaimEvidence), [{**link_fields, "fact_evidence_id": unrelated_evidence.id}])

    db.execute(insert(ReceiptClaimEvidence), [{**link_fields, "fact_evidence_id": evidence.id}])
    for operation, constraint in [
        (delete(FactEvidence).where(FactEvidence.id == evidence.id),
         "fk_receipt_claim_evidence_fact_evidence_id_fact_evidence"),
        (delete(DocumentVersion).where(DocumentVersion.id == evidence.document_version_id),
         "fk_document_chunks_document_version_id_document_versions"),
        (update(FactVersion).where(FactVersion.id == fact_version.id).values(value_type="text", text_value="edited"),
         "guard_fact_versions_history"),
        (update(FactEvidence).where(FactEvidence.id == evidence.id).values(evidence_hash="edited"),
         "guard_fact_evidence_history"),
        (update(AnswerReceipt).where(AnswerReceipt.id == receipt.id).values(overall_status="conflicting"),
         "guard_answer_receipts_history"),
    ]:
        with rejected(db, constraint):
            db.execute(operation)


def test_crawl_job_errors_use_fixed_codes_and_messages(db):
    fields = {"job_type": "retry", "status": "failed", "error_code": "timeout"}
    with rejected(db, "ck_crawl_jobs_attempt_count_nonnegative"):
        db.execute(insert(CrawlJob), [{**fields, "attempt_count": -1}])
    # Bypass ORM enum validation so this asserts the database CHECK itself.
    with rejected(db, "ck_crawl_jobs_error_message"):
        db.connection().exec_driver_sql(
            "INSERT INTO crawl_jobs (id, job_type, error_message) VALUES (%s, 'retry', 'Unapproved text')",
            (uuid4(),),
        )
    assert db.scalar(insert(CrawlJob).returning(CrawlJob.id), [{**fields, "error_message": "Request timed out"}])


def test_supersession_is_preserved(db, fact_version):
    fact_version.verification_status = "superseded"
    fact_version.superseded_at = datetime.now(timezone.utc)
    db.flush()
    with rejected(db, "guard_superseded_fact_version"):
        fact_version.verification_status = "unverified"
        fact_version.superseded_at = None
