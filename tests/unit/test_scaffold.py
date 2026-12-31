from pathlib import Path

import yaml

from src.contracts import Finding, ParseResult, RunResult, ValidationResult
from src.schemas import FindingStage, ProcessStatus, Severity, ValidationStatus, WorkflowStatus


def test_status_enums():
    assert ValidationStatus.PASS.value == "PASS"
    assert ValidationStatus.WARN.value == "WARN"
    assert ValidationStatus.FAIL.value == "FAIL"
    assert ProcessStatus.PARTIAL.value == "PARTIAL"
    assert Severity.NOT_CHECKED.value == "NOT_CHECKED"
    assert WorkflowStatus.TERKUNCI.value == "TERKUNCI"
    assert FindingStage.PARSER.value == "PARSER"


def test_contracts_construct():
    finding = Finding(
        code="TEST",
        severity=Severity.WARNING,
        message="contoh",
        stage=FindingStage.PARSER,
    )
    assert finding.created_at
    assert ParseResult.__name__ == "ParseResult"
    assert ValidationResult.__name__ == "ValidationResult"
    assert RunResult.__name__ == "RunResult"


def test_rules_config_parses():
    root = Path(__file__).resolve().parents[2]
    data = yaml.safe_load((root / "config" / "rules_arkas.yaml").read_text(encoding="utf-8"))
    assert data["ruleset"]["name"] == "ARKAS_BKU"
    assert data["number_format"]["default_locale"] == "id_ID"
    assert data["validation"]["blocking_codes"] == []
