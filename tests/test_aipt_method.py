"""Compare bounded calls with saved direct upstream LoRA outputs."""

import json
import os
from pathlib import Path
import subprocess

import pytest


def test_cpu_runner_matches_frozen_upstream_reference():
    python = os.environ.get("AIPT_METHOD_PYTHON")
    if not python:
        pytest.skip("Set AIPT_METHOD_PYTHON to the pinned LoRA environment")
    root = Path(__file__).resolve().parent.parent
    cases = json.loads(
        (root / "tests/data/aipt-lora-reference.json").read_text()
    )
    for case in cases:
        run = subprocess.run(
            [python, "-m", "aipt.method_runner"],
            input=json.dumps(case["arguments"]),
            text=True,
            capture_output=True,
            cwd=root,
            env={
                **os.environ,
                "CUDA_VISIBLE_DEVICES": "",
                "OMP_NUM_THREADS": "1",
            },
            timeout=15,
            check=True,
        )
        actual = json.loads(run.stdout)
        for key, expected in case["expected_subset"].items():
            if key == "provenance":
                for field, value in expected.items():
                    assert actual[key][field] == value
            else:
                assert actual[key] == expected


def test_numeric_validation_precedes_torch_import():
    from aipt.methods.linear_forward import loralib_linear_forward

    with pytest.raises(ValueError, match="not booleans"):
        loralib_linear_forward(
            weight=[[True]], lora_a=[[1]], lora_b=[[1]], inputs=[[1]]
        )
