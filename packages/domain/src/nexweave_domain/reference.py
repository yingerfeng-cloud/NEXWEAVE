"""Deterministic, scenario-neutral neighborhood reference. No I/O or vendor dependencies."""

from __future__ import annotations

import csv
import hashlib
import heapq
import io
import math
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import islice
from typing import Any


def quantile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    h = (len(ordered) - 1) * p
    lo, hi = math.floor(h), math.ceil(h)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (h - lo)


def _csv_records(raw: bytes) -> Iterator[list[str]]:
    return csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)


def csv_source_row(raw: bytes, row_index: int) -> tuple[list[str], list[str]]:
    """Read the original 1-based data record, with the header excluded."""
    if row_index < 1:
        raise ValueError("Data row index must be positive")
    try:
        records = _csv_records(raw)
        columns = next(records, [])
        cells = next(islice(records, row_index - 1, row_index), None)
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("Invalid CSV encoding or structure") from exc
    if not columns or cells is None or len(cells) != len(columns):
        raise ValueError("Original CSV data row not found")
    return columns, cells


def parse_dataset(
    raw: bytes, filename: str, config: dict[str, Any], *, verify: bool = True
) -> dict[str, Any]:
    """verify=False is only for explicitly synthetic unit fixtures; API always verifies."""
    spec = config["files"].get(filename)
    if not spec:
        raise ValueError(f"{filename}: 文件不在场景输入白名单")
    columns = [f["key"] for f in config["fields"]]
    try:
        table = list(_csv_records(raw))
    except (UnicodeError, csv.Error) as exc:
        raise ValueError(f"{filename}: CSV编码或结构错误") from exc
    if not table or table[0] != columns:
        raise ValueError(f"{filename}: 表头必须依次为 {', '.join(columns)}")
    rows, seen = [], set()
    for index, cells in enumerate(table[1:], 1):
        if len(cells) != len(columns):
            raise ValueError(f"{filename}: 数据行 {index}: 列数错误")
        values: dict[str, float | None] = {}
        flags: list[str] = []
        for field, cell in zip(columns, cells, strict=True):
            try:
                value = float(cell)
                if not math.isfinite(value):
                    raise ValueError
                values[field] = value
            except ValueError:
                values[field] = None
                flags.append(f"invalid:{field}")
        for field, (lo, hi) in config["quality_ranges"].items():
            checked_value = values[field]
            if checked_value is not None and not lo <= checked_value <= hi:
                flags.append(f"out_of_range:{field}")
        signature = tuple(cells)
        if signature in seen:
            flags.append("duplicate_measurement")
        seen.add(signature)
        rows.append(
            {
                "row_index": index,
                "source_year": spec["year"],
                "values": values,
                "raw_values": dict(zip(columns, cells, strict=True)),
                "quality_flags": flags,
                "observed_at": None,
            }
        )
    digest = hashlib.sha256(raw).hexdigest()
    if verify and (digest != spec["sha256"] or len(rows) != spec["rows"]):
        raise ValueError(
            f"{filename}: 文件哈希/行数不匹配，实际SHA256={digest}，"
            f"行数={len(rows)}；未登记有效数据集"
        )
    return {
        "filename": filename,
        "sha256": digest,
        "source_year": spec["year"],
        "row_count": len(rows),
        "rows": rows,
        "quality_summary": dict(Counter(flag for row in rows for flag in row["quality_flags"])),
    }


