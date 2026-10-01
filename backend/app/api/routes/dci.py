"""DCI endpoints (Phase 19). Read-only, and never a call to Grafana.

``GET /dci/topology``
    The current accepted inventory: the sites, and only the site pairs that
    have at least one real circuit, each with its backend-computed health.
``GET /dci/pairs/{pair_id}``
    One pair: every circuit, grouped by family, with its effective state,
    freshness and last observed change.
``GET /dci/history``
    A bounded range of status history and derived outages, on the shared
    ``{from,to,timezone}`` contract. Optional ``pair`` narrows it to one pair.

The first two describe *now*; the third describes a range. The browser never
holds a Grafana credential and never names a Grafana query - the server reads
Grafana on its own schedule and these endpoints serve what it published.

**One response, one snapshot.** Each response is built from several queries -
the publication marker, the sites, the circuits and their latest samples - and a
publication can commit between any two of them. Each handler therefore reads
through `SnapshotSessionDep`, a read-only REPEATABLE READ transaction, so the
sites, the pairs and `published_run_id` in one response always describe the
same accepted publication.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status

from app.api.deps import SettingsDep, SnapshotSessionDep
from app.core.config import Settings
from app.schemas.dci import HistoryResponse, PairDetailResponse, TopologyResponse
from app.schemas.time_range import TimeRangeDep
from app.services.dci import read
from app.services.dci.config import DciConfigurationError, DciSourceConfig

router = APIRouter(prefix="/dci")

_PAIR_ID = re.compile(r"^[0-9a-f]{16}$")

PairIdParam = Annotated[str, Path(max_length=64, description="Pair id from the topology")]


def _configured(settings: Settings) -> bool:
    try:
        DciSourceConfig.from_settings(settings)
    except DciConfigurationError:
        return False
    return True


def _known_pair(pair_id: str) -> str:
    # Malformed and unknown get the same 404.
    if not _PAIR_ID.match(pair_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pair not found")
    return pair_id


@router.get("/topology", response_model=TopologyResponse)
def get_topology(session: SnapshotSessionDep, settings: SettingsDep) -> TopologyResponse:
    result = read.topology(
        session,
        now=datetime.now(UTC),
        freshness_seconds=settings.dci_freshness_seconds,
        expected_site_count=settings.dci_expected_site_count,
        configured=_configured(settings),
    )
    return TopologyResponse.model_validate(result)


@router.get("/pairs/{pair_id}", response_model=PairDetailResponse)
def get_pair(
    pair_id: PairIdParam, session: SnapshotSessionDep, settings: SettingsDep
) -> PairDetailResponse:
    try:
        result = read.pair_detail(
            session,
            _known_pair(pair_id),
            now=datetime.now(UTC),
            freshness_seconds=settings.dci_freshness_seconds,
            expected_site_count=settings.dci_expected_site_count,
            configured=_configured(settings),
        )
    except read.PairNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Pair not found"
        ) from None
    return PairDetailResponse.model_validate(result)


@router.get("/history", response_model=HistoryResponse)
def get_history(
    time_range: TimeRangeDep,
    session: SnapshotSessionDep,
    settings: SettingsDep,
    pair: Annotated[str | None, Query(max_length=64, description="Limit to one pair")] = None,
) -> HistoryResponse:
    try:
        result = read.history(
            session,
            time_range,
            pair=_known_pair(pair) if pair is not None else None,
            freshness_seconds=settings.dci_freshness_seconds,
        )
    except read.HistoryRangeTooLong as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None
    except read.PairNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Pair not found"
        ) from None
    return HistoryResponse.model_validate(result)


__all__ = ["router"]
