from __future__ import annotations


class ScholarAlertsError(Exception):
    code: str = "scholar_alerts_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class ConfigurationError(ScholarAlertsError):
    code = "configuration_error"


class InvalidArgumentError(ScholarAlertsError):
    code = "invalid_argument"


class TransportError(ScholarAlertsError):
    code = "transport_error"


class StorageError(ScholarAlertsError):
    code = "storage_error"