class KDTree:
    """Exact bounded-memory index; stable order is distance then original pool order."""

    def __init__(self, points: list[tuple[float, ...]]):
        self.points = points

        def build(ids: list[int], depth: int) -> Any:
            if not ids:
                return None
            axis = depth % len(points[0])
            ids.sort(key=lambda i: (points[i][axis], i))
            mid = len(ids) // 2
            return (ids[mid], axis, build(ids[:mid], depth + 1), build(ids[mid + 1 :], depth + 1))

        self.root = build(list(range(len(points))), 0)

    def nearest(
        self, point: tuple[float, ...], count: int, radius: float = math.inf, exclude: int = -1
    ) -> list[tuple[float, int]]:
        heap: list[tuple[float, int]] = []
        radius2 = radius * radius

        def visit(node: Any) -> None:
            if node is None:
                return
            i, axis, left, right = node
            delta = point[axis] - self.points[i][axis]
            near, far = (left, right) if delta <= 0 else (right, left)
            visit(near)
            distance = sum((a - b) ** 2 for a, b in zip(point, self.points[i], strict=True))
            if i != exclude and distance <= radius2:
                item = (-distance, -i)
                if len(heap) < count:
                    heapq.heappush(heap, item)
                elif item > heap[0]:
                    heapq.heapreplace(heap, item)
            bound = min(radius2, -heap[0][0]) if len(heap) == count else radius2
            if delta * delta <= bound:
                visit(far)

        visit(self.root)
        return sorted((math.sqrt(-d), -i) for d, i in heap)


