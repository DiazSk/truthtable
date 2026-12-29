import subprocess
import sys

import pytest
import yaml

from truthtable.suite import load


@pytest.mark.parametrize("change, expected", [
    ({"type": "scaler"}, "unknown type 'scaler'"),
    ({}, "missing 'type'"),
    ({"type": "scalar", "gold": ["SELECT 1"]}, "gold_alt"),
    ({"type": "scalar", "gold": ["SELECT 1"], "gold_alt": []}, "gold_alt"),
])
def test_invalid_question(tmp_path, change, expected):
    path = tmp_path / "questions.yaml"
    path.write_text(yaml.safe_dump([{"id": "sales", "question": ["a", "b"], **change}]))
    with pytest.raises(yaml.YAMLError) as exc:
        load(path)
    assert "sales:" in str(exc.value) and expected in str(exc.value)


def test_check_explains_missing_id(tmp_path):
    path = tmp_path / "questions.yaml"
    path.write_text("- type: scalar\n")
    result = subprocess.run(
        [sys.executable, "-m", "truthtable.cli", "check", str(path), "unused.duckdb"],
        capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "question 1: missing 'id'" in result.stderr
    assert "Traceback" not in result.stderr


def test_missing_independent_query_can_be_explicit(tmp_path):
    path = tmp_path / "questions.yaml"
    question = {"id": "sales", "type": "scalar", "question": ["a", "b"],
                "gold": ["SELECT 1"], "gold_alt": [None]}
    path.write_text(yaml.safe_dump([question]))
    assert load(path) == [question]
