"""Synthetic PostgreSQL fixtures for failure audit and scoped published knowledge.

These are not real CSV ingestion, expert approval or LLM acceptance evidence.
"""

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


def repository(s):
    return ReferenceRepository(ForecastRepository(s.database, s.repo, s.database.settings), None)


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
    await s.put("reference_check_versions", check_id=legacy, version=1, body={"legacy": True})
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
