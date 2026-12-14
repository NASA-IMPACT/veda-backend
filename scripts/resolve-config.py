"""Print resolved VEDA stack names and STAC Browser tag as KEY=VALUE lines.

This is intended to be appended to $GITHUB_ENV from CI:

    PYTHONPATH=. uv run python scripts/resolve-config.py >> "$GITHUB_ENV"

Run from the repo root with PYTHONPATH=. so that `config.py` is importable.

Prefers STAC_BROWSER_TAG from the environment (set from AWS secrets) and
falls back to the default configured in pydantic settings.
"""

import os

from config import veda_app_settings

sb_version_tag = os.getenv("STAC_BROWSER_TAG") or veda_app_settings.stac_browser_tag

if not sb_version_tag:
    raise RuntimeError(
        "STAC Browser tag is empty. "
        "Set STAC_BROWSER_TAG or configure stac_browser_tag in config."
    )

print(f"VEDA_BACKEND_STACK_NAME={veda_app_settings.veda_backend_stack_name}")
print(f"SB_STACK_NAME={veda_app_settings.stac_browser_stack_name}")
print(f"SB_VERSION_TAG={sb_version_tag}")
