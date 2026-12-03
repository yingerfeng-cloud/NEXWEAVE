"""Client inputs never contain authoritative numerical results or approval states."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from nexweave_contracts.base import ContractModel


class DatasetImport(ContractModel):
    source_version_id: UUID


class ReferenceCreate(ContractModel):
    dataset_ids: list[UUID] = Field(min_length=3, max_length=5)


class CheckWrite(ContractModel):
    run_id: UUID
    observation_ids: list[str] = Field(min_length=1, max_length=100)
    expected_version: int = Field(ge=0)
    category: str = Field(min_length=1, max_length=50)
    basis: str = Field(min_length=1, max_length=10000)
    missing_information: str = Field(default="", max_length=10000)
    notes: str = Field(default="", max_length=10000)
    status: Literal["DRAFT", "SUBMITTED"]


class ReferenceKnowledge(ContractModel):
    release_id: UUID
    question: str = Field(min_length=1, max_length=500)


class ReferenceSourceRow(ContractModel):
    observation_id: str
    source_version_id: UUID
    filename: str
    sha256: str
    row_index: int = Field(ge=1)
    columns: list[str]
    cells: list[str]
