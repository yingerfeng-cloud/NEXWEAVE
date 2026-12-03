"""Synthetic fixtures only: independent brute-force oracle, no industrial assertions."""

import copy
import json
import math
import random
from pathlib import Path

import pytest

from nexweave_domain.reference import KDTree, Reference, csv_source_row, parse_dataset, quantile


def test_csv_source_row_counts_records_after_header_and_keeps_original_cells():
    source = '\ufeffAT,TAT\r\n"first\r\nrecord",530.00\r\n22.0,549.350\r\n'.encode()
    assert csv_source_row(source, 1) == (["AT", "TAT"], ["first\r\nrecord", "530.00"])
    assert csv_source_row(source, 2) == (["AT", "TAT"], ["22.0", "549.350"])
    for invalid in (0, 3):
        with pytest.raises(ValueError):
            csv_source_row(source, invalid)


def q(values, p):
    values = sorted(values)
    position = (len(values) - 1) * p
    i = int(position)
    fraction = position - i
    return values[i] * (1 - fraction) + values[min(i + 1, len(values) - 1)] * fraction


def fixtures():
    cfg = {
        "features": ["a", "b", "c", "d"],
        "target": "y",
        "quality_ranges": {"c": [0, 100]},
        "reference_years": [1, 2],
        "calibration_years": [3],
        "holdout_years": [4, 5],
        "algorithm": "test-only",
        "minimum_reference": 200,
        "minimum_calibration": 200,
        "minimum_neighbors": 30,
        "maximum_neighbors": 100,
        "radius_quantile": 0.99,
        "residual_quantile": 0.95,
    }
    rng = random.Random(41)  # noqa: S311 - explicit synthetic test fixture
    rows = [
        {
            "id": str(i),
            "source_year": 1 if i < 250 else 3,
            "row_index": i + 1,
            "values": {
                "a": rng.random(),
                "b": rng.random(),
                "c": rng.random() * 100,
                "d": rng.random(),
                "y": 100 + rng.random() * 5,
            },
        }
        for i in range(500)
    ]
    return cfg, rows


def oracle(rows, cfg, query):
    pool = sorted(
        [r for r in rows if r["source_year"] in [1, 2]],
        key=lambda r: (r["source_year"], r["row_index"]),
    )
    fields = cfg["features"]
    columns = [[r["values"][f] for r in pool] for f in fields]
    center = [q(c, 0.5) for c in columns]
    scale = [q(c, 0.75) - q(c, 0.25) for c in columns]

    def distance(a, b):
        return math.sqrt(
            sum(((a["values"][f] - b["values"][f]) / scale[i]) ** 2 for i, f in enumerate(fields))
        )

    radius = q([sorted(distance(r, s) for s in pool if s["id"] != r["id"])[29] for r in pool], 0.99)

    def match(row):
        if any(
            not min(c) <= row["values"][f] <= max(c) for f, c in zip(fields, columns, strict=True)
        ):
            return []
        return sorted(
            [
                (distance(row, r), r["source_year"], r["row_index"], r)
                for r in pool
                if r["id"] != row["id"] and distance(row, r) <= radius
            ],
            key=lambda x: x[:3],
        )[:100]

    residuals = []
    for r in rows:
        if r["source_year"] != 3:
            continue
        near = match(r)
        if len(near) >= 30:
            residuals.append(abs(r["values"]["y"] - q([x[3]["values"]["y"] for x in near], 0.5)))
    return center, scale, radius, q(residuals, 0.95), match(query)


def test_independent_oracle_and_target_leakage():
    cfg, rows = fixtures()
    ref = Reference(rows, cfg)
    row = rows[-5]
    center, scale, radius, width, near = oracle(rows, cfg, row)
    assert ref.center == pytest.approx(center)
    assert ref.iqr == pytest.approx(scale)
    assert ref.radius == pytest.approx(radius)
    assert ref.q == pytest.approx(width)
    result = ref.query(row, neighbors=True)
    assert [r["observation_id"] for r in result["neighbors"]] == [r[3]["id"] for r in near]
    median = q([n[3]["values"]["y"] for n in near], 0.5)
    assert result["reference"] == median
    assert result["residual"] == row["values"]["y"] - median
    altered = copy.deepcopy(row)
    altered["values"]["y"] += 500
    second = ref.query(altered, neighbors=True)
    assert second["neighbors"] == result["neighbors"]
    assert second["reference"] == result["reference"]
    assert second["direction"] == "above_reference"
    for boundary in ["lower", "upper"]:
        altered["values"]["y"] = result[boundary]
        assert ref.query(altered)["direction"] == "within_reference"
    altered["values"]["y"] = result["lower"] - 1
    assert ref.query(altered)["direction"] == "below_reference"
    before = copy.deepcopy(ref.manifest)
    ref.query(rows[-1])
    assert ref.query(row) == ref.query(row)
    assert ref.manifest == before
    future = copy.deepcopy(row)
    future.update(id="holdout", source_year=4)
    future["values"]["y"] = 9999
    assert Reference(rows + [future], cfg).manifest == before


