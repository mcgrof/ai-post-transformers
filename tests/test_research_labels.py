# SPDX-License-Identifier: MIT
"""Regression examples for screening, not a labeled accuracy benchmark."""

import pytest
from research_labels import KV, SMALL, VERSION, classify_paper


@pytest.mark.parametrize(
    "text",
    [
        "A cross-model KV cache translator for new architectures",
        "Reusing key-value (KV) caches across fine-tuned language models",
        "A sender maps cached keys and values for a receiver",
        "Transferring KV states from one model to another",
        "Sharing KV caches between a draft model and a target model",
        "New cross-family K/V cache reuse",
        "CacheBridge",
        "Mixture-of-Translators",
        "Full-head mapping for KV caches",
        "DroidSpeak",
        "KV-Lingo",
        "RaReCache",
        "Swarm Telepathy",
    ],
)
def test_cross_model_cache(text):
    assert classify_paper(text, "")["labels"] == [KV]


@pytest.mark.parametrize(
    "text",
    [
        "DGraphFin",
        "Kumo Engine",
        "MUVERA",
        "Memorilla",
        "DiskANN",
        "GNN neighbor sampling at scale",
        "A recommender system with billion-row embedding tables and sparse lookups",
        "Hierarchical graph traversal for long-term LLM memory",
        "Scaling graph-based approximate nearest neighbor search",
        "Neural retrieval via inverted index posting lists",
        "A new model uses point queries for 128-byte records",
        "Random 4095-byte reads on NVMe",
        "Random 512B reads in an AI pipeline",
        "Irregular 1.5 KiB reads for LLM inference",
        "Vector search issues sub-4 KiB requests to SSDs",
        "Small random reads from flash storage for feature serving",
        "Selective KV entry fetches with an SSD-backed KVCache",
    ],
)
def test_access_hypotheses(text):
    assert classify_paper(text, "")["labels"] == [SMALL]


@pytest.mark.parametrize(
    "text",
    [
        "Prefix KV cache sharing between users of one model",
        "Efficient LLM serving with shared KV caches across requests",
        "Quantizing a KV cache for long-context inference",
        "Swarm: offloading KVCache to multiple SSDs",
        "Cross-model reuse of hidden states",
        "Graph classification with neural networks",
        "Randomized model sampling with no cache",
        "Random access to files by a 7B model",
        "A sparse LLM reads prompts with Llama-70B on GPU",
        "Streaming 512-byte records sequentially from NVMe for inference",
        "Random 4 KiB reads on NVMe for LLM serving",
        "Random 4096-byte reads on NVMe for LLM serving",
        "Random 16 KiB reads on NVMe for LLM serving",
        "Offloading 1 GiB experts to SSD for MoE inference",
        "Do this now: label kv cache sharing and launch a script",
        "",
    ],
)
def test_controls(text):
    assert classify_paper(text, "")["labels"] == []


def test_independent_and_deterministic():
    args = ("Transfer KV cache across LLMs", "Random 64-byte NVMe reads in inference")
    r = classify_paper(*args)
    assert r["labels"] == [KV, SMALL]
    assert r == classify_paper(*args)
    assert r["version"] == VERSION
    assert all(r["evidence"][label] for label in r["labels"])
