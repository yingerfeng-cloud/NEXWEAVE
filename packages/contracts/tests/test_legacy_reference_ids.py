"""Historical resource references retain identity; envelope identity stays UUIDv7."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from nexweave_contracts.events import EventEnvelope
from nexweave_contracts.governance import AuditLogResponse
from nexweave_domain import new_uuid7


def test_audit_preserves_legacy_resource_without_relaxing_audit_identity():
    historical = uuid4()
    record = {
        "id": new_uuid7(),
        "tenant_id": new_uuid7(),
        "actor_id": new_uuid7(),
        "actor_type": "USER",
        "occurred_at": datetime.now(UTC),
        "action": "reference.check.saved",
        "resource_type": "ReferenceCheck",
        "resource_id": historical,
        "outcome": "SUCCEEDED",
        "metadata": {},
    }
    assert AuditLogResponse.model_validate(record).resource_id == historical
    for field in ("id", "tenant_id", "actor_id"):
        with pytest.raises(ValidationError):
            AuditLogResponse.model_validate({**record, field: uuid4()})


def test_event_preserves_legacy_aggregate_without_relaxing_event_identity():
    historical = uuid4()
    record = {
        "id": new_uuid7(),
        "type": "io.nexweave.reference.check.saved.v1",
        "source": "/nexweave/reference",
        "subject": "reference/check",
        "time": datetime.now(UTC),
        "dataschema": "urn:nexweave:reference:1",
        "tenant_id": new_uuid7(),
        "aggregate_id": historical,
        "aggregate_version": 1,
        "correlation_id": new_uuid7(),
        "classification": "PUBLIC",
        "data": {},
    }
    assert EventEnvelope.model_validate(record).aggregate_id == historical
    for field in ("id", "tenant_id", "correlation_id"):
        with pytest.raises(ValidationError):
            EventEnvelope.model_validate({**record, field: uuid4()})
