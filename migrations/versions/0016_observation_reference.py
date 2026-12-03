"""Additive reference checks; populated records must be retained on rollback."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_reference"
down_revision: str | None = "0015_r1_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE reference_datasets (
      id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
      space_id uuid NOT NULL REFERENCES knowledge_spaces(id),
      source_version_id uuid NOT NULL REFERENCES source_versions(id),
      scenario_key text NOT NULL, sha256 text NOT NULL,
      body jsonb NOT NULL, observations jsonb NOT NULL,
      created_by uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE(tenant_id, space_id, scenario_key, sha256))""")
    op.execute("""CREATE TABLE reference_runs (
      id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
      space_id uuid NOT NULL REFERENCES knowledge_spaces(id),
      status text NOT NULL CHECK(status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
      input jsonb NOT NULL, manifest jsonb, results jsonb,
      error_code text, delivery_error text, cancel_pending boolean NOT NULL DEFAULT false,
      created_by uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      finished_at timestamptz, retry_of uuid REFERENCES reference_runs(id))""")
    op.execute("CREATE INDEX ix_reference_runs_delivery ON reference_runs(status)")
    op.execute("""CREATE TABLE reference_checks (
      id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
      space_id uuid NOT NULL REFERENCES knowledge_spaces(id), run_id uuid NOT NULL REFERENCES reference_runs(id),
      version integer NOT NULL, status text NOT NULL CHECK(status IN ('DRAFT','SUBMITTED')),
      created_by uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""CREATE TABLE reference_check_versions (
      check_id uuid NOT NULL REFERENCES reference_checks(id), version integer NOT NULL,
      body jsonb NOT NULL, created_by uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY(check_id,version))""")


def downgrade() -> None:
    connection = op.get_bind()
    if any(
        connection.scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {table})"))  # noqa: S608
        for table in ("reference_checks", "reference_runs", "reference_datasets")
    ):
        raise RuntimeError(
            "Retain saved reference data: rollback code without dropping populated tables."
        )
    for table in (
        "reference_check_versions",
        "reference_checks",
        "reference_runs",
        "reference_datasets",
    ):
        op.drop_table(table)
