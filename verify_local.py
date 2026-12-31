from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "rules_arkas.yaml"


def main() -> int:
    from src.contracts import Finding, RunResult
    from src.schemas import FindingStage, Severity, ValidationStatus

    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(config, dict)
    assert config["ruleset"]["name"] == "ARKAS_BKU"
    assert ValidationStatus.PASS.value == "PASS"
    assert Severity.WARNING.value == "WARNING"
    assert FindingStage.PARSER.value == "PARSER"
    assert Finding and RunResult
    print("verify_local: scaffold OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
