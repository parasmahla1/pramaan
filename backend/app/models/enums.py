from enum import StrEnum


class DocumentType(StrEnum):
    HTML = "html"
    PDF = "pdf"
    OTHER = "other"


class SourceStatus(StrEnum):
    DISCOVERED = "discovered"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


class FactType(StrEnum):
    INTEREST_RATE = "interest_rate"
    FEE = "fee"
    MINIMUM_BALANCE = "minimum_balance"
    ELIGIBILITY_REQUIREMENT = "eligibility_requirement"
    REQUIRED_DOCUMENT = "required_document"
    TRANSACTION_LIMIT = "transaction_limit"
    POLICY_CONDITION = "policy_condition"
    PRODUCT_FEATURE = "product_feature"
    OTHER = "other"


class ValueType(StrEnum):
    NUMERIC = "numeric"
    RANGE = "range"
    TEXT = "text"
    BOOLEAN = "boolean"
    UNKNOWN = "unknown"


class FactVerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    CONFLICTING = "conflicting"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


class EvidenceRole(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"


class ConflictType(StrEnum):
    VALUE = "value"
    APPLICABILITY = "applicability"
    EFFECTIVE_DATE = "effective_date"
    UNIT = "unit"
    OTHER = "other"


class ConflictStatus(StrEnum):
    UNRESOLVED = "unresolved"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class CrawlJobType(StrEnum):
    INITIAL = "initial"
    SCHEDULED_REFRESH = "scheduled_refresh"
    MANUAL_REFRESH = "manual_refresh"
    RETRY = "retry"


class CrawlStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class CrawlErrorCode(StrEnum):
    NETWORK = "network"
    TIMEOUT = "timeout"
    HTTP = "http"
    EXTRACTION = "extraction"
    UNKNOWN = "unknown"


class CrawlErrorMessage(StrEnum):
    NETWORK = "Connection failed"
    TIMEOUT = "Request timed out"
    HTTP = "Unexpected HTTP response"
    EXTRACTION = "Document extraction failed"
    UNKNOWN = "Crawl failed"


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"
    EXPIRED = "expired"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class ReceiptStatus(StrEnum):
    VERIFIED = "verified"
    PARTIALLY_VERIFIED = "partially_verified"
    CONFLICTING = "conflicting"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    REFUSED = "refused"


class ClaimStatus(StrEnum):
    VERIFIED = "verified"
    CONFLICTING = "conflicting"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    REJECTED = "rejected"
