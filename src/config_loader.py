from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from src.application.errors import ConfigError

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "rules_arkas.yaml"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Cannot read config: {config_path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML config: {config_path}") from exc

    if not isinstance(data, dict):
        raise ConfigError("Config root must be a mapping")

    ruleset = data.get("ruleset")
    validation = data.get("validation")
    number_format = data.get("number_format")
    parser = data.get("parser")

    if not isinstance(ruleset, dict):
        raise ConfigError("Missing ruleset mapping")
    for key in ("name", "version", "source_profile"):
        if not isinstance(ruleset.get(key), str) or not ruleset[key].strip():
            raise ConfigError(f"ruleset.{key} must be a non-empty string")

    if not isinstance(validation, dict):
        raise ConfigError("Missing validation mapping")
    tolerance = validation.get("tolerance_rp")
    if not isinstance(tolerance, int) or isinstance(tolerance, bool) or tolerance < 0:
        raise ConfigError("validation.tolerance_rp must be a non-negative integer")
    blocking_codes = validation.get("blocking_codes")
    if not isinstance(blocking_codes, list) or not all(isinstance(c, str) for c in blocking_codes):
        raise ConfigError("validation.blocking_codes must be a list of strings")

    if not isinstance(number_format, dict):
        raise ConfigError("Missing number_format mapping")
    if not isinstance(number_format.get("default_locale"), str):
        raise ConfigError("number_format.default_locale must be a string")

    if not isinstance(parser, dict):
        raise ConfigError("Missing parser mapping")
    max_pdf_bytes = parser.get("max_pdf_bytes")
    max_pages = parser.get("max_pages")
    if not isinstance(max_pdf_bytes, int) or isinstance(max_pdf_bytes, bool) or max_pdf_bytes <= 0:
        raise ConfigError("parser.max_pdf_bytes must be a positive integer")
    if not isinstance(max_pages, int) or isinstance(max_pages, bool) or max_pages <= 0:
        raise ConfigError("parser.max_pages must be a positive integer")
    date_formats = parser.get("date_formats")
    if not isinstance(date_formats, list) or not date_formats or not all(
        isinstance(fmt, str) and fmt for fmt in date_formats
    ):
        raise ConfigError("parser.date_formats must be a non-empty list of strings")

    return data


def rules_hash(config: dict[str, Any]) -> str:
    canonical = json.dumps(
        config,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
