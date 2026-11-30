"""Static overlap check and contribution owner with item patterns."""

from pathlib import Path

from beyond_local_file import item_pattern
from beyond_local_file.contribution import (
    contribution_owner,
    echo_item_path_overlaps,
    find_item_path_overlaps,
    format_item_overlap,
    item_paths_overlap,
)
from beyond_local_file.model.config import ConfigProject, Mapping


def _project(tmp_path: Path, name: str, *mappings: Mapping, make_hub: bool = False) -> ConfigProject:
    hub = tmp_path / name
    if make_hub:
        hub.mkdir()
    return ConfigProject(managed_project_name=name, managed_project_path=hub, mappings=list(mappings))


def _projects(*projects: ConfigProject) -> dict[str, ConfigProject]:
    return {project.managed_project_name: project for project in projects}


def test_item_paths_overlap_handles_patterns() -> None:
    """Pattern entries overlap by static intersection; literals keep the prefix rule."""
    assert item_paths_overlap("module-*", "module-uc/docs/adr")
    assert item_paths_overlap("module-*/adr", "module-device/adr")
    assert not item_paths_overlap("module-*/adr", "other/adr")
    assert not item_paths_overlap("a-*/x", "b-*/x")


def test_three_entries_in_one_mapping_overlap_pairwise(tmp_path: Path) -> None:
    """`*/adr`, `uc-*/adr` and `*c*/adr` collide in every pair, each with a witness."""
    target = tmp_path / "target"
    entries = ["*/adr", "uc-*/adr", "*c*/adr"]
    projects = _projects(_project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=entries)))

    overlaps = find_item_path_overlaps(projects)

    assert [(o.item_a, o.item_b) for o in overlaps] == [
        ("*/adr", "*c*/adr"),
        ("*/adr", "uc-*/adr"),
        ("uc-*/adr", "*c*/adr"),
    ]
    for overlap in overlaps:
        assert overlap.witness is not None
        assert item_pattern.matches(overlap.item_a, overlap.witness)
        assert item_pattern.matches(overlap.item_b, overlap.witness)
        assert "(both match '" in format_item_overlap(overlap)


def test_hub_contents_are_irrelevant(tmp_path: Path) -> None:
    """The result is the same with no hub dir, an empty hub dir, and a populated hub."""
    target = tmp_path / "target"
    entries = ["*/adr", "uc-*/adr"]

    def result(make_hub: bool) -> list[tuple[str, str, str | None]]:
        root = tmp_path / ("with" if make_hub else "without")
        root.mkdir(exist_ok=True)
        mapping = Mapping(targets=[target], subpaths=entries)
        projects = _projects(_project(root, "proj-a", mapping, make_hub=make_hub))
        if make_hub:
            (root / "proj-a" / "unrelated").mkdir()
        return [(o.item_a, o.item_b, o.witness) for o in find_item_path_overlaps(projects)]

    assert result(make_hub=False) == result(make_hub=True)
    assert len(result(make_hub=False)) == 1


def test_pattern_vs_literal_on_same_target_names_both_projects(tmp_path: Path) -> None:
    """A pattern in one project and a matching literal in another collide on one target."""
    target = tmp_path / "target"
    projects = _projects(
        _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=["module-*/adr"])),
        _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=["module-device/adr"])),
    )

    overlaps = find_item_path_overlaps(projects)

    assert len(overlaps) == 1
    assert (overlaps[0].project_a, overlaps[0].item_a) == ("proj-a", "module-*/adr")
    assert (overlaps[0].project_b, overlaps[0].item_b) == ("proj-b", "module-device/adr")
    assert overlaps[0].witness == "module-device/adr"


def test_pattern_vs_literal_on_different_targets_do_not_interact(tmp_path: Path) -> None:
    """Entries feeding different targets never collide."""
    projects = _projects(
        _project(tmp_path, "proj-a", Mapping(targets=[tmp_path / "t1"], subpaths=["module-*/adr"])),
        _project(tmp_path, "proj-b", Mapping(targets=[tmp_path / "t2"], subpaths=["module-device/adr"])),
    )

    assert find_item_path_overlaps(projects) == []


def test_pattern_prefix_rule_and_disjoint_patterns(tmp_path: Path) -> None:
    """A shallow pattern collides with a deeper literal under it; disjoint ones do not."""
    target = tmp_path / "target"

    def overlaps(entry_a: str, entry_b: str) -> int:
        projects = _projects(
            _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=[entry_a])),
            _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=[entry_b])),
        )
        return len(find_item_path_overlaps(projects))

    assert overlaps("module-*", "module-uc/docs/adr") == 1
    assert overlaps("module-*/adr", "other/adr") == 0
    assert overlaps("a-*/x", "b-*/x") == 0


