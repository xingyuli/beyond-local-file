"""Pattern add planning: owner resolution and consumed literal entries."""

from pathlib import Path

from beyond_local_file.model.config import ConfigProject, Mapping
from beyond_local_file.operations.pattern_add import (
    PatternAddPlan,
    PatternAddRefusal,
    PatternAlreadyDeclared,
    PatternExtra,
    RefusalKind,
    plan_pattern_add,
)


def _target(tmp_path: Path) -> Path:
    """Create the target project directory."""
    target = tmp_path / "target"
    target.mkdir()
    return target


def _hub(tmp_path: Path, name: str, *mappings: Mapping) -> ConfigProject:
    """Create a managed project directory and its configuration."""
    path = tmp_path / name
    path.mkdir()
    return ConfigProject(managed_project_name=name, managed_project_path=path, mappings=list(mappings))


def test_plan_names_owner_and_consumed_literals(tmp_path: Path) -> None:
    """The one selective mapping on the target owns the pattern and loses the literals it matches."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[target], subpaths=["module-uc/docs/adr", "module-device/docs/adr", ".vscode"]),
    )

    plan = plan_pattern_add({"docs-hub": hub}, target, "module-*/docs/adr")

    assert isinstance(plan, PatternAddPlan)
    assert plan.project_name == "docs-hub"
    assert plan.mapping_index == 0
    assert plan.pattern == "module-*/docs/adr"
    assert plan.consumed == ("module-uc/docs/adr", "module-device/docs/adr")


def test_pattern_without_star_is_refused_as_invalid(tmp_path: Path) -> None:
    """A literal path is not an item pattern, so the request is refused as invalid."""
    target = _target(tmp_path)
    hub = _hub(tmp_path, "docs-hub", Mapping(targets=[target], subpaths=["module-uc/docs/adr"]))

    outcome = plan_pattern_add({"docs-hub": hub}, target, "module-uc/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.INVALID_PATTERN,
        "Error: 'module-uc/docs/adr' is not an item pattern: it contains no '*'.",
    )


def test_malformed_pattern_is_refused_with_the_validation_reason(tmp_path: Path) -> None:
    """A pattern whose last segment is only '*' is refused with the reason item pattern validation gives."""
    target = _target(tmp_path)
    hub = _hub(tmp_path, "docs-hub", Mapping(targets=[target], subpaths=["docs/adr"]))

    outcome = plan_pattern_add({"docs-hub": hub}, target, "docs/*")

    assert outcome == PatternAddRefusal(
        RefusalKind.INVALID_PATTERN,
        "Error: invalid item pattern 'docs/*': the last segment of an item pattern must not be only '*'",
    )


def test_pattern_already_listed_in_a_mapping_is_reported_as_declared(tmp_path: Path) -> None:
    """A mapping that already lists the pattern is reported, even when literals the pattern matches remain."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[target], subpaths=[".vscode"]),
        Mapping(targets=[target], subpaths=["module-*/docs/adr", "module-uc/docs/adr"]),
    )

    outcome = plan_pattern_add({"docs-hub": hub}, target, "module-*/docs/adr")

    assert outcome == PatternAlreadyDeclared("docs-hub", 1, "module-*/docs/adr")


