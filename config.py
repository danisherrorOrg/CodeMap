"""
config.py
---------
Loads and validates the optional .codemap.yaml configuration file.
Never writes to disk. Returns defaults if the file is absent.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

CONFIG_FILENAME = ".codemap.yaml"

DEFAULTS: dict[str, Any] = {
    "ignore": [
        "tests/",
        "migrations/",
        "__pycache__/",
        ".venv/",
        ".git/",
    ],
    "entry_hints": [],
    "feature_map": {},
    "max_file_size_kb": 200,
    "max_depth": 15,
    "llm_model": "claude-sonnet-4-20250514",
}


def load_config(repo_path: str | Path) -> dict[str, Any]:
    """
    Load .codemap.yaml from the repository root if present.
    Returns merged defaults + file values.
    If the file is absent or yaml is not installed, returns defaults.

    Parameters
    ----------
    repo_path: Absolute path to the repository root.

    Returns
    -------
    dict with all configuration keys populated.
    """
    config = dict(DEFAULTS)
    config_path = Path(repo_path) / CONFIG_FILENAME

    if config_path.exists():
        if not HAS_YAML:
            config["_warning"] = (
                "PyYAML not installed. .codemap.yaml found but not loaded. "
                "Run: pip install pyyaml"
            )
        else:
            try:
                raw = config_path.read_text(encoding="utf-8")
                loaded = yaml.safe_load(raw) or {}
                # Merge loaded values over defaults
                for key in DEFAULTS:
                    if key in loaded:
                        config[key] = loaded[key]
            except Exception as e:
                config["_warning"] = f"Failed to parse .codemap.yaml: {e}"

    # Normalise ignore paths (strip trailing slashes for comparison)
    config["ignore"] = [
        p.rstrip("/") for p in config.get("ignore", [])
    ]

    return config


def describe_config(config: dict) -> str:
    """Return a human-readable description of the active configuration."""
    lines = ["CodeMap Configuration:"]
    lines.append(f"  max_depth:        {config.get('max_depth', 15)}")
    lines.append(f"  max_file_size_kb: {config.get('max_file_size_kb', 200)}")
    ignore_list = config.get("ignore", [])
    lines.append(f"  ignore:           {', '.join(ignore_list) or 'none'}")
    entry_hints = config.get("entry_hints", [])
    lines.append(f"  entry_hints:      {', '.join(entry_hints) or 'none'}")
    feature_map = config.get("feature_map", {})
    if feature_map:
        lines.append("  feature_map:")
        for name, path in feature_map.items():
            lines.append(f"    {name} → {path}")
    if "_warning" in config:
        lines.append(f"  ⚠️  {config['_warning']}")
    return "\n".join(lines)
