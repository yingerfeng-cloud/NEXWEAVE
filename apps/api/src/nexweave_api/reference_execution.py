"""I/O and cancellable CPU work live in activities, never in Workflow definitions."""

# ruff: noqa: E501 - adapter SQL kept readable
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from temporalio import activity

from nexweave_api.reference_repository import ReferenceRepository
from nexweave_domain import DataClassification, Principal
from nexweave_domain.access import ActorType
from nexweave_domain.reference import Reference, evaluate

LOGGER = logging.getLogger(__name__)


class ReferenceActivities:
    def __init__(self, repo: ReferenceRepository):
        self.repo = repo

    async def raw(self, ident: UUID) -> dict[str, Any]:
        async with self.repo.database.engine.connect() as c:
            row = (
                (await c.execute(text("SELECT * FROM reference_runs WHERE id=:id"), {"id": ident}))
                .mappings()
                .one()
            )
        return dict(row)

    def actor(self, run: dict[str, Any]) -> Principal:
        actor = run["input"]["actor"]
        return Principal(
            actor_type=ActorType(actor["type"]),
            actor_id=UUID(actor["id"]),
            tenant_id=UUID(actor["tenant_id"]),
            subject=actor["subject"],
            audience=("nexweave-api",),
            tenant_roles=frozenset(),
            clearance=DataClassification.PUBLIC,
            token_id="reference-activity",  # noqa: S106 - audit context, not a credential
        )

    async def principal(self, run: dict[str, Any]) -> Principal:
        return await self.repo.platform.resolve_principal(self.actor(run))

    @activity.defn(name="nexweave.reference.execute")
    async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        ident = UUID(payload["run_id"])
        run = await self.raw(ident)
        if run["status"] in {"SUCCEEDED", "CANCELLED", "FAILED"}:
            return {"status": run["status"]}
        p = await self.principal(run)
        space = run["space_id"]
        await self.repo.authorize(p, space, "compile.create")
        rows = []
        for d in run["input"]["datasets"]:
            data = await self.repo.dataset(p, space, UUID(d["id"]), rows=True)
            rows.extend(data["observations"])
        async with self.repo.database.engine.begin() as c:
            await c.execute(
                text(
                    "UPDATE reference_runs SET status='RUNNING',delivery_error=NULL WHERE id=:id AND status='QUEUED'"
                ),
                {"id": ident},
            )
        stop = threading.Event()

        def checkpoint() -> None:
            if stop.is_set():
                raise InterruptedError("reference cancelled")

        def compute() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            started = time.monotonic()
            ref = Reference(rows, run["input"]["config"], checkpoint)
            # This digest and timestamp are fixed before any holdout query is evaluated.
            frozen = json.dumps(ref.manifest, sort_keys=True, allow_nan=False)
            manifest = {
                "reference": ref.manifest,
                "reference_sha256": hashlib.sha256(frozen.encode()).hexdigest(),
                "frozen_at": datetime.now(UTC).isoformat(),
                "build_seconds": time.monotonic() - started,
                "source_files": [
                    {k: d[k] for k in ["filename", "sha256", "source_year", "row_count"]}
                    for d in run["input"]["datasets"]
                ],
                "config_checksum": run["input"]["config"]["checksum"],
            }
            results = []
            query_start = time.monotonic()
            for i, row in enumerate(rows):
                if i % 32 == 0:
                    checkpoint()
                results.append(ref.query(row))
            manifest.update(
                query_seconds=time.monotonic() - query_start, evaluation=evaluate(rows, results)
            )
            return manifest, results

        task = asyncio.create_task(asyncio.to_thread(compute))
        try:
            while not task.done():
                activity.heartbeat({"run_id": str(ident)})
                current = await self.raw(ident)
                if current["status"] == "CANCELLED":
                    stop.set()
                    try:
                        await task
                    except InterruptedError:
                        pass
                    return {"status": "CANCELLED"}
                await asyncio.sleep(0.5)
            manifest, results = await task
            p = await self.principal(run)
            await self.repo.authorize(p, space, "compile.create")
            await self.repo.run(p, space, ident)
            async with self.repo.database.engine.begin() as c:
                status = await c.scalar(
                    text("SELECT status FROM reference_runs WHERE id=:id FOR UPDATE"), {"id": ident}
                )
                if status in {"CANCELLED", "SUCCEEDED", "FAILED"}:
                    return {"status": status}
                await c.execute(
                    text(
                        "UPDATE reference_runs SET status='SUCCEEDED',manifest=CAST(:manifest AS jsonb),results=CAST(:results AS jsonb),finished_at=now(),error_code=NULL WHERE id=:id"
                    ),
                    {
                        "id": ident,
                        "manifest": json.dumps(manifest, allow_nan=False),
                        "results": json.dumps(results, allow_nan=False),
                    },
                )
                await self.repo.audit(
                    c,
                    p,
                    space,
                    "reference.run.completed",
                    ident,
                    run["input"]["trace_id"],
                    {"reference_sha256": manifest["reference_sha256"]},
                )
            return {"status": "SUCCEEDED"}
        finally:
            stop.set()
            if not task.done():
                try:
                    await asyncio.shield(task)
                except (InterruptedError, asyncio.CancelledError):
                    pass

    @activity.defn(name="nexweave.reference.fail")
    async def fail(self, payload: dict[str, Any]) -> None:
        ident = UUID(payload["run_id"])
        run = await self.raw(ident)
        code = payload.get("error_code", "REFERENCE_EXECUTION_FAILED")
        async with self.repo.database.engine.begin() as c:
            changed = await c.scalar(
                text(
                    "UPDATE reference_runs SET status='FAILED',error_code=:code,finished_at=now() WHERE id=:id AND status IN ('QUEUED','RUNNING') RETURNING id"
                ),
                {"id": ident, "code": code},
            )
            if changed:
                # Retain the initiating actor in the audit even if access was revoked.
                await self.repo.audit(
                    c,
                    self.actor(run),
                    run["space_id"],
                    "reference.run.failed",
                    ident,
                    run["input"]["trace_id"],
                    {"error_code": code},
                )


