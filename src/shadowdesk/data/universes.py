"""Named, versioned symbol lists.

A universe version is immutable: changing the symbols writes version N+1, so
a run that recorded ``core_etf_us@1`` can always be re-created. Built-in
universes ship in ``config/universes/`` (committed, read-only). Universes and
versions created from the UI are written to ``var/universes/`` (local state).
File names are ``<name>.v<version>.yaml``.
"""

from __future__ import annotations

import datetime as dt
import re
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shadowdesk.data.store import atomic_write_text
from shadowdesk.data.symbols import normalize_symbol

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_FILE_RE = re.compile(r"^(?P<name>[a-z][a-z0-9_]{1,47})\.v(?P<version>[1-9]\d*)\.ya?ml$")

SURVIVORSHIP_WARNING = (
    "Built from today's constituents: companies that shrank, merged or went bankrupt "
    "are missing, so backtests on this universe are biased upwards (survivorship bias)."
)


class UniverseKind(StrEnum):
    ETF = "etf"
    STOCK = "stock"
    MIXED = "mixed"


class UniverseSource(StrEnum):
    BUILTIN = "builtin"
    USER = "user"


class UniverseSpec(BaseModel):
    """What the user submits to create a universe or a new version of one."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Lower-case identifier, e.g. core_etf_us.")
    description: str = Field(default="", max_length=500)
    kind: UniverseKind
    symbols: list[str] = Field(min_length=1, max_length=500)
    pairs: list[tuple[str, str]] = Field(
        default_factory=list,
        description="Candidate pairs for statistical arbitrage; both legs must be in symbols.",
    )
    selection_date: dt.date | None = Field(
        default=None, description="When the constituents were chosen (stock universes)."
    )
    notes: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not NAME_RE.fullmatch(value):
            raise ValueError("use 2-48 lower-case letters, digits or underscores")
        return value

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, value: list[str]) -> list[str]:
        cleaned = [normalize_symbol(s) for s in value]
        dupes = sorted({s for s in cleaned if cleaned.count(s) > 1})
        if dupes:
            raise ValueError(f"duplicate symbols: {', '.join(dupes)}")
        return cleaned

    @field_validator("pairs")
    @classmethod
    def _pairs(cls, value: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return [(normalize_symbol(a), normalize_symbol(b)) for a, b in value]

    @model_validator(mode="after")
    def _pairs_in_symbols(self) -> UniverseSpec:
        missing = sorted({s for pair in self.pairs for s in pair} - set(self.symbols))
        if missing:
            raise ValueError(f"pair legs not in symbols: {', '.join(missing)}")
        if self.kind is UniverseKind.STOCK and self.selection_date is None:
            raise ValueError("a stock universe needs a selection_date (survivorship bias)")
        return self


class Universe(UniverseSpec):
    """One immutable version of a universe."""

    version: int = Field(ge=1)
    created: dt.date
    source: UniverseSource = UniverseSource.BUILTIN

    @property
    def survivorship_warning(self) -> str | None:
        """Shown in the UI for any universe holding individual stocks."""
        return SURVIVORSHIP_WARNING if self.kind is not UniverseKind.ETF else None

    def same_content(self, spec: UniverseSpec) -> bool:
        return (
            self.symbols == spec.symbols
            and self.pairs == spec.pairs
            and self.kind == spec.kind
            and self.selection_date == spec.selection_date
        )


class UniverseExistsError(ValueError):
    pass


class UniverseRegistry:
    """Loads built-in and user universes and writes new user versions."""

    def __init__(self, builtin_dir: Path, user_dir: Path) -> None:
        self.builtin_dir = builtin_dir
        self.user_dir = user_dir

    def _load_dir(self, directory: Path, source: UniverseSource) -> list[Universe]:
        if not directory.is_dir():
            return []
        out: list[Universe] = []
        for path in sorted(directory.iterdir()):
            match = _FILE_RE.fullmatch(path.name)
            if not match:
                continue
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            universe = Universe.model_validate({**raw, "source": source.value})
            if universe.name != match["name"] or universe.version != int(match["version"]):
                raise ValueError(f"{path.name}: name/version do not match the file content")
            out.append(universe)
        return out

    def all_versions(self) -> list[Universe]:
        found: dict[tuple[str, int], Universe] = {}
        for universe in self._load_dir(self.builtin_dir, UniverseSource.BUILTIN) + self._load_dir(
            self.user_dir, UniverseSource.USER
        ):
            key = (universe.name, universe.version)
            if key in found:
                raise ValueError(f"universe {universe.name} v{universe.version} defined twice")
            found[key] = universe
        return sorted(found.values(), key=lambda u: (u.name, u.version))

    def latest(self) -> list[Universe]:
        """Latest version of every universe, by name."""
        latest: dict[str, Universe] = {}
        for universe in self.all_versions():
            latest[universe.name] = universe
        return list(latest.values())

    def get(self, name: str, version: int | None = None) -> Universe:
        versions = [u for u in self.all_versions() if u.name == name]
        if version is not None:
            versions = [u for u in versions if u.version == version]
        if not versions:
            suffix = f" v{version}" if version is not None else ""
            raise KeyError(f"unknown universe {name}{suffix}")
        return versions[-1]

    def create_version(self, spec: UniverseSpec, today: dt.date) -> Universe:
        """Write ``spec`` as the next version of its universe (v1 if new).

        Identical content is refused, so versions only exist when something changed.
        """
        existing = [u for u in self.all_versions() if u.name == spec.name]
        if existing and existing[-1].same_content(spec):
            raise UniverseExistsError(
                f"{spec.name} v{existing[-1].version} already has exactly these symbols"
            )
        version = existing[-1].version + 1 if existing else 1
        universe = Universe(
            **spec.model_dump(), version=version, created=today, source=UniverseSource.USER
        )
        payload = universe.model_dump(mode="json", exclude={"source"})
        payload["pairs"] = [list(p) for p in universe.pairs]
        path = self.user_dir / f"{universe.name}.v{universe.version}.yaml"
        if path.exists():
            raise UniverseExistsError(f"{path.name} already exists")
        atomic_write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), path)
        return universe
