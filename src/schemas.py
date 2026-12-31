from enum import Enum


class ValidationStatus(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


class ProcessStatus(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"
    NOT_CHECKED = "NOT_CHECKED"


class WorkflowStatus(str, Enum):
    DRAFT = "DRAFT"
    MENUNGGU_REVIEW = "MENUNGGU_REVIEW"
    TERVERIFIKASI = "TERVERIFIKASI"
    TERKUNCI = "TERKUNCI"


class FindingStage(str, Enum):
    PREFLIGHT = "PREFLIGHT"
    PARSER = "PARSER"
    NORMALIZER = "NORMALIZER"
    VALIDATOR = "VALIDATOR"
    PERSISTENCE = "PERSISTENCE"
    EXPORT = "EXPORT"
    ARCHIVE = "ARCHIVE"
