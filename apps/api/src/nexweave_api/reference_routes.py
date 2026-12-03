"""Space-scoped public reference/check API; no trusted client-supplied results."""

from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request

from nexweave_api.m1_routes import IdempotencyKey, PrincipalDependency, _trace_id
from nexweave_api.reference_repository import ReferenceRepository, scenario
from nexweave_contracts.reference import (
    CheckWrite,
    DatasetImport,
    ReferenceCreate,
    ReferenceKnowledge,
    ReferenceSourceRow,
)

router = APIRouter(prefix="/api/v1/spaces/{space_id}/reference-checks", tags=["reference-checks"])


def repo(request: Request) -> ReferenceRepository:
    return cast(ReferenceRepository, request.app.state.reference_repository)


@router.get("/config")
async def config(
    request: Request, space_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    await repo(request).authorize(principal, space_id)
    return scenario()


@router.get("/datasets")
async def datasets(
    request: Request, space_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    return {"items": await repo(request).datasets(principal, space_id)}


@router.post("/datasets", status_code=201)
async def import_dataset(
    request: Request,
    space_id: UUID,
    principal: PrincipalDependency,
    body: DatasetImport,
    idempotency_key: IdempotencyKey,
) -> dict[str, Any]:
    return await repo(request).import_dataset(
        principal, space_id, body.source_version_id, idempotency_key, _trace_id(request)
    )


@router.get("/datasets/{dataset_id}")
async def dataset(
    request: Request, space_id: UUID, dataset_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    return await repo(request).dataset(principal, space_id, dataset_id)


@router.get("/datasets/{dataset_id}/export")
async def dataset_export(
    request: Request, space_id: UUID, dataset_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    await repo(request).authorize(principal, space_id, "source.download")
    return await repo(request).dataset(principal, space_id, dataset_id, rows=True)


@router.get("/runs")
async def runs(request: Request, space_id: UUID, principal: PrincipalDependency) -> dict[str, Any]:
    return {"items": await repo(request).runs(principal, space_id)}


@router.post("/runs", status_code=202)
async def create_run(
    request: Request,
    space_id: UUID,
    principal: PrincipalDependency,
    body: ReferenceCreate,
    idempotency_key: IdempotencyKey,
) -> dict[str, Any]:
    return await repo(request).create_run(
        principal, space_id, body.dataset_ids, idempotency_key, _trace_id(request)
    )


@router.get("/runs/{run_id}")
async def run(
    request: Request, space_id: UUID, run_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    return await repo(request).run(principal, space_id, run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel(
    request: Request,
    space_id: UUID,
    run_id: UUID,
    principal: PrincipalDependency,
    idempotency_key: IdempotencyKey,
) -> dict[str, Any]:
    return await repo(request).cancel(
        principal, space_id, run_id, idempotency_key, _trace_id(request)
    )


@router.post("/runs/{run_id}/retry", status_code=202)
async def retry(
    request: Request,
    space_id: UUID,
    run_id: UUID,
    principal: PrincipalDependency,
    idempotency_key: IdempotencyKey,
) -> dict[str, Any]:
    return await repo(request).create_run(
        principal, space_id, [], idempotency_key, _trace_id(request), retry=run_id
    )


@router.get("/runs/{run_id}/observations")
async def observations(
    request: Request,
    space_id: UUID,
    run_id: UUID,
    principal: PrincipalDependency,
    year: int | None = None,
    status: str | None = None,
    direction: str | None = None,
    field: str | None = None,
    minimum: float | None = None,
    maximum: float | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
) -> dict[str, Any]:
    return await repo(request).observations(
        principal, space_id, run_id, year, status, direction, field, minimum, maximum, offset, limit
    )


@router.get("/runs/{run_id}/observations/{observation_id}")
async def detail(
    request: Request,
    space_id: UUID,
    run_id: UUID,
    observation_id: str,
    principal: PrincipalDependency,
) -> dict[str, Any]:
    return await repo(request).detail(principal, space_id, run_id, observation_id)


@router.get("/runs/{run_id}/observations/{observation_id}/source-row")
async def source_row(
    request: Request,
    space_id: UUID,
    run_id: UUID,
    observation_id: str,
    principal: PrincipalDependency,
) -> ReferenceSourceRow:
    return await repo(request).source_row(
        principal, space_id, run_id, observation_id, _trace_id(request)
    )


@router.post("/runs/{run_id}/knowledge")
async def knowledge(
    request: Request,
    space_id: UUID,
    run_id: UUID,
    principal: PrincipalDependency,
    body: ReferenceKnowledge,
) -> dict[str, Any]:
    return await repo(request).knowledge(
        principal, space_id, run_id, body.release_id, body.question, _trace_id(request)
    )


@router.get("/checks")
async def checks(
    request: Request, space_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    return {"items": await repo(request).checks(principal, space_id)}


@router.put("/checks/{check_id}")
async def save_check(
    request: Request,
    space_id: UUID,
    check_id: UUID,
    principal: PrincipalDependency,
    body: CheckWrite,
    idempotency_key: IdempotencyKey,
) -> dict[str, Any]:
    return await repo(request).save_check(
        principal, space_id, check_id, body, idempotency_key, _trace_id(request)
    )


@router.get("/checks/{check_id}")
async def check(
    request: Request,
    space_id: UUID,
    check_id: UUID,
    principal: PrincipalDependency,
    version: int | None = Query(None, ge=1),
) -> dict[str, Any]:
    return await repo(request).check(principal, space_id, check_id, version)


@router.get("/checks/{check_id}/export")
async def export_check(
    request: Request, space_id: UUID, check_id: UUID, principal: PrincipalDependency
) -> dict[str, Any]:
    await repo(request).authorize(principal, space_id, "source.download")
    return await repo(request).check(principal, space_id, check_id)