def test_sync_all_hub_entry_overlaps_other_projects_pattern(tmp_path: Path) -> None:
    """A sync-all project contributes its present top-level names as concrete entries."""
    target = tmp_path / "target"
    sync_all = _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=None), make_hub=True)
    (tmp_path / "proj-a" / "module-x").mkdir()
    selective = _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=["module-*/adr"]))

    overlaps = find_item_path_overlaps(_projects(sync_all, selective))

    assert [(o.project_a, o.item_a, o.project_b, o.item_b) for o in overlaps] == [
        ("proj-a", "module-x", "proj-b", "module-*/adr"),
    ]


def test_two_literals_keep_todays_message_without_witness_suffix(tmp_path: Path) -> None:
    """Literal-only overlaps render the unchanged text."""
    target = tmp_path / "target"
    projects = _projects(
        _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=["local-file"])),
        _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=["local-file/devops/k8s.md"])),
    )

    (overlap,) = find_item_path_overlaps(projects)

    assert format_item_overlap(overlap) == (
        f"overlapping items on {target.resolve()}: proj-a 'local-file' and proj-b 'local-file/devops/k8s.md'"
    )


def test_pattern_message_appends_witness(tmp_path: Path) -> None:
    """A pattern overlap names a path both entries match."""
    target = tmp_path / "target"
    projects = _projects(
        _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=["module-*/adr"])),
        _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=["module-device/adr"])),
    )

    (overlap,) = find_item_path_overlaps(projects)

    assert format_item_overlap(overlap) == (
        f"overlapping items on {target.resolve()}: proj-a 'module-*/adr' and proj-b 'module-device/adr'"
        " (both match 'module-device/adr')"
    )


def test_echo_prints_error_line_and_returns_true(tmp_path: Path, capsys) -> None:
    """The echo helper prints one Error line per overlap."""
    target = tmp_path / "target"
    projects = _projects(_project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=["a-*/x", "a-b/x"])))

    assert echo_item_path_overlaps(projects) is True

    assert capsys.readouterr().out == (
        f"Error: overlapping items on {target.resolve()}: proj-a 'a-*/x' and proj-a 'a-b/x' (both match 'a-b/x')\n"
    )


def test_same_pattern_in_two_mappings_overlaps_only_on_shared_target(tmp_path: Path) -> None:
    """Identical entry text in two mappings collides when they feed the same target."""
    shared = tmp_path / "shared"
    same = _project(
        tmp_path,
        "proj-a",
        Mapping(targets=[shared], subpaths=["module-*/adr"]),
        Mapping(targets=[shared], subpaths=["module-*/adr"]),
    )
    different = _project(
        tmp_path,
        "proj-b",
        Mapping(targets=[tmp_path / "t1"], subpaths=["module-*/adr"]),
        Mapping(targets=[tmp_path / "t2"], subpaths=["module-*/adr"]),
    )

    assert len(find_item_path_overlaps(_projects(same))) == 1
    assert find_item_path_overlaps(_projects(different)) == []


def test_owner_resolves_pattern_path_missing_from_hub(tmp_path: Path) -> None:
    """A path under a pattern match owns by entry even when the hub lacks it."""
    target = tmp_path / "target"
    owner = _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=["module-*/docs/adr"]))
    other = _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=["README.md"]))
    projects = _projects(owner, other)

    assert contribution_owner(projects, target, "module-new/docs/adr/0001.md") is owner
    assert contribution_owner(projects, target, "other/docs/adr/0001.md") is None
    assert contribution_owner(projects, target, "README.md") is other


def test_owner_is_none_when_two_projects_cover_the_path(tmp_path: Path) -> None:
    """Ambiguous ownership resolves to None."""
    target = tmp_path / "target"
    projects = _projects(
        _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=["module-*/docs"])),
        _project(tmp_path, "proj-b", Mapping(targets=[target], subpaths=["module-new/docs/adr"])),
    )

    assert contribution_owner(projects, target, "module-new/docs/adr/0001.md") is None


def test_owner_of_sync_all_project_uses_present_hub_names(tmp_path: Path) -> None:
    """Sync-all ownership still follows the present top-level hub names."""
    target = tmp_path / "target"
    sync_all = _project(tmp_path, "proj-a", Mapping(targets=[target], subpaths=None), make_hub=True)
    (tmp_path / "proj-a" / "notes").mkdir()

    projects = _projects(sync_all)

    assert contribution_owner(projects, target, "notes/a.md") is sync_all
    assert contribution_owner(projects, target, "missing/a.md") is None
