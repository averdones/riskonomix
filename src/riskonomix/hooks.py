"""Optional application-owned analysis and offline presentation contracts."""

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from riskonomix.config import Settings
    from riskonomix.study import PreparedStudy


class Analysis(Protocol):
    def __call__(
        self, prepared: PreparedStudy, settings: Settings, root: Path, /
    ) -> None: ...


class Renderer(Protocol):
    def __call__(self, bundle: Path, /) -> Path: ...
