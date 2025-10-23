"""Data models used throughout the http2hydra project."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from typing import Literal

ParameterStyle = Literal["query", "form", "json", "raw"]


@dataclass
class HttpRequest:
    """Simplified representation of an HTTP request."""

    method: str
    path: str
    version: str
    headers: List[Tuple[str, str]]
    body: str
    host: str
    port: Optional[int]

    @property
    def header_dict(self) -> Dict[str, str]:
        """Return a case-insensitive mapping of header names to values."""

        return {name.lower(): value for name, value in self.headers}


@dataclass
class Parameter:
    """A name/value pair extracted from a request."""

    name: str
    value: str
    raw_value: Any
    key_path: Tuple[Union[str, int], ...] | None = None

    def pretty(self) -> str:
        """Return a printable representation of the parameter's value."""

        return self.value


@dataclass
class ParameterSet:
    """Container describing detected parameters and how to render them."""

    parameters: List[Parameter]
    style: ParameterStyle
    source: Optional[str] = None

    def __iter__(self) -> Iterable[Parameter]:
        return iter(self.parameters)

    def __len__(self) -> int:  # pragma: no cover - trivial
        return len(self.parameters)

    def __getitem__(self, item: int) -> Parameter:  # pragma: no cover - trivial
        return self.parameters[item]

    def empty(self) -> bool:
        return not self.parameters


class RequestParseError(Exception):
    """Raised when the HTTP request file cannot be parsed."""


HeaderList = Sequence[Tuple[str, str]]
ParameterList = Sequence[Parameter]