def test_tie_order_count_and_self_exclusion():
    tree = KDTree([(0.0, 0.0, 0.0, 0.0) for _ in range(150)])
    assert [i for _, i in tree.nearest((0.0, 0.0, 0.0, 0.0), 100, exclude=0)] == list(range(1, 101))
    cfg, rows = fixtures()
    ref = Reference(rows, cfg)
    assert str(0) not in [
        r["observation_id"] for r in ref.query(rows[0], neighbors=True).get("neighbors", [])
    ]
    row = rows[0]
    distances = ref.tree.nearest(ref.scale(row), 100, exclude=0)
    ref.radius = distances[28][0] + 1e-12
    assert ref.query(row)["support_status"] == "insufficient_neighbors"
    assert ref.query(row)["reference"] is None
    ref.radius = distances[29][0] + 1e-12
    assert ref.query(row)["neighbor_count"] == 30
    assert ref.query(row)["reference"] is not None
    ref.radius = 1000
    assert ref.query(row)["neighbor_count"] == 100


def test_invalid_ood_insufficient_and_linear_quantile():
    assert quantile([0, 10], 0.95) == 9.5
    assert quantile([1, 2, 3, 4], 0.5) == 2.5
    cfg, rows = fixtures()
    ref = Reference(rows, cfg)
    for field, value in [("a", None), ("y", None), ("c", 100.1), ("c", -1)]:
        r = copy.deepcopy(rows[0])
        r["values"][field] = value
        assert ref.query(r)["support_status"] == "invalid_input"
        assert ref.query(r)["reference"] is None
    r = copy.deepcopy(rows[0])
    r["values"]["a"] = 100
    assert ref.query(r)["support_status"] == "out_of_distribution"
    assert Reference(rows[:199], cfg).query(rows[0])["support_status"] == "insufficient_reference"
    constant = copy.deepcopy(rows)
    for r in constant:
        r["values"]["b"] = 2
    assert Reference(constant, cfg).query(rows[0])["support_status"] == "insufficient_reference"
    no_cal = Reference(rows[:250], cfg)
    x = no_cal.query(rows[100])
    assert x["support_status"] == "insufficient_calibration"
    assert x["reference"] is not None and x["direction"] is None and x["upper"] is None

    def cancel():
        raise InterruptedError

    with pytest.raises(InterruptedError):
        Reference(rows, cfg, cancel)


def test_csv_validation_preserves_quality_and_original_values():
    cfg = json.loads(Path("scenarios/tat-reference-v1/config.json").read_text())
    header = ",".join(f["key"] for f in cfg["fields"])
    line = "1,1000,100.1,2,3,4,500,100,12,1,2"
    parsed = parse_dataset(
        (header + "\n" + line + "\n" + line + "\n").encode(), "gt_2014.csv", cfg, verify=False
    )
    assert parsed["rows"][0]["observed_at"] is None
    assert parsed["rows"][0]["values"]["AH"] == 100.1
    assert parsed["rows"][0]["values"]["CDP"] == 12
    assert parsed["rows"][1]["row_index"] == 2
    assert parsed["quality_summary"] == {"out_of_range:AH": 2, "duplicate_measurement": 1}
    with pytest.raises(ValueError, match="数据行 1"):
        parse_dataset((header + "\n1,2").encode(), "gt_2014.csv", cfg)
    with pytest.raises(ValueError, match="哈希"):
        parse_dataset((header + "\n" + line).encode(), "gt_2014.csv", cfg)
    with pytest.raises(ValueError, match="白名单"):
        parse_dataset(b"", "synthetic.csv", cfg)
