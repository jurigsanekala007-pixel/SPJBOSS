class SpjbosError(Exception):
    """Base error for SPJBOS application errors."""


class ConfigError(SpjbosError):
    """Invalid or unreadable rules configuration."""
