export type ReferenceConfig = {
  title: string;
  features: string[];
  target: string;
  fields: { key: string; label: string; unit: string }[];
  categories: string[];
  limitations: string[];
  checklist: string[];
  files: Record<string, { year: number; rows: number; sha256: string }>;
  source: { uri: string; license: string; changes: string };
};
export type Dataset = {
  id: string;
  source_version_id: string;
  filename: string;
  sha256: string;
  source_year: number;
  row_count: number;
  quality_summary: Record<string, number>;
};
export type ReferenceResult = {
  observation_id: string;
  support_status: string;
  direction: string | null;
  actual: number | null;
  reference: number | null;
  lower: number | null;
  upper: number | null;
  residual: number | null;
  neighbor_count: number;
  distance_min: number | null;
  distance_max: number | null;
  conditions: Record<string, number | null>;
  neighbors?: {
    observation_id: string;
    source_year: number;
    row_index: number;
    distance: number;
    values: Record<string, number>;
  }[];
};
export type Observation = {
  id: string;
  source_year: number;
  row_index: number;
  values: Record<string, number | null>;
  quality_flags: string[];
  source_version_id: string;
  result: ReferenceResult;
};
export type ReferenceRun = {
  id: string;
  status: string;
  created_at: string;
  error_code: string | null;
  delivery_error: string | null;
  input: { config: ReferenceConfig; datasets: Dataset[] };
  manifest: Record<string, unknown> | null;
};
export type CheckInput = {
  run_id: string;
  observation_ids: string[];
  expected_version: number;
  category: string;
  basis: string;
  missing_information: string;
  notes: string;
  status: "DRAFT" | "SUBMITTED";
};
export type CheckRecord = CheckInput & {
  id: string;
  version: number;
  updated_by: string;
  updated_at: string;
  evidence: { sources: Dataset[]; results: ReferenceResult[] };
};
export type Detail = {
  observation: Observation;
  result: ReferenceResult;
  generation: string;
  checklist: string[];
  limitations: string[];
};