def test_pattern_matching_no_literal_is_refused(tmp_path: Path) -> None:
    """Neither a sync-all mapping nor a deeper literal gives the pattern anything to replace."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[target], subpaths=None),
        Mapping(targets=[target], subpaths=["module-uc/docs/adr/0001.md", ".vscode"]),
    )
    (hub.managed_project_path / "module-uc" / "docs" / "adr").mkdir(parents=True)

    outcome = plan_pattern_add({"docs-hub": hub}, target, "module-*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.NO_MATCH,
        f"Error: no entry declared for {target} matches module-*/docs/adr.\n"
        "`pattern add` replaces declared entries with a pattern. "
        "To declare a new pattern, edit the mapping file and run `blf daemon reload`.",
    )


def test_pattern_matching_literals_of_two_projects_is_refused(tmp_path: Path) -> None:
    """Literals of two managed projects on the target leave no single owner for the pattern."""
    target = _target(tmp_path)
    hub_a = _hub(tmp_path, "a-hub", Mapping(targets=[target], subpaths=["module-uc/docs/adr"]))
    hub_b = _hub(tmp_path, "b-hub", Mapping(targets=[target], subpaths=["module-x/docs/adr"]))

    outcome = plan_pattern_add({"b-hub": hub_b, "a-hub": hub_a}, target, "module-*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.SEVERAL_OWNERS,
        f"Error: 'module-*/docs/adr' matches entries of more than one mapping on {target}: "
        "a-hub mapping 1 (module-uc/docs/adr); b-hub mapping 1 (module-x/docs/adr). "
        "One mapping must own the pattern. Narrow the pattern.",
    )


def test_pattern_matching_literals_of_two_mappings_of_one_project_is_refused(tmp_path: Path) -> None:
    """Two mappings of one managed project on the target are two owners, listed by 1-based mapping number."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "a-hub",
        Mapping(targets=[target], subpaths=["module-uc/docs/adr", ".vscode"]),
        Mapping(targets=[target], subpaths=["module-x/docs/adr"]),
    )

    outcome = plan_pattern_add({"a-hub": hub}, target, "module-*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.SEVERAL_OWNERS,
        f"Error: 'module-*/docs/adr' matches entries of more than one mapping on {target}: "
        "a-hub mapping 1 (module-uc/docs/adr); a-hub mapping 2 (module-x/docs/adr). "
        "One mapping must own the pattern. Narrow the pattern.",
    )


def test_pattern_overlapping_another_pattern_of_the_mapping_is_refused(tmp_path: Path) -> None:
    """An item pattern left in the owning mapping that can match the same paths blocks the new pattern."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[target], subpaths=["module-uc/docs/adr", "*/docs/adr"]),
    )

    outcome = plan_pattern_add({"docs-hub": hub}, target, "module-u*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.OVERLAP,
        "Error: 'module-u*/docs/adr' overlaps '*/docs/adr' in docs-hub (both match 'module-uu/docs/adr'). "
        "Remove or narrow one of them.",
    )


def test_pattern_overlapping_a_deeper_literal_that_it_does_not_consume_is_refused(tmp_path: Path) -> None:
    """A literal that sits under a path the pattern matches is kept, so it overlaps the pattern."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[target], subpaths=["module-uc/docs/adr", "module-new/docs/adr/0001.md"]),
    )

    outcome = plan_pattern_add({"docs-hub": hub}, target, "module-*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.OVERLAP,
        "Error: 'module-*/docs/adr' overlaps 'module-new/docs/adr/0001.md' in docs-hub "
        "(both match 'module-new/docs/adr'). Remove or narrow one of them.",
    )


def test_pattern_overlapping_an_entry_of_another_project_is_refused(tmp_path: Path) -> None:
    """An entry of a different managed project on the target counts, and the refusal names that project."""
    target = _target(tmp_path)
    hub_a = _hub(tmp_path, "a-hub", Mapping(targets=[target], subpaths=["module-uc/docs/adr"]))
    hub_b = _hub(tmp_path, "b-hub", Mapping(targets=[target], subpaths=["module-x/docs"]))

    outcome = plan_pattern_add({"a-hub": hub_a, "b-hub": hub_b}, target, "module-*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.OVERLAP,
        "Error: 'module-*/docs/adr' overlaps 'module-x/docs' in b-hub (both match 'module-x/docs'). "
        "Remove or narrow one of them.",
    )


