"""Wire contract for the independently checked LoRA linear operation."""

NUMBER = {"type": "number", "minimum": -1e70, "maximum": 1e70}
VECTOR = {"type": "array", "minItems": 1, "maxItems": 32, "items": NUMBER}
MATRIX = {"type": "array", "minItems": 1, "maxItems": 32, "items": VECTOR}
LORA_TOOL = {
    "name": "loralib_linear_forward",
    "description": "Apply supplied low-rank adapter factors to feature vectors using the official LoRA linear layer. CPU float64 only; no model training or checkpoints.",
    "input_schema": {"type": "object", "additionalProperties": False,
        "required": ["weight", "lora_a", "lora_b", "inputs"],
        "properties": {"weight": MATRIX, "lora_a": MATRIX, "lora_b": MATRIX,
                       "inputs": MATRIX, "bias": {"anyOf": [VECTOR, {"type": "null"}]},
                       "lora_alpha": NUMBER}},
}
