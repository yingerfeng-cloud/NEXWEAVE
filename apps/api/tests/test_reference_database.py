"""Synthetic PostgreSQL fixtures for failure audit and scoped published knowledge.

These are not real CSV ingestion, expert approval or LLM acceptance evidence.
"""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_r1_review_database import system  # noqa: F401 - shared migrated PostgreSQL fixture

from nexweave_api.errors import ApiProblem
from nexweave_api.forecast_repository import ForecastRepository
from nexweave_api.reference_execution import ReferenceActivities
from nexweave_api.reference_repository import ReferenceRepository
from nexweave_contracts.reference import CheckWrite
from nexweave_domain import new_uuid7

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def repository(s, storage=None):
    return ReferenceRepository(ForecastRepository(s.database, s.repo, s.database.settings), storage)


async def put_parsed_csv(s, document, source_id, filename, raw, object_version_id=None):
    checksum = "sha256:" + hashlib.sha256(raw).hexdigest()
    object_key = f"raw/v1/reference-regression/{source_id}"
    upload = await s.put(
        "source_upload_sessions",
        source_document_id=document,
        source_version_id=source_id,
        filename=filename,
        content_type="text/csv",
        expected_size=len(raw),
        expected_checksum=checksum,
        object_key=object_key,
        display_name=filename,
        classification="INTERNAL",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    await s.put(
        "source_versions",
        id=source_id,
        source_document_id=document,
        upload_session_id=upload,
        filename=filename,
        content_type="text/csv",
        size=len(raw),
        checksum=checksum,
        object_key=object_key,
        object_version_id=object_version_id,
        status="PARSED",
        classification="INTERNAL",
    )
    parse = await s.put(
        "parse_jobs",
        source_version_id=source_id,
        workflow_id=f"parse-reference-{source_id}",
        parser_id="csv",
        parser_version="1",
        config_checksum=checksum,
        document_model_version="1",
        locator_version="1",
        correlation_id=new_uuid7(),
        requested_by_actor_type="USER",
        status="SUCCEEDED",
        malware_scan_status="CLEAN",
    )
    async with s.database.engine.begin() as connection:
        await connection.execute(
            text("UPDATE source_versions SET active_parse_job_id=:job WHERE id=:source"),
            {"job": parse, "source": source_id},
        )
    return object_key


async def run_fixture(s, status="SUCCEEDED"):
    return await s.put(
        "reference_runs",
        status=status,
        input={
            "datasets": [],
            "config": {"knowledge_scope": "synthetic.reference.scope"},
            "actor": {
                "id": str(s.admin.actor_id),
                "tenant_id": str(s.admin.tenant_id),
                "subject": s.admin.subject,
                "type": s.admin.actor_type.value,
            },
            "trace_id": "synthetic-failure-audit",
        },
    )


async def test_failed_transition_is_audited_once_and_never_overwrites_cancel(system):  # noqa: F811
    s = system
    activity = ReferenceActivities(repository(s))
    queued = await run_fixture(s, "QUEUED")
    cancelled = await run_fixture(s, "CANCELLED")
    for ident in [queued, queued, cancelled]:
        await activity.fail({"run_id": str(ident), "error_code": "SYNTHETIC_FAILURE"})
    async with s.database.engine.connect() as c:
        assert (
            await c.scalar(text("SELECT status FROM reference_runs WHERE id=:id"), {"id": queued})
            == "FAILED"
        )
        assert (
            await c.scalar(
                text("SELECT status FROM reference_runs WHERE id=:id"), {"id": cancelled}
            )
            == "CANCELLED"
        )
        assert (
            await c.scalar(
                text(
                    "SELECT count(*) FROM audit_logs WHERE space_id=:space "
                    "AND action='reference.run.failed'"
                ),
                {"space": s.space},
            )
            == 1
        )


@pytest.mark.parametrize(
    "system", [{}, {"scenario_keys": ["synthetic.reference.scope"]}], indirect=True
)
async def test_knowledge_requires_frozen_explicit_scope_and_current_visibility(system):  # noqa: F811
    s = system
    repo = repository(s)
    run = await run_fixture(s)
    low = await s.user(["consumer", "knowledge_engineer"], member_clearance="INTERNAL")

    async def query():
        return await repo.knowledge(low, s.space, run, s.release, "temperature", "test")

    result = await query()
    if not s.claim_scope:
        assert result["status"] == "NO_APPLICABLE_KNOWLEDGE"
        return
    assert result["status"] == "CITED_CONTEXT"
    assert [i["claim_id"] for i in result["items"]] == [str(s.objects[0]["claim"])]
    assert all("secret" not in i["statement"] for i in result["items"])
    async with s.database.engine.begin() as c:
        await c.execute(
            text("UPDATE source_documents SET status='ARCHIVED' WHERE id=:id"),
            {"id": s.objects[0]["doc"]},
        )
    assert (await query())["status"] == "NO_APPLICABLE_KNOWLEDGE"


async def test_check_v7_creation_and_legacy_update_keep_audit_references(system):  # noqa: F811
    s = system
    repo = repository(s)
    observation = "synthetic-record:1"
    run = await s.put(
        "reference_runs",
        status="SUCCEEDED",
        input={
            "datasets": [],
            "config": {"categories": ["暂无法判断"], "checksum": "synthetic-config"},
        },
        results=[{"observation_id": observation}],
    )
    body = CheckWrite(
        run_id=run,
        observation_ids=[observation],
        expected_version=0,
        category="暂无法判断",
        basis="Synthetic compatibility regression; no expert assessment",
        status="DRAFT",
    )
    with pytest.raises(ApiProblem) as rejected:
        await repo.save_check(s.admin, s.space, uuid4(), body, "new-v4", "test")
    assert rejected.value.code == "CHECK_ID_INVALID"
    fresh = new_uuid7()
    saved = await repo.save_check(s.admin, s.space, fresh, body, "new-v7", "test")
    assert saved["id"] == str(fresh) and saved["version"] == 1

    legacy = uuid4()
    await s.put("reference_checks", id=legacy, run_id=run, version=1, status="DRAFT")
    await s.put(
        "reference_check_versions", check_id=legacy, version=1, body=body.model_dump(mode="json")
    )
    updated = await repo.save_check(
        s.admin,
        s.space,
        legacy,
        body.model_copy(update={"expected_version": 1}),
        "old-v4",
        "test",
    )
    assert updated["id"] == str(legacy) and updated["version"] == 2
    response = await s.client.get("/api/v1/audit-logs?limit=100", headers=s.headers(s.admin))
    assert response.status_code == 200, response.text
    assert any(item["resource_id"] == str(legacy) for item in response.json()["items"])


async def test_check_update_cannot_rebind_persisted_run_or_selection(system):  # noqa: F811
    s = system
    a, b, c = "synthetic-record:1", "synthetic-record:2", "synthetic-record:3"

    async def make_run():
        return await s.put(
            "reference_runs",
            status="SUCCEEDED",
            input={
                "datasets": [],
                "config": {"categories": ["暂无法判断"], "checksum": "synthetic-config"},
            },
            results=[{"observation_id": item} for item in [a, b, c]],
        )

    run, other_run = await make_run(), await make_run()
    path = f"/api/v1/spaces/{s.space}/reference-checks/checks/{new_uuid7()}"
    body = {
        "run_id": str(run),
        "observation_ids": [a, b],
        "expected_version": 0,
        "category": "暂无法判断",
        "basis": "Only for selected synthetic rows A and B",
        "status": "DRAFT",
    }
    saved = await s.client.put(path, json=body, headers=s.headers(s.admin))
    assert saved.status_code == 200, saved.text
    for change, code in [
        ({"observation_ids": [b, c]}, "CHECK_SCOPE_CONFLICT"),
        ({"observation_ids": [a, b, c]}, "CHECK_SCOPE_CONFLICT"),
        ({"observation_ids": [b]}, "CHECK_SCOPE_CONFLICT"),
        ({"run_id": str(other_run)}, "VERSION_CONFLICT"),
    ]:
        rejected = await s.client.put(
            path, json={**body, "expected_version": 1, **change}, headers=s.headers(s.admin)
        )
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["code"] == code
    current = await s.client.get(path, headers=s.headers(s.admin))
    assert current.json() == saved.json()
    reordered = await s.client.put(
        path,
        json={**body, "observation_ids": [b, a], "expected_version": 1, "status": "SUBMITTED"},
        headers=s.headers(s.admin),
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["version"] == 2
    history = await s.client.get(path, params={"version": 1}, headers=s.headers(s.admin))
    assert history.json() == saved.json()


async def test_source_row_reads_only_the_frozen_authorized_csv_version(system):  # noqa: F811
    s = system
    raw = b"AT,TAT\r\n10,530.00\r\n22,549.350\r\n"
    decoy = b"AT,TAT\n11,999\n22,999\n"
    document = await s.put(
        "source_documents", display_name="Synthetic reference", classification="INTERNAL"
    )
    source, newer = new_uuid7(), new_uuid7()
    key = await put_parsed_csv(s, document, source, "synthetic.csv", raw, "frozen-object")
    newer_key = await put_parsed_csv(s, document, newer, "synthetic.csv", decoy)

    reads = []

    class FixtureStorage:
        async def get(self, *, key, version_id):
            reads.append((key, version_id))
            return objects[key]

    objects = {key: raw, newer_key: decoy}
    s.app.state.reference_repository = repository(s, FixtureStorage())
    dataset = {
        "id": str(new_uuid7()),
        "source_version_id": str(source),
        "filename": "synthetic.csv",
        "sha256": hashlib.sha256(raw).hexdigest(),
        # The inconsistent third row is an explicit missing-source regression fixture.
        "row_count": 3,
    }
    run = await s.put("reference_runs", status="SUCCEEDED", input={"datasets": [dataset]})
    prefix = f"/api/v1/spaces/{s.space}/reference-checks/runs/{run}/observations/{dataset['id']}"
    path = f"{prefix}:2/source-row"
    visible = await s.client.get(path, headers=s.headers(s.admin))
    assert visible.json() == {
        "observation_id": f"{dataset['id']}:2",
        "source_version_id": str(source),
        "filename": "synthetic.csv",
        "sha256": dataset["sha256"],
        "row_index": 2,
        "columns": ["AT", "TAT"],
        "cells": ["22", "549.350"],
    }
    missing = await s.client.get(f"{prefix}:3/source-row", headers=s.headers(s.admin))
    assert missing.status_code == 404
    assert missing.json()["code"] == "REFERENCE_SOURCE_ROW_NOT_FOUND"
    assert reads == [(key, "frozen-object")] * 2

    objects[key] = decoy
    changed = await s.client.get(path, headers=s.headers(s.admin))
    assert changed.status_code == 409
    assert changed.json()["code"] == "REFERENCE_SOURCE_MISMATCH"

    low = await s.user(["consumer"], member_clearance="PUBLIC")
    denied = await s.client.get(path, headers=s.headers(low))
    assert denied.status_code == 403
    assert len(reads) == 3
    async with s.database.engine.connect() as connection:
        audit = await connection.scalar(
            text(
                "SELECT metadata FROM audit_logs WHERE space_id=:space AND resource_id=:source "
                "AND action='reference.source-row.viewed'"
            ),
            {"space": s.space, "source": source},
        )
    assert audit == {"run_id": str(run), "row_index": 2}