class ReferenceDelivery:
    def __init__(self, repo: ReferenceRepository, gateway: Any):
        self.repo, self.gateway = repo, gateway

    async def cycle(self) -> None:
        async with self.repo.database.engine.begin() as c:
            if not await c.scalar(text("SELECT pg_try_advisory_xact_lock(954101)")):
                return
            rows = (
                (
                    await c.execute(
                        text(
                            "SELECT id,status,cancel_pending FROM reference_runs WHERE status IN ('QUEUED','RUNNING') OR cancel_pending ORDER BY created_at LIMIT 50"
                        )
                    )
                )
                .mappings()
                .all()
            )
            for row in rows:
                ident = row["id"]
                workflow_id = f"reference:{ident}"
                try:
                    async with asyncio.timeout(5):
                        status = await self.gateway.forecast_status(workflow_id)
                        if row["cancel_pending"]:
                            if status == "RUNNING":
                                await self.gateway.cancel(workflow_id=workflow_id)
                            await c.execute(
                                text("UPDATE reference_runs SET cancel_pending=false WHERE id=:id"),
                                {"id": ident},
                            )
                        elif status is None and row["status"] == "QUEUED":
                            await self.gateway.start(
                                workflow_name="nexweave.reference.v1",
                                workflow_id=workflow_id,
                                payload={"run_id": str(ident), "workflow_type": "REFERENCE"},
                            )
                        elif status not in {"RUNNING"}:
                            await c.execute(
                                text(
                                    "UPDATE reference_runs SET status='FAILED',error_code='WORKFLOW_RESULT_UNAVAILABLE',finished_at=now() WHERE id=:id AND status IN ('QUEUED','RUNNING')"
                                ),
                                {"id": ident},
                            )
                        await c.execute(
                            text("UPDATE reference_runs SET delivery_error=NULL WHERE id=:id"),
                            {"id": ident},
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await c.execute(
                        text(
                            "UPDATE reference_runs SET delivery_error='TASK_SERVICE_UNAVAILABLE' WHERE id=:id"
                        ),
                        {"id": ident},
                    )

    async def run(self) -> None:
        while True:
            try:
                await self.cycle()
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.warning("Reference delivery unavailable")
            await asyncio.sleep(3)