class Reference:
    def __init__(
        self,
        rows: list[dict[str, Any]],
        config: dict[str, Any],
        checkpoint: Callable[[], None] = lambda: None,
    ):
        self.config, self.checkpoint = config, checkpoint
        self.features, self.target = config["features"], config["target"]
        self.pool = sorted(
            [r for r in rows if r["source_year"] in config["reference_years"] and self.valid(r)],
            key=lambda r: (r["source_year"], r["row_index"]),
        )
        self.positions = {r["id"]: i for i, r in enumerate(self.pool)}
        self.manifest: dict[str, Any] = {
            "algorithm": config["algorithm"],
            "features": self.features,
            "target": self.target,
            "reference_years": config["reference_years"],
            "calibration_years": config["calibration_years"],
            "holdout_years": config["holdout_years"],
            "reference_included": len(self.pool),
            "reference_excluded": sum(r["source_year"] in config["reference_years"] for r in rows)
            - len(self.pool),
            "quantile_method": "linear:h=(n-1)p",
            "status": "insufficient_reference",
            "q": None,
        }
        self.tree = None
        self.q = None
        if len(self.pool) < config["minimum_reference"]:
            return
        columns = [[r["values"][f] for r in self.pool] for f in self.features]
        self.center = [quantile(c, 0.5) for c in columns]
        self.iqr = [quantile(c, 0.75) - quantile(c, 0.25) for c in columns]
        self.ranges = [(min(c), max(c)) for c in columns]
        self.manifest.update(center=self.center, iqr=self.iqr, ranges=self.ranges)
        if any(v == 0 for v in self.iqr):
            return
        self.tree = KDTree([self.scale(r) for r in self.pool])
        distances = []
        for i, r in enumerate(self.pool):
            if i % 32 == 0:
                checkpoint()
            distances.append(
                self.tree.nearest(self.scale(r), config["minimum_neighbors"], exclude=i)[-1][0]
            )
        self.radius = quantile(distances, config["radius_quantile"])
        self.manifest.update(radius=self.radius, status="insufficient_calibration")
        residuals = []
        calibration_counts: Counter[str] = Counter()
        for i, r in enumerate(rows):
            if r["source_year"] not in config["calibration_years"]:
                continue
            if i % 32 == 0:
                checkpoint()
            result = self.query(r)
            calibration_counts[result["support_status"]] += 1
            if result["residual"] is not None:
                residuals.append(abs(result["residual"]))
        if len(residuals) >= config["minimum_calibration"]:
            self.q = quantile(residuals, config["residual_quantile"])
        self.manifest.update(
            q=self.q,
            calibration_included=len(residuals),
            calibration_counts=dict(calibration_counts),
            status="supported" if self.q is not None else "insufficient_calibration",
        )

    def valid(self, row: dict[str, Any]) -> bool:
        v = row["values"]
        if any(v.get(f) is None or not math.isfinite(v[f]) for f in [*self.features, self.target]):
            return False
        return all(lo <= v[f] <= hi for f, (lo, hi) in self.config["quality_ranges"].items())

    def scale(self, row: dict[str, Any]) -> tuple[float, ...]:
        return tuple(
            (row["values"][f] - c) / s
            for f, c, s in zip(self.features, self.center, self.iqr, strict=True)
        )

    def query(self, row: dict[str, Any], *, neighbors: bool = False) -> dict[str, Any]:
        result = {
            "observation_id": row["id"],
            "conditions": {f: row["values"].get(f) for f in self.features},
            "actual": row["values"].get(self.target),
            "reference": None,
            "lower": None,
            "upper": None,
            "residual": None,
            "direction": None,
            "neighbor_count": 0,
            "distance_min": None,
            "distance_max": None,
            "support_status": "invalid_input",
        }
        if not self.valid(row):
            return result
        result["support_status"] = "insufficient_reference"
        if self.tree is None:
            return result
        result["support_status"] = "out_of_distribution"
        if any(
            not lo <= row["values"][f] <= hi
            for f, (lo, hi) in zip(self.features, self.ranges, strict=True)
        ):
            return result
        found = self.tree.nearest(
            self.scale(row),
            self.config["maximum_neighbors"],
            self.radius,
            self.positions.get(row["id"], -1),
        )
        result.update(neighbor_count=len(found), support_status="insufficient_neighbors")
        if found:
            result.update(distance_min=found[0][0], distance_max=found[-1][0])
        if neighbors:
            result["neighbors"] = [
                {
                    "observation_id": self.pool[i]["id"],
                    "source_year": self.pool[i]["source_year"],
                    "row_index": self.pool[i]["row_index"],
                    "distance": d,
                    "values": self.pool[i]["values"],
                }
                for d, i in found
            ]
        if len(found) < self.config["minimum_neighbors"]:
            return result
        median = quantile([self.pool[i]["values"][self.target] for _, i in found], 0.5)
        result.update(
            reference=median,
            residual=result["actual"] - median,
            support_status="insufficient_calibration",
        )
        if self.q is not None:
            lower, upper = median - self.q, median + self.q
            result.update(
                lower=lower,
                upper=upper,
                support_status="supported",
                direction="above_reference"
                if result["actual"] > upper
                else "below_reference"
                if result["actual"] < lower
                else "within_reference",
            )
        return result

    @classmethod
    def restore(
        cls, rows: list[dict[str, Any]], config: dict[str, Any], manifest: dict[str, Any]
    ) -> Reference:
        """Restore frozen parameters, without recalibrating from queries or holdout data."""
        obj = cls.__new__(cls)
        obj.config, obj.features, obj.target = config, config["features"], config["target"]
        obj.pool = sorted(
            [r for r in rows if r["source_year"] in config["reference_years"] and obj.valid(r)],
            key=lambda r: (r["source_year"], r["row_index"]),
        )
        obj.positions = {r["id"]: i for i, r in enumerate(obj.pool)}
        obj.manifest, obj.q = manifest, manifest["q"]
        obj.tree = None
        if "radius" in manifest:
            obj.center, obj.iqr, obj.ranges, obj.radius = (
                manifest[k] for k in ["center", "iqr", "ranges", "radius"]
            )
            obj.tree = KDTree([obj.scale(r) for r in obj.pool])
        return obj


def evaluate(rows: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, Any]:
    output = {}
    for year in sorted({r["source_year"] for r in rows}):
        selected = [v for r, v in zip(rows, results, strict=True) if r["source_year"] == year]
        residuals = [v["residual"] for v in selected if v["residual"] is not None]
        intervals = [v for v in selected if v["direction"] is not None]
        output[str(year)] = {
            "total": len(selected),
            "status_counts": dict(Counter(v["support_status"] for v in selected)),
            "computable": len(residuals),
            "computable_fraction": len(residuals) / len(selected),
            "interval_denominator": len(intervals),
            "empirical_coverage": sum(v["direction"] == "within_reference" for v in intervals)
            / len(intervals)
            if intervals
            else None,
            "mae": sum(abs(x) for x in residuals) / len(residuals) if residuals else None,
            "residual_quantiles": {str(p): quantile(residuals, p) for p in [0.05, 0.5, 0.95]}
            if residuals
            else None,
        }
    return output
