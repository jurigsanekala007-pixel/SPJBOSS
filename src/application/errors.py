class SpjbosError(Exception):
    """Base error for SPJBOS application errors."""


class ConfigError(SpjbosError):
    """Invalid or unreadable rules configuration."""


class ParserError(SpjbosError):
    """Preflight or PDF parsing failure with a stable rule code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
