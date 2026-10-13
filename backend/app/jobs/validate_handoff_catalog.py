"""Read-only validation of the offline teaching/evaluation navigation catalog."""

from __future__ import annotations

from app.services.knowledge.handoff_catalog import validate_catalog


def main() -> int:
    catalog = validate_catalog()
    uses = {
        role: sum(item["runtime_use"] == role for item in catalog["items"])
        for role in ("importable", "authoring_only", "evaluation_only")
    }
    print(f"Catalog {catalog['catalog_version']}: {len(catalog['items'])} items; {uses}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
