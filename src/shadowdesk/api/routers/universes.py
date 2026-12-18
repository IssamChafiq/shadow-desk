from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, HTTPException, status

from shadowdesk.api.deps import DataServiceDep
from shadowdesk.api.schemas.data import UniverseOut
from shadowdesk.data.universes import Universe, UniverseExistsError, UniverseSpec

router = APIRouter(prefix="/universes", tags=["universes"])


def to_out(universe: Universe, versions: list[int]) -> UniverseOut:
    return UniverseOut(
        name=universe.name,
        version=universe.version,
        versions=versions,
        kind=universe.kind,
        description=universe.description,
        symbols=universe.symbols,
        pairs=universe.pairs,
        selection_date=universe.selection_date,
        created=universe.created,
        source=universe.source,
        notes=universe.notes,
        survivorship_warning=universe.survivorship_warning,
    )


def _versions(service: DataServiceDep, name: str) -> list[int]:
    return [u.version for u in service.universes.all_versions() if u.name == name]


@router.get("", operation_id="listUniverses")
def list_universes(service: DataServiceDep) -> list[UniverseOut]:
    """Latest version of every universe (built-in and user-created)."""
    return [to_out(u, _versions(service, u.name)) for u in service.universes.latest()]


@router.get("/{name}", operation_id="getUniverse")
def get_universe(service: DataServiceDep, name: str, version: int | None = None) -> UniverseOut:
    try:
        universe = service.universes.get(name, version)
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc.args[0])) from exc
    return to_out(universe, _versions(service, name))


@router.post("", operation_id="createUniverse", status_code=status.HTTP_201_CREATED)
def create_universe(service: DataServiceDep, spec: UniverseSpec) -> UniverseOut:
    """Create a universe, or the next version of an existing one (versions are immutable)."""
    try:
        universe = service.universes.create_version(spec, today=dt.datetime.now(dt.UTC).date())
    except UniverseExistsError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_out(universe, _versions(service, universe.name))
