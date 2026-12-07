from __future__ import annotations

import argparse

from physical_ai_ops.core.config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Physical AI Ops Phase 1 pipeline runner")
    parser.add_argument(
        "--backend",
        choices=["local", "azure"],
        default=None,
        help="Override BACKEND_MODE",
    )
    args = parser.parse_args()
    settings = Settings()
    mode = args.backend or settings.backend_mode
    print(
        f"[physical-ai-ops] backend={mode} "
        f"provider={settings.diagnostics_provider} "
        f"l1={settings.level1_deployment} l2={settings.level2_deployment}"
    )


if __name__ == "__main__":
    main()
