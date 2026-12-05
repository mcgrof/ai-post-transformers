#!/usr/bin/env python3
"""Install a working-directory-independent launcher for a chosen runtime."""

import argparse
import os
from pathlib import Path
import tempfile
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument(
        "--source-root", default=str(Path(__file__).resolve().parent.parent)
    )
    parser.add_argument("--bin-dir", default=str(Path.home() / ".local/bin"))
    args = parser.parse_args()
    root = Path(args.source_root).resolve()
    if not (root / "aipt/__main__.py").is_file():
        parser.error("Source root has no AIPT package")
    directory = Path(args.bin_dir).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "aipt"
    marker = "# Installed AIPT entry point"
    if target.exists() and marker not in target.read_text():
        parser.error("Refusing to replace an unrelated command")
    content = (
        f"#!{Path(args.python).expanduser().absolute()}\n{marker}\nimport sys\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        "from aipt.__main__ import main\nraise SystemExit(main())\n"
    )
    with tempfile.NamedTemporaryFile(
        mode="w", dir=directory, delete=False
    ) as f:
        staging = Path(f.name)
        f.write(content)
    staging.chmod(0o755)
    staging.replace(target)
    print(target)


if __name__ == "__main__":
    main()
