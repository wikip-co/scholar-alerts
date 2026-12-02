from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from ..models import RawMessage


class MessageSource(Protocol):
    def iter_messages(
        self,
        *,
        existing_ids: set[str] | None = None,
        max_messages: int | None = None,
    ) -> Iterator[RawMessage]: ...
