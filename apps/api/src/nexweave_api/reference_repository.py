"""Scoped observation/check persistence, composed with existing platform services."""

# ruff: noqa: E501 - adapter SQL kept readable
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from nexweave_api.binding_service import BindingService
from nexweave_api.errors import ApiProblem
from nexweave_api.forecast_knowledge import ForecastKnowledgeService
from nexweave_api.forecast_repository import ForecastRepository
from nexweave_api.repository import _json_value
from nexweave_contracts.reference import CheckWrite, ReferenceSourceRow
from nexweave_domain import DataClassification, Principal, SemanticRuleViolation, new_uuid7
from nexweave_domain.reference import Reference, csv_source_row, parse_dataset


def scenario() -> dict[str, Any]:
    raw = (
        Path(__file__).resolve().parents[4] / "scenarios/tat-reference-v1/config.json"
    ).read_bytes()
    return {**json.loads(raw), "checksum": hashlib.sha256(raw).hexdigest()}


def problem(code: str, detail: str, status: int = 422) -> ApiProblem:
    return ApiProblem(status, code, "Reference check", detail)


class ReferenceRepository:
    def __init__(self, forecast: ForecastRepository, storage: Any):
        self.base, self.platform, self.database = forecast, forecast.platform, forecast.database
        self.connector = BindingService(forecast, storage)

    async def authorize(self, p: Principal, space: UUID, action: str = "knowledge.read") -> None:
        await self.base.authorize(p, space, action)

    async def source_gate(self, p: Principal, space: UUID, source_id: UUID) -> dict[str, Any]:
        source = await self.platform.get_source_version(principal=p, version_id=source_id)
        if str(source["space_id"]) != str(space):
            raise problem("RESOURCE_NOT_FOUND", "来源不在当前空间", 404)
        await self.platform.authorize_space(
            principal=p,
            space_id=space,
            action="source.read",
            classification=DataClassification(source["classification"]),
            trace_id=uuid4().hex,
        )
        if source["status"] != "PARSED" or await self.platform.is_source_version_invalidated(
            principal=p, version_id=source_id
        ):
            raise problem("SOURCE_VERSION_INVALIDATED", "来源已失效或未完成解析", 409)
        async with self.database.engine.connect() as c:
            valid = await c.scalar(
                text(
                    "SELECT sd.status<>'ARCHIVED' AND pj.malware_scan_status='CLEAN' FROM source_versions sv JOIN source_documents sd ON sd.id=sv.source_document_id JOIN parse_jobs pj ON pj.id=sv.active_parse_job_id WHERE sv.id=:id"
                ),
                {"id": source_id},
            )
            classification = await c.scalar(
                text(
                    "SELECT sd.classification FROM source_documents sd JOIN source_versions sv ON sv.source_document_id=sd.id WHERE sv.id=:id"
                ),
                {"id": source_id},
            )
        if classification:
            await self.platform.authorize_space(
                principal=p,
                space_id=space,
                action="source.read",
                classification=DataClassification(classification),
                trace_id=uuid4().hex,
            )
        if not valid:
            raise problem("SOURCE_VERSION_INVALIDATED", "来源归档或安全扫描未通过", 409)
        return source

    async def audit(
        self,
        c: Any,
        p: Principal,
        space: UUID,
        action: str,
        ident: UUID,
        trace: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await self.platform._insert_audit(
            c,
            principal=p,
            space_id=space,
            action=action,
            resource_type="ReferenceCheck",
            resource_id=ident,
            trace_id=trace,
            outcome="SUCCEEDED",
            metadata=metadata or {},
        )
        await self.platform._insert_outbox(
            c,
            principal=p,
            space_id=space,
            event_type=action,
            aggregate_type="ReferenceCheck",
            aggregate_id=ident,
            aggregate_version=(metadata or {}).get("version", 1),
            trace_id=trace,
            payload=metadata or {},
        )

    async def import_dataset(
        self, p: Principal, space: UUID, source_id: UUID, key: str, trace: str
    ) -> dict[str, Any]:
        await self.authorize(p, space, "source.upload")
        source, raw = await self.connector.source_bytes(p, space, source_id)
        config = scenario()
        try:
            parsed = await asyncio.to_thread(parse_dataset, raw, source["filename"], config)
        except ValueError as exc:
            raise problem("DATASET_INVALID", str(exc)) from exc
        ident = new_uuid7()
        observations = [
            {**r, "id": f"{ident}:{r['row_index']}", "dataset_id": str(ident)}
            for r in parsed.pop("rows")
        ]
        body = {
            **parsed,
            "id": str(ident),
            "space_id": str(space),
            "version": 1,
            "source_version_id": str(source_id),
            "import_batch_id": source.get("import_batch_id"),
            "source": config["source"],
            "fields": config["fields"],
            "config_checksum": config["checksum"],
            "created_by": str(p.actor_id),
            "created_at": datetime.now(UTC).isoformat(),
        }

        async def mutation(c: Any) -> dict[str, Any]:
            # Serialize hash identity as well as request identity, including concurrent uploads.
            await c.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": f"{space}:{parsed['sha256']}"},
            )
            existing = await c.scalar(
                text(
                    "SELECT body FROM reference_datasets WHERE tenant_id=:tenant AND space_id=:space AND scenario_key=:scenario AND sha256=:hash"
                ),
                {
                    "tenant": p.tenant_id,
                    "space": space,
                    "scenario": config["key"],
                    "hash": parsed["sha256"],
                },
            )
            if existing:
                await self.source_gate(p, space, UUID(existing["source_version_id"]))
                return dict(existing)
            await self.source_gate(p, space, source_id)
            await c.execute(
                text(
                    "INSERT INTO reference_datasets(id,tenant_id,space_id,source_version_id,scenario_key,sha256,body,observations,created_by) VALUES(:id,:tenant,:space,:source,:scenario,:hash,CAST(:body AS jsonb),CAST(:rows AS jsonb),:actor)"
                ),
                {
                    "id": ident,
                    "tenant": p.tenant_id,
                    "space": space,
                    "source": source_id,
                    "scenario": config["key"],
                    "hash": parsed["sha256"],
                    "body": json.dumps(body),
                    "rows": json.dumps(observations),
                    "actor": p.actor_id,
                },
            )
            await self.audit(
                c,
                p,
                space,
                "reference.dataset.imported",
                ident,
                trace,
                {"sha256": parsed["sha256"], "row_count": len(observations)},
            )
            return body

        value = await self.platform._idempotent(
            principal=p,
            operation=f"reference.import:{space}",
            key=key,
            request={"source_id": str(source_id)},
            mutation=mutation,
        )
        await self.source_gate(p, space, UUID(value["source_version_id"]))
        return value

    async def datasets(self, p: Principal, space: UUID) -> list[dict[str, Any]]:
        await self.authorize(p, space)
        async with self.database.engine.connect() as c:
            rows = (
                (
                    await c.execute(
                        text(
                            "SELECT body FROM reference_datasets WHERE tenant_id=:tenant AND space_id=:space ORDER BY created_at"
                        ),
                        {"tenant": p.tenant_id, "space": space},
                    )
                )
                .scalars()
                .all()
            )
        visible = []
        for body in rows:
            try:
                await self.source_gate(p, space, UUID(body["source_version_id"]))
                visible.append(body)
            except ApiProblem as exc:
                if exc.status not in {403, 404, 409}:
                    raise
        return visible

    async def dataset(
        self, p: Principal, space: UUID, ident: UUID, *, rows: bool = False
    ) -> dict[str, Any]:
        await self.authorize(p, space)
        async with self.database.engine.connect() as c:
            row = (
                (
                    await c.execute(
                        text(
                            "SELECT body, observations FROM reference_datasets WHERE id=:id AND tenant_id=:tenant AND space_id=:space"
                        ),
                        {"id": ident, "tenant": p.tenant_id, "space": space},
                    )
                )
                .mappings()
                .first()
            )
        if not row:
            raise problem("RESOURCE_NOT_FOUND", "数据集不可用", 404)
        await self.source_gate(p, space, UUID(row["body"]["source_version_id"]))
        return {**row["body"], **({"observations": row["observations"]} if rows else {})}

    async def run(
        self, p: Principal, space: UUID, ident: UUID, *, results: bool = False
    ) -> dict[str, Any]:
        await self.authorize(p, space)
        async with self.database.engine.connect() as c:
            cols = (
                "*"
                if results
                else "id,tenant_id,space_id,status,input,manifest,error_code,delivery_error,created_by,created_at,finished_at,retry_of"
            )
            row = (
                (
                    await c.execute(
                        text(
                            f"SELECT {cols} FROM reference_runs WHERE id=:id AND tenant_id=:tenant AND space_id=:space"  # noqa: S608 - static projection only
                        ),
                        {"id": ident, "tenant": p.tenant_id, "space": space},
                    )
                )
                .mappings()
                .first()
            )
        if not row:
            raise problem("RESOURCE_NOT_FOUND", "参考运行不可用", 404)
        for dataset in row["input"]["datasets"]:
            await self.source_gate(p, space, UUID(dataset["source_version_id"]))
        return _json_value(dict(row))

    async def runs(self, p: Principal, space: UUID) -> list[dict[str, Any]]:
        await self.authorize(p, space)
        async with self.database.engine.connect() as c:
            ids = (
                (
                    await c.execute(
                        text(
                            "SELECT id FROM reference_runs WHERE tenant_id=:tenant AND space_id=:space ORDER BY created_at DESC LIMIT 50"
                        ),
                        {"tenant": p.tenant_id, "space": space},
                    )
                )
                .scalars()
                .all()
            )
        items = []
        for ident in ids:
            try:
                items.append(await self.run(p, space, ident))
            except ApiProblem as exc:
                if exc.status not in {403, 404, 409}:
                    raise
        return items

    async def create_run(
        self,
        p: Principal,
        space: UUID,
        ids: list[UUID],
        key: str,
        trace: str,
        retry: UUID | None = None,
    ) -> dict[str, Any]:
        await self.authorize(p, space, "compile.create")
        if retry:
            previous = await self.run(p, space, retry)
            snapshot = previous["input"]
        else:
            datasets = [await self.dataset(p, space, ident) for ident in ids]
            config = scenario()
            years = [d["source_year"] for d in datasets]
            if len(set(years)) != len(years) or not set(
                config["reference_years"] + config["calibration_years"]
            ).issubset(years):
                raise problem(
                    "REFERENCE_INPUT_REQUIRED", "每年度只能选择一个文件，必须包含参考与校准年度"
                )
            snapshot = {"config": config, "datasets": datasets}
        ident = new_uuid7()
        snapshot = {
            **snapshot,
            "actor": {
                "id": str(p.actor_id),
                "tenant_id": str(p.tenant_id),
                "subject": p.subject,
                "type": p.actor_type.value,
            },
            "trace_id": trace,
        }

        async def mutation(c: Any) -> dict[str, Any]:
            await c.execute(
                text(
                    "INSERT INTO reference_runs(id,tenant_id,space_id,status,input,created_by,retry_of) VALUES(:id,:tenant,:space,'QUEUED',CAST(:input AS jsonb),:actor,:retry)"
                ),
                {
                    "id": ident,
                    "tenant": p.tenant_id,
                    "space": space,
                    "input": json.dumps(snapshot),
                    "actor": p.actor_id,
                    "retry": retry,
                },
            )
            await self.audit(c, p, space, "reference.run.accepted", ident, trace)
            return {"id": str(ident)}

        result = await self.platform._idempotent(
            principal=p,
            operation=f"reference.run:{space}",
            key=key,
            request={"datasets": [str(i) for i in ids], "retry": str(retry) if retry else None},
            mutation=mutation,
        )
        return await self.run(p, space, UUID(result["id"]))

    async def cancel(
        self, p: Principal, space: UUID, ident: UUID, key: str, trace: str
    ) -> dict[str, Any]:
        await self.authorize(p, space, "compile.control")
        await self.run(p, space, ident)

        async def mutation(c: Any) -> dict[str, Any]:
            row = await c.scalar(
                text("SELECT status FROM reference_runs WHERE id=:id FOR UPDATE"), {"id": ident}
            )
            if row in {"QUEUED", "RUNNING"}:
                await c.execute(
                    text(
                        "UPDATE reference_runs SET status='CANCELLED',cancel_pending=true,finished_at=now() WHERE id=:id"
                    ),
                    {"id": ident},
                )
                await self.audit(c, p, space, "reference.run.cancelled", ident, trace)
            return {"id": str(ident)}

        await self.platform._idempotent(
            principal=p,
            operation=f"reference.cancel:{ident}",
            key=key,
            request={},
            mutation=mutation,
        )
        return await self.run(p, space, ident)

    async def observations(
        self,
        p: Principal,
        space: UUID,
        run_id: UUID,
        year: int | None,
        status: str | None,
        direction: str | None,
        field: str | None,
        minimum: float | None,
        maximum: float | None,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        run = await self.run(p, space, run_id, results=True)
        if run["status"] != "SUCCEEDED":
            raise problem("REFERENCE_NOT_READY", "计算未完成；失败可重试，取消不会产生结果", 409)
        config = run["input"]["config"]
        if field and field not in [f["key"] for f in config["fields"]]:
            raise problem("FIELD_INVALID", "未知筛选字段")
        result_map = {r["observation_id"]: r for r in run["results"]}
        items = []
        for d in run["input"]["datasets"]:
            if year and d["source_year"] != year:
                continue
            data = await self.dataset(p, space, UUID(d["id"]), rows=True)
            for row in data["observations"]:
                result = result_map[row["id"]]
                if (
                    status
                    and result["support_status"] != status
                    or direction
                    and result["direction"] != direction
                ):
                    continue
                if field:
                    value = row["values"][field]
                    if (
                        value is None
                        or minimum is not None
                        and value < minimum
                        or maximum is not None
                        and value > maximum
                    ):
                        continue
                items.append({**row, "result": result, "source_version_id": d["source_version_id"]})
        return {"items": items[offset : offset + limit], "total": len(items), "offset": offset}

    async def detail(
        self, p: Principal, space: UUID, run_id: UUID, observation_id: str
    ) -> dict[str, Any]:
        run = await self.run(p, space, run_id, results=True)
        if run["status"] != "SUCCEEDED":
            raise problem("REFERENCE_NOT_READY", "参考不可用", 409)
        rows = []
        for d in run["input"]["datasets"]:
            rows.extend((await self.dataset(p, space, UUID(d["id"]), rows=True))["observations"])
        observation = next((r for r in rows if r["id"] == observation_id), None)
        if not observation:
            raise problem("RESOURCE_NOT_FOUND", "记录不在运行输入中", 404)
        ref = await asyncio.to_thread(
            Reference.restore, rows, run["input"]["config"], run["manifest"]["reference"]
        )
        result = await asyncio.to_thread(ref.query, observation, neighbors=True)
        stored = next(r for r in run["results"] if r["observation_id"] == observation_id)
        if {k: v for k, v in result.items() if k != "neighbors"} != stored:
            raise problem("REFERENCE_REPLAY_MISMATCH", "参考复算不一致，禁止展示", 409)
        return {
            "observation": observation,
            "result": result,
            "run_id": str(run_id),
            "manifest": run["manifest"],
            "generation": "模板整理，未调用模型",
            "knowledge_status": "未完成知识检索",
            "checklist": run["input"]["config"]["checklist"],
            "limitations": run["input"]["config"]["limitations"],
        }

    async def source_row(
        self, p: Principal, space: UUID, run_id: UUID, observation_id: str, trace: str
    ) -> ReferenceSourceRow:
        run = await self.run(p, space, run_id)
        if run["status"] != "SUCCEEDED":
            raise problem("REFERENCE_NOT_READY", "参考不可用", 409)

        # Observation IDs are assigned at import using the dataset ID and original data row.
        dataset_id, _, ordinal = observation_id.rpartition(":")
        frozen = next((d for d in run["input"]["datasets"] if d["id"] == dataset_id), None)
        missing = "在此分析版本绑定的原始 CSV 中找不到该数据行。"
        if (
            frozen is None
            or not ordinal.isascii()
            or not ordinal.isdecimal()
            or len(ordinal) > len(str(frozen["row_count"]))
        ):
            raise problem("REFERENCE_SOURCE_ROW_NOT_FOUND", missing, 404)
        row_index = int(ordinal)
        if not 1 <= row_index <= frozen["row_count"] or ordinal != str(row_index):
            raise problem("REFERENCE_SOURCE_ROW_NOT_FOUND", missing, 404)

        source_id = UUID(frozen["source_version_id"])
        mismatch = "原始 CSV 校验值与分析版本不一致，无法定位该数据行。"
        try:
            source, raw = await self.connector.source_bytes(p, space, source_id)
        except SemanticRuleViolation as exc:
            if exc.code != "SOURCE_CHECKSUM_MISMATCH":
                raise
            raise problem("REFERENCE_SOURCE_MISMATCH", mismatch, 409) from exc
        if source["checksum"] != f"sha256:{frozen['sha256']}":
            raise problem("REFERENCE_SOURCE_MISMATCH", mismatch, 409)
        try:
            columns, cells = await asyncio.to_thread(csv_source_row, raw, row_index)
        except ValueError as exc:
            raise problem("REFERENCE_SOURCE_ROW_NOT_FOUND", missing, 404) from exc

        await self.source_gate(p, space, source_id)
        async with self.database.engine.begin() as c:
            await self.platform._insert_audit(
                c,
                principal=p,
                space_id=space,
                action="reference.source-row.viewed",
                resource_type="SourceVersion",
                resource_id=source_id,
                trace_id=trace,
                outcome="SUCCEEDED",
                metadata={"run_id": str(run_id), "row_index": row_index},
            )
        return ReferenceSourceRow(
            observation_id=observation_id,
            source_version_id=source_id,
            filename=frozen["filename"],
            sha256=frozen["sha256"],
            row_index=row_index,
            columns=columns,
            cells=cells,
        )

    async def save_check(
        self, p: Principal, space: UUID, ident: UUID, body: CheckWrite, key: str, trace: str
    ) -> dict[str, Any]:
        await self.authorize(p, space, "review.act")
        run = await self.run(p, space, body.run_id, results=True)
        if run["status"] != "SUCCEEDED":
            raise problem("REFERENCE_NOT_READY", "只能保存已完成运行的核查", 409)
        config = run["input"]["config"]
        ids = set(body.observation_ids)
        if len(ids) != len(body.observation_ids) or not ids.issubset(
            {r["observation_id"] for r in run["results"]}
        ):
            raise problem("OBSERVATION_INVALID", "记录集合不属于该分析版本")
        if body.category not in config["categories"] or not body.basis.strip():
            raise problem(
                "CHECK_INPUT_REQUIRED", "请选择核查分类并填写人工依据；已有检查结果必须手工输入"
            )

        async def mutation(c: Any) -> dict[str, Any]:
            await c.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": str(ident)}
            )
            current = (
                (
                    await c.execute(
                        text(
                            "SELECT cr.*, cv.body->'observation_ids' AS observation_ids "
                            "FROM reference_checks cr LEFT JOIN reference_check_versions cv "
                            "ON cv.check_id=cr.id AND cv.version=cr.version "
                            "WHERE cr.id=:id FOR UPDATE OF cr"
                        ),
                        {"id": ident},
                    )
                )
                .mappings()
                .first()
            )
            if current and (
                str(current["tenant_id"]) != str(p.tenant_id)
                or str(current["space_id"]) != str(space)
            ):
                raise problem("RESOURCE_NOT_FOUND", "核查记录不可用", 404)
            if not current and ident.version != 7:
                raise problem("CHECK_ID_INVALID", "新核查单必须使用UUIDv7；请刷新页面后新建检查单")
            if (
                current
                and (
                    current["version"] != body.expected_version
                    or current["status"] == "SUBMITTED"
                    or str(current["run_id"]) != str(body.run_id)
                )
            ) or (not current and body.expected_version != 0):
                raise problem(
                    "VERSION_CONFLICT",
                    "版本冲突或核查已提交；保留输入，请重新打开或新建检查单",
                    409,
                )
            if current and set(current["observation_ids"] or ()) != ids:
                raise problem(
                    "CHECK_SCOPE_CONFLICT",
                    "当前检查单绑定了原记录集合；更换核查对象时请新建检查单",
                    409,
                )
            version = body.expected_version + 1
            record = {
                **body.model_dump(mode="json"),
                "id": str(ident),
                "version": version,
                "created_by": str(current["created_by"]) if current else str(p.actor_id),
                "created_at": current["created_at"].isoformat()
                if current
                else datetime.now(UTC).isoformat(),
                "updated_by": str(p.actor_id),
                "updated_at": datetime.now(UTC).isoformat(),
                "evidence": {
                    "type": "numeric",
                    "fact_or_hypothesis": "observed_reference_deviation",
                    "run_id": str(body.run_id),
                    "config_checksum": config["checksum"],
                    "sources": run["input"]["datasets"],
                    "results": [r for r in run["results"] if r["observation_id"] in ids],
                },
                "machine_generation": "deterministic_template_no_model",
            }
            await self.run(p, space, body.run_id)
            if not current:
                await c.execute(
                    text(
                        "INSERT INTO reference_checks(id,tenant_id,space_id,run_id,version,status,created_by) VALUES(:id,:tenant,:space,:run,:version,:status,:actor)"
                    ),
                    {
                        "id": ident,
                        "tenant": p.tenant_id,
                        "space": space,
                        "run": body.run_id,
                        "version": version,
                        "status": body.status,
                        "actor": p.actor_id,
                    },
                )
            else:
                await c.execute(
                    text(
                        "UPDATE reference_checks SET version=:version,status=:status WHERE id=:id"
                    ),
                    {"id": ident, "version": version, "status": body.status},
                )
            await c.execute(
                text(
                    "INSERT INTO reference_check_versions(check_id,version,body,created_by) VALUES(:id,:version,CAST(:body AS jsonb),:actor)"
                ),
                {"id": ident, "version": version, "body": json.dumps(record), "actor": p.actor_id},
            )
            await self.audit(
                c,
                p,
                space,
                "reference.check.saved",
                ident,
                trace,
                {"version": version, "status": body.status, "run_id": str(body.run_id)},
            )
            return {"id": str(ident), "version": version}

        receipt = await self.platform._idempotent(
            principal=p,
            operation=f"reference.check:{ident}",
            key=key,
            request=body.model_dump(mode="json"),
            mutation=mutation,
        )
        return await self.check(p, space, ident, receipt["version"])

    async def check(
        self, p: Principal, space: UUID, ident: UUID, version: int | None = None
    ) -> dict[str, Any]:
        await self.authorize(p, space)
        async with self.database.engine.connect() as c:
            row = (
                await c.execute(
                    text(
                        "SELECT cv.body FROM reference_checks cr JOIN reference_check_versions cv ON cv.check_id=cr.id AND cv.version=COALESCE(:version,cr.version) WHERE cr.id=:id AND cr.tenant_id=:tenant AND cr.space_id=:space"
                    ),
                    {"id": ident, "tenant": p.tenant_id, "space": space, "version": version},
                )
            ).scalar()
        if not row:
            raise problem("RESOURCE_NOT_FOUND", "核查记录不可用", 404)
        await self.run(p, space, UUID(row["run_id"]))
        return dict(row)

    async def checks(self, p: Principal, space: UUID) -> list[dict[str, Any]]:
        await self.authorize(p, space)
        async with self.database.engine.connect() as c:
            ids = (
                (
                    await c.execute(
                        text(
                            "SELECT id FROM reference_checks WHERE tenant_id=:tenant AND space_id=:space ORDER BY created_at DESC LIMIT 100"
                        ),
                        {"tenant": p.tenant_id, "space": space},
                    )
                )
                .scalars()
                .all()
            )
        items = []
        for ident in ids:
            try:
                record = await self.check(p, space, ident)
                items.append(
                    {
                        k: record[k]
                        for k in ["id", "version", "status", "category", "run_id", "updated_at"]
                    }
                )
            except ApiProblem as exc:
                if exc.status not in {403, 404, 409}:
                    raise
        return items

    async def knowledge(
        self, p: Principal, space: UUID, run_id: UUID, release_id: UUID, question: str, trace: str
    ) -> dict[str, Any]:
        run = await self.run(p, space, run_id)
        p = await self.platform.principal_for_space(
            principal=p, space_id=space, action="query.release"
        )
        release = await self.platform.get_release(principal=p, release_id=release_id)
        if str(release["space_id"]) != str(space):
            raise problem("RESOURCE_NOT_FOUND", "请选择同空间发布版本", 404)
        answer = await self.platform.query_release(
            principal=p,
            release_id=release_id,
            payload={
                "question": question,
                "strategy": "KEYWORD",
                "top_k": 5,
                "filters": {},
                "client_request_id": uuid4().hex,
            },
            trace_id=trace,
        )
        citations = []
        async with self.database.engine.connect() as c:
            for citation in answer["citations"]:
                scope = (
                    await c.scalar(
                        text(
                            "SELECT snapshot->'scope' FROM release_items WHERE release_id=:release AND object_id=:claim AND object_type='CLAIM'"
                        ),
                        {"release": release_id, "claim": UUID(citation["claim_id"])},
                    )
                    if citation.get("claim_id")
                    else None
                )
                if scope and scope.get("scenario_keys") == [
                    run["input"]["config"]["knowledge_scope"]
                ]:
                    citations.append(citation)
        items = await ForecastKnowledgeService(self.base).visible_items(p, release_id, citations)
        await self.run(p, space, run_id)
        return {
            "status": "CITED_CONTEXT" if items else "NO_APPLICABLE_KNOWLEDGE",
            "items": items,
            "release_id": str(release_id),
            "generation": "模板整理，未调用模型",
            "message": "仅供方法核查，不是当前设备故障证据"
            if items
            else "没有审核通过且明确适用于本场景的知识；不以其他机组案例补足证据",
        }
