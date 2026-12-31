from src.config_loader import load_config, rules_hash
from src.contracts import Finding, RunResult
from src.sanitizers import parse_amount
from src.schemas import FindingStage, Severity, ValidationStatus


def main() -> int:
    config = load_config()
    assert config["ruleset"]["name"] == "ARKAS_BKU"
    assert len(rules_hash(config)) == 64
    assert ValidationStatus.PASS.value == "PASS"
    assert Severity.WARNING.value == "WARNING"
    assert FindingStage.PARSER.value == "PARSER"
    assert parse_amount("1.234.567") == 1234567
    assert Finding and RunResult
    print("verify_local: scaffold OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
