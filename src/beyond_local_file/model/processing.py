"""Mapping-unit models after config translation.

Each MappingUnit is one managed project x one target for one mapping.
Item names come from item discovery.
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass
class MappingUnit:
    """One project-to-target mapping for execution.

    A ConfigProject with M mappings and N total targets becomes M*N MappingUnits.
    Each MappingUnit represents one specific (project, mapping, target) combination.

    Attributes:
        managed_project_name: Original project name from configuration.
        managed_project_path: Absolute path to the managed project directory.
        target_project_path: Single target path for this mapping unit.
        subpaths: Declared selective names, or ``None`` for sync-all.
        display_name: Computed display name with suffix for output.
        mapping_index: Which mapping this unit comes from (0-based).
        target_index: Which target within the mapping (0-based).
        mapping_targets: Every target of this unit's mapping, in mapping order.
            Item patterns expand against the hub and these roots.

    Display name format:
        - Single mapping, single target:   "project"
        - Multiple mappings, single target each: "project#1", "project#2"
        - Single mapping, multiple targets: "project#1-1", "project#1-2"
        - Multiple mappings, multiple targets: "project#1-1", "project#1-2", "project#2-1"
        - Padding: Use zero-padding when any index >= 10 (e.g., "project#01", "project#01-01")

    Examples:
        my-project:
          - /target1              → "my-project#1"
          - /target2              → "my-project#2"

        my-project:
          - target: [/t1, /t2]    → "my-project#1-1", "my-project#1-2"

        my-project:
          - /target1              → "my-project#1"
          - target: [/t2, /t3]    → "my-project#2-1", "my-project#2-2"
    """

    managed_project_name: str
    managed_project_path: Path
    target_project_path: Path
    subpaths: list[str] | None
    display_name: str
    mapping_index: int
    target_index: int
    mapping_targets: tuple[Path, ...] = ()
