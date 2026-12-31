from pathlib import Path

import pytest
import yaml

from src.application.errors import ConfigError
from src.config_loader import load_config, rules_hash


def test_load_default_config():
    config = load_config()
    assert config["ruleset"]["name"] == "ARKAS_BKU"
    assert config["number_format"]["default_locale"] == "id_ID"
    assert config["validation"]["blocking_codes"] == []


def test_rules_hash_deterministic_and_sensitive():
    config = load_config()
    first = rules_hash(config)
    reordered = {key: config[key] for key in reversed(list(config))}
    assert rules_hash(reordered) == first
    changed = dict(config)
    changed["validation"] = dict(config["validation"], tolerance_rp=1)
    assert rules_hash(changed) != first


def test_invalid_config_rejected(tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump({"ruleset": {"name": "x"}}), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)

    broken = tmp_path / "broken.yaml"
    broken.write_text("ruleset: [", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(broken)

    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.yaml")
