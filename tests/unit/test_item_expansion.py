"""Item pattern expansion against the hub and every replica."""

from pathlib import Path

from beyond_local_file.discovery import item_names
from beyond_local_file.held import HELD_DIR
from beyond_local_file.model import ConfigProject, Mapping, translate_config_to_mapping_units


def _dirs(root: Path, *rels: str) -> None:
    for rel in rels:
        (root / rel).mkdir(parents=True, exist_ok=True)


def test_pattern_expands_on_hub_sorted(tmp_path: Path) -> None:
    """Both matching directories come back, sorted."""
    hub = tmp_path / "hub"
    _dirs(hub, "module-b/docs/adr", "module-a/docs/adr", "other/docs/adr")

    assert item_names(hub, ["module-*/docs/adr"]) == ["module-a/docs/adr", "module-b/docs/adr"]


def test_pattern_matches_target_only_item(tmp_path: Path) -> None:
    """A path present only on a replica becomes an item."""
    hub = tmp_path / "hub"
    replica = tmp_path / "replica"
    _dirs(hub, "module-a/docs/adr")
    _dirs(replica, "module-new/docs/adr")

    assert item_names(hub, ["module-*/docs/adr"], [replica]) == [
        "module-a/docs/adr",
        "module-new/docs/adr",
    ]


def test_pattern_union_dedupes_across_roots(tmp_path: Path) -> None:
    """The same item on hub and two replicas appears once."""
    hub = tmp_path / "hub"
    first = tmp_path / "first"
    second = tmp_path / "second"
    for root in (hub, first, second):
        _dirs(root, "module-a/docs/adr")

    assert item_names(hub, ["module-*/docs/adr"], [first, second]) == ["module-a/docs/adr"]


def test_literal_and_pattern_keep_entry_order_and_dedupe(tmp_path: Path) -> None:
    """Yaml order is kept; an item produced twice keeps its first position."""
    hub = tmp_path / "hub"
    _dirs(hub, "module-a/docs/adr", "module-b/docs/adr")

    names = item_names(hub, ["z-literal", "module-b/docs/adr", "module-*/docs/adr", "a-literal"])

    assert names == ["z-literal", "module-b/docs/adr", "module-a/docs/adr", "a-literal"]


def test_zero_matches_yield_nothing_but_literal_missing_stays(tmp_path: Path) -> None:
    """A pattern without matches adds no name; a missing literal is kept."""
    hub = tmp_path / "hub"
    _dirs(hub, "module-a")

    assert item_names(hub, ["module-*/docs/adr", "missing.md"]) == ["missing.md"]


def test_star_matches_dot_directories_and_never_held(tmp_path: Path) -> None:
    """``*`` matches dot directories; the held-copy directory is skipped."""
    hub = tmp_path / "hub"
    _dirs(hub, ".kiro/adr", "plain/adr", f"{HELD_DIR}/adr")

    assert item_names(hub, ["*/adr"]) == [".kiro/adr", "plain/adr"]


def test_intermediate_symlink_not_followed_final_symlink_matches(tmp_path: Path) -> None:
    """A symlinked intermediate directory is skipped; a final symlink is an item."""
    hub = tmp_path / "hub"
    _dirs(hub, "module-real/docs/adr")
    (hub / "module-link").symlink_to(hub / "module-real", target_is_directory=True)

    assert item_names(hub, ["module-*/docs/adr"]) == ["module-real/docs/adr"]

    (hub / "module-real" / "GLOSSARY.md").symlink_to(hub / "elsewhere.md")
    assert item_names(hub, ["module-*/GLOSSARY.md"]) == ["module-real/GLOSSARY.md"]


def test_final_segment_matches_file_and_directory(tmp_path: Path) -> None:
    """The final segment matches a file and a directory alike."""
    hub = tmp_path / "hub"
    _dirs(hub, "module-a/GLOSSARY.md", "module-b")
    (hub / "module-b" / "GLOSSARY.md").write_text("g")

    assert item_names(hub, ["module-*/GLOSSARY.md"]) == ["module-a/GLOSSARY.md", "module-b/GLOSSARY.md"]


def test_fixed_depth(tmp_path: Path) -> None:
    """``*/adr`` does not match ``a/b/adr``."""
    hub = tmp_path / "hub"
    _dirs(hub, "a/b/adr", "c/adr")

    assert item_names(hub, ["*/adr"]) == ["c/adr"]


def test_missing_roots_are_not_errors(tmp_path: Path) -> None:
    """Missing hub, replica, and intermediate directories yield nothing."""
    hub = tmp_path / "missing-hub"
    replica = tmp_path / "missing-replica"
    plain_file = tmp_path / "file"
    plain_file.write_text("x")

    assert item_names(hub, ["module-*/adr"], [replica, plain_file]) == []


def test_multi_star_segment(tmp_path: Path) -> None:
    """A segment with several stars matches whole names."""
    hub = tmp_path / "hub"
    _dirs(hub, "a-uc-b/x", "a-b/x")

    assert item_names(hub, ["*-uc-*/x"]) == ["a-uc-b/x"]


def test_sync_all_ignores_replicas(tmp_path: Path) -> None:
    """Sync-all lists only the hub."""
    hub = tmp_path / "hub"
    replica = tmp_path / "replica"
    _dirs(hub, "a")
    _dirs(replica, "b")

    assert item_names(hub, None, [replica]) == ["a"]


def test_mapping_units_carry_all_mapping_targets(tmp_path: Path) -> None:
    """Every unit of one mapping lists both targets."""
    first = tmp_path / "t1"
    second = tmp_path / "t2"
    projects = {
        "p": ConfigProject(
            managed_project_name="p",
            managed_project_path=tmp_path / "p",
            mappings=[Mapping(targets=[first, second], subpaths=["m-*/adr"])],
        )
    }

    units = translate_config_to_mapping_units(projects)

    assert [unit.mapping_targets for unit in units] == [(first, second), (first, second)]


def test_pattern_expands_from_hub_and_every_mapping_target(tmp_path: Path) -> None:
    """Names come from the hub and from every target of the mapping."""
    hub = tmp_path / "hub"
    first = tmp_path / "t1"
    second = tmp_path / "t2"
    _dirs(hub, "module-a/docs/adr")
    _dirs(second, "module-b/docs/adr")

    assert item_names(hub, ["module-*/docs/adr"], [first, second]) == ["module-a/docs/adr", "module-b/docs/adr"]
