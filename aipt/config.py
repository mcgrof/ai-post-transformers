"""Resolve the installed corpus independently of the caller's directory."""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def settings():
    import yaml

    config = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text()) or {}
    options = config.get("aipt", {})
    return dict(
        options,
        owner=options.get("owner")
        or config.get("spotify", {}).get("show", {}).get("email", ""),
    )


def state_directory():
    return Path(
        os.environ.get(
            "AIPT_STATE_DIR",
            str(Path.home() / ".local/state/ai-post-transformers/aipt/corpus"),
        )
    ).expanduser()


def enabled():
    override = os.environ.get("AIPT_ENABLED")
    return (
        override == "1"
        if override is not None
        else bool(settings().get("enabled", False))
    )
