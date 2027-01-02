"""The model files in the repository come from one training run.

``/ml/health`` compares the bytes of the model with the hash recorded for it. It
cannot tell that the drift reference, the figures or the validation report were
left behind by an earlier run: they carry the same model version every week. A
retrain once committed the model without its drift reference, and it took a
month to notice. This looks at the committed files, offline.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

ARTIFACTS = Path(__file__).resolve().parents[1] / "app" / "ml" / "artifacts"
RECORD = json.loads((ARTIFACTS / "regime_provenance.json").read_text())
META = json.loads((ARTIFACTS / "regime_meta.json").read_text())


def sha256(name: str) -> str:
    return hashlib.sha256((ARTIFACTS / name).read_bytes()).hexdigest()


def test_the_record_covers_every_file_the_service_reads():
    assert {
        "regime_model.joblib",
        "regime_meta.json",
        "regime_reference.json",
        "validation_report.json",
    } <= set(RECORD["artifacts"])


@pytest.mark.parametrize("name", sorted(RECORD["artifacts"]))
def test_each_committed_file_is_the_one_that_was_recorded(name):
    assert sha256(name) == RECORD["artifacts"][name]


def test_model_and_drift_reference_are_the_pair_the_run_wrote():
    assert META["artifact_sha256"] == {
        "model": sha256("regime_model.joblib"),
        "reference": sha256("regime_reference.json"),
    }


def test_the_record_and_the_figures_name_the_same_run():
    for field in ("trained_at", "model_version"):
        assert RECORD[field] == META[field]
    assert RECORD["source_commit"] == META["git_sha"]
    assert RECORD["gates"]["passed"] is True
