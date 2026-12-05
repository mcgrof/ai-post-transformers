"""Apply supplied adapters through Microsoft's pinned LoRA linear layer."""

import hashlib
import inspect
import math
from pathlib import Path
from typing import Annotated


_UPSTREAM_COMMIT = "c4593f060e6a368d7bb5af5273b8e42810cdef90"
_SOURCE_SHA256 = (
    "ea9fa6bd0930dfbf5af08440f6c71aeab3408cf07d3cca7620c86c45ea730797"
)
_REPOSITORY = "https://github.com/microsoft/LoRA"
_REFERENCE = (
    f"{_REPOSITORY}/blob/{_UPSTREAM_COMMIT}/loralib/layers.py#L90-L152"
)
_MAX_DIMENSION = 32
# The update involves four numeric factors. This service bound leaves a
# large float64 margin even after accumulation over the bounded dimensions.
_MAX_ABS_VALUE = 1e70


def _number(value, name):
    if type(value) not in (int, float):
        raise ValueError(f"{name} must contain real numbers, not booleans")
    if abs(value) > _MAX_ABS_VALUE or not math.isfinite(value):
        raise ValueError(
            f"{name} must be finite with magnitude at most {_MAX_ABS_VALUE:g}"
        )
    return float(value)


def _matrix(value, name):
    if not isinstance(value, list) or not 1 <= len(value) <= _MAX_DIMENSION:
        raise ValueError(f"{name} must have 1..{_MAX_DIMENSION} rows")
    width = None
    for row in value:
        if not isinstance(row, list) or not 1 <= len(row) <= _MAX_DIMENSION:
            raise ValueError(
                f"{name} rows must have 1..{_MAX_DIMENSION} values"
            )
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise ValueError(f"{name} must be rectangular")
        for number in row:
            _number(number, name)
    return len(value), width


def loralib_linear_forward(
    weight: Annotated[
        list[list[float]], "Base weights [out,in], with dimensions 1..32."
    ],
    lora_a: Annotated[
        list[list[float]], "Adapter factors [rank,in], with rank 1..32."
    ],
    lora_b: Annotated[
        list[list[float]], "Adapter factors [out,rank]."
    ],
    inputs: Annotated[
        list[list[float]], "Feature vectors [batch,in], with batch 1..32."
    ],
    bias: Annotated[
        list[float] | None, "Optional bias vector with out elements."
    ] = None,
    lora_alpha: Annotated[
        float, "Native LoRA scaling parameter; finite magnitude at most 1e70."
    ] = 1.0,
) -> dict:
    """Apply a supplied low-rank adapter using the official CPU linear layer.
    Input matrices with finite magnitudes <=1e70 yield output and provenance.
    """
    out_features, in_features = _matrix(weight, "weight")
    rank, a_width = _matrix(lora_a, "lora_a")
    b_height, b_width = _matrix(lora_b, "lora_b")
    batch, input_width = _matrix(inputs, "inputs")
    if a_width != in_features or input_width != in_features:
        raise ValueError("lora_a and inputs must match weight's input width")
    if b_height != out_features or b_width != rank:
        raise ValueError("lora_b must have shape [out_features,rank]")
    if bias is not None:
        if not isinstance(bias, list) or len(bias) != out_features:
            raise ValueError("bias must have out_features values")
        for number in bias:
            _number(number, "bias")
    alpha = _number(lora_alpha, "lora_alpha")

    import loralib
    import torch

    source_file = Path(inspect.getfile(loralib.Linear))
    source_hash = hashlib.sha256(source_file.read_bytes()).hexdigest()
    if source_hash != _SOURCE_SHA256:
        raise RuntimeError("Installed loralib source does not match the pin")

    layer = loralib.Linear(
        in_features,
        out_features,
        r=rank,
        lora_alpha=alpha,
        lora_dropout=0.0,
        fan_in_fan_out=False,
        merge_weights=False,
        bias=bias is not None,
        device="cpu",
        dtype=torch.float64,
    )
    with torch.no_grad():
        layer.weight.copy_(
            torch.tensor(weight, dtype=torch.float64, device="cpu")
        )
        layer.lora_A.copy_(
            torch.tensor(lora_a, dtype=torch.float64, device="cpu")
        )
        layer.lora_B.copy_(
            torch.tensor(lora_b, dtype=torch.float64, device="cpu")
        )
        if bias is not None:
            layer.bias.copy_(
                torch.tensor(bias, dtype=torch.float64, device="cpu")
            )
    layer.eval()
    features = torch.tensor(inputs, dtype=torch.float64, device="cpu")
    with torch.inference_mode():
        output = layer(features)
    if not bool(torch.isfinite(output).all()):
        raise RuntimeError(
            "The upstream forward call returned nonfinite output"
        )
    return {
        "output": output.tolist(),
        "shape": [batch, out_features],
        "dimensions": {
            "batch": batch,
            "in_features": in_features,
            "out_features": out_features,
            "rank": rank,
        },
        "settings": {
            "device": "cpu",
            "dtype": "torch.float64",
            "lora_alpha": alpha,
            "bias_present": bias is not None,
            "lora_dropout": 0.0,
            "merge_weights": False,
            "fan_in_fan_out": False,
        },
        "provenance": {
            "repository": _REPOSITORY,
            "commit": _UPSTREAM_COMMIT,
            "source_file": "loralib/layers.py",
            "source_sha256": source_hash,
            "symbol": "loralib.Linear.forward",
            "reference": _REFERENCE,
            "torch_version": torch.__version__,
        },
        "limits": {
            "max_dimension": _MAX_DIMENSION,
            "max_absolute_value": _MAX_ABS_VALUE,
        },
    }