def test_pattern_overlapping_an_entry_of_another_mapping_of_the_owner_project_is_refused(tmp_path: Path) -> None:
    """An entry in a second mapping of the owning project, on the same target, also blocks the pattern."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[target], subpaths=["module-uc/docs/adr"]),
        Mapping(targets=[target], subpaths=["module-x/docs"]),
    )

    outcome = plan_pattern_add({"docs-hub": hub}, target, "module-*/docs/adr")

    assert outcome == PatternAddRefusal(
        RefusalKind.OVERLAP,
        "Error: 'module-*/docs/adr' overlaps 'module-x/docs' in docs-hub (both match 'module-x/docs'). "
        "Remove or narrow one of them.",
    )


def _make_item(root: Path, name: str) -> None:
    """Create a directory item with one file under *root*."""
    item = root / name
    item.mkdir(parents=True)
    (item / "0001.md").write_text("adr\n")


def test_consumed_entry_present_on_no_replica_is_absent(tmp_path: Path) -> None:
    """An entry found on neither the hub nor a target is listed as absent, and stays consumed."""
    target = _target(tmp_path)
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(
            targets=[target],
            subpaths=["module-uc/docs/adr", "module-device/docs/adr", "module-old/docs/adr"],
        ),
    )
    _make_item(hub.managed_project_path, "module-uc/docs/adr")
    _make_item(target, "module-uc/docs/adr")
    _make_item(hub.managed_project_path, "module-device/docs/adr")

    plan = plan_pattern_add({"docs-hub": hub}, target, "module-*/docs/adr")

    assert isinstance(plan, PatternAddPlan)
    assert plan.consumed == ("module-uc/docs/adr", "module-device/docs/adr", "module-old/docs/adr")
    assert plan.absent == ("module-old/docs/adr",)


def test_items_the_pattern_matches_on_a_replica_but_nobody_declares_are_extras(tmp_path: Path) -> None:
    """Undeclared matches on the hub and on any target of the mapping are extras, each naming where it sits."""
    app = tmp_path / "app"
    app_fork = tmp_path / "app-fork"
    app.mkdir()
    app_fork.mkdir()
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[app, app_fork], subpaths=["module-uc/docs/adr"]),
    )
    hub_root = hub.managed_project_path
    _make_item(hub_root, "module-uc/docs/adr")
    _make_item(hub_root, "module-also/docs/adr")
    _make_item(app_fork, "module-new/docs/adr")

    plan = plan_pattern_add({"docs-hub": hub}, app, "module-*/docs/adr")

    assert isinstance(plan, PatternAddPlan)
    assert plan.extras == (
        PatternExtra("module-also/docs/adr", (hub_root,)),
        PatternExtra("module-new/docs/adr", (app_fork,)),
    )
    assert plan.absent == ()


def test_extra_lists_the_replicas_that_hold_it_hub_first_then_targets_in_declared_order(tmp_path: Path) -> None:
    """found_on follows the replica order hub, then the mapping's targets as declared, not name order."""
    app = tmp_path / "app"
    app_fork = tmp_path / "app-fork"
    app.mkdir()
    app_fork.mkdir()
    hub = _hub(
        tmp_path,
        "docs-hub",
        Mapping(targets=[app_fork, app], subpaths=["module-uc/docs/adr"]),
    )
    hub_root = hub.managed_project_path
    _make_item(hub_root, "module-uc/docs/adr")
    _make_item(hub_root, "module-new/docs/adr")
    _make_item(app_fork, "module-new/docs/adr")
    _make_item(app, "module-shared/docs/adr")
    _make_item(app_fork, "module-shared/docs/adr")

    plan = plan_pattern_add({"docs-hub": hub}, app, "module-*/docs/adr")

    assert isinstance(plan, PatternAddPlan)
    assert plan.extras == (
        PatternExtra("module-new/docs/adr", (hub_root, app_fork)),
        PatternExtra("module-shared/docs/adr", (app_fork, app)),
    )


def test_consumed_entries_and_held_copies_are_not_extras(tmp_path: Path) -> None:
    """A declared literal the pattern consumes and the held-copy directory never count as extras."""
    target = _target(tmp_path)
    hub = _hub(tmp_path, "docs-hub", Mapping(targets=[target], subpaths=["module-uc/docs/adr"]))
    hub_root = hub.managed_project_path
    _make_item(hub_root, "module-uc/docs/adr")
    _make_item(target, "module-uc/docs/adr")
    _make_item(hub_root, ".blf-held/docs/adr")

    plan = plan_pattern_add({"docs-hub": hub}, target, "*/docs/adr")

    assert isinstance(plan, PatternAddPlan)
    assert plan.consumed == ("module-uc/docs/adr",)
    assert plan.extras == ()
