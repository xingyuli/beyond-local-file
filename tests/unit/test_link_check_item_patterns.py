"""link check keeps one row per matched item and names the item pattern that supplied it."""

from pathlib import Path

from beyond_local_file.model.config import ConfigProject, Mapping
from beyond_local_file.operations.link_check import CopyCheckDetails, LinkCheckResult, check
from beyond_local_file.operations.result import CheckResult, CheckRow, from_ipc, render, to_ipc
from beyond_local_file.options import OutputFormat

PATTERN = "module-*/docs/adr"
LABEL_A = "module-a/docs/adr (pattern 'module-*/docs/adr')"
LABEL_B = "module-b/docs/adr (pattern 'module-*/docs/adr')"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _projects(hub: Path, target: Path, subpaths: list[str] | None) -> dict[str, ConfigProject]:
    return {
        "team-kit": ConfigProject(
            managed_project_name="team-kit",
            managed_project_path=hub,
            mappings=[Mapping(targets=[target], subpaths=subpaths)],
        )
    }


def _pattern_workspace(tmp_path: Path) -> tuple[Path, Path]:
    """Hub with two pattern matches and one literal item, all projected identically."""
    hub = tmp_path / "team-kit"
    target = tmp_path / "target"
    target.mkdir()
    for root in (hub, target):
        _write(root, ".vscode/settings.json", "{}")
        _write(root, "module-a/docs/adr/0001.md", "adr a")
        _write(root, "module-b/docs/adr/0001.md", "adr b")
    return hub, target


def _verbose(projects: dict[str, ConfigProject]) -> str:
    return render(check(projects, None, extra_exclude=False, output_format=OutputFormat.VERBOSE))


def test_each_matched_item_gets_its_own_row_labelled_with_the_pattern(tmp_path: Path) -> None:
    """Two matches give two labelled entries; the literal item next to them stays unlabelled."""
    hub, target = _pattern_workspace(tmp_path)

    result = check(
        _projects(hub, target, [".vscode", PATTERN]),
        None,
        extra_exclude=False,
        output_format=OutputFormat.VERBOSE,
    )

    copy = result.rows[0].copy
    assert copy is not None
    assert copy.exists == [".vscode", "module-a/docs/adr", "module-b/docs/adr"]
    assert copy.patterns == {"module-a/docs/adr": PATTERN, "module-b/docs/adr": PATTERN}
    lines = render(result).splitlines()
    assert "  ✓ .vscode (in sync)" in lines
    assert f"  ✓ {LABEL_A} (in sync)" in lines
    assert f"  ✓ {LABEL_B} (in sync)" in lines


def test_a_differing_item_shows_its_own_status_while_the_other_stays_in_sync(tmp_path: Path) -> None:
    """Bytes are compared per item: one mismatching match does not drag the other down."""
    hub, target = _pattern_workspace(tmp_path)
    _write(target, "module-b/docs/adr/0001.md", "edited on the target")

    result = check(
        _projects(hub, target, [PATTERN]),
        None,
        extra_exclude=False,
        output_format=OutputFormat.VERBOSE,
    )

    copy = result.rows[0].copy
    assert copy is not None
    assert copy.details.in_sync == ["module-a/docs/adr"]
    assert copy.details.mismatched == ["module-b/docs/adr"]
    lines = render(result).splitlines()
    assert f"  ✓ {LABEL_A} (in sync)" in lines
    assert f"  ⚠ {LABEL_B} (mismatch)" in lines


def test_an_item_only_on_a_target_is_listed_with_the_label_and_the_existing_status(tmp_path: Path) -> None:
    """Adoption pending: a match that exists only on the target reports a mismatch, as a literal would."""
    hub = tmp_path / "team-kit"
    target = tmp_path / "target"
    _write(hub, "module-a/docs/adr/0001.md", "adr a")
    _write(target, "module-a/docs/adr/0001.md", "adr a")
    _write(target, "module-c/docs/adr/0001.md", "only on the target")

    result = check(
        _projects(hub, target, [PATTERN]),
        None,
        extra_exclude=False,
        output_format=OutputFormat.VERBOSE,
    )

    copy = result.rows[0].copy
    assert copy is not None
    assert copy.details.in_sync == ["module-a/docs/adr"]
    assert copy.details.mismatched == ["module-c/docs/adr"]
    assert copy.patterns == {"module-a/docs/adr": PATTERN, "module-c/docs/adr": PATTERN}
    assert "  ⚠ module-c/docs/adr (pattern 'module-*/docs/adr') (mismatch)" in render(result).splitlines()


def test_a_match_missing_on_the_target_is_listed_missing_with_the_label(tmp_path: Path) -> None:
    """A hub match not yet projected sits under Missing with its label."""
    hub, target = _pattern_workspace(tmp_path)
    (target / "module-b/docs/adr/0001.md").unlink()
    (target / "module-b/docs/adr").rmdir()
    (target / "module-b/docs").rmdir()
    (target / "module-b").rmdir()

    output = _verbose(_projects(hub, target, [PATTERN]))

    assert f"    ✗ {LABEL_B}" in output.splitlines()


def _write_exclude(target: Path, entries: list[str]) -> None:
    _write(target, ".git/info/exclude", "\n".join(entries) + "\n")


def test_pattern_yielded_items_count_as_expected_git_exclude_entries(tmp_path: Path) -> None:
    """Both matched items are expected entries; the pattern text itself never is."""
    hub, target = _pattern_workspace(tmp_path)
    _write_exclude(target, ["module-a/docs/adr", "module-b/docs/adr"])

    git = (
        check(_projects(hub, target, [PATTERN]), None, extra_exclude=False, output_format=OutputFormat.VERBOSE)
        .rows[0]
        .git
    )

    assert git is not None
    assert git.present == {"module-a/docs/adr", "module-b/docs/adr"}
    assert git.missing == set()
    assert git.extra == set()


def test_a_missing_exclude_entry_for_a_match_is_reported_by_item_name(tmp_path: Path) -> None:
    """Dropping one entry reports that item, not the pattern, as missing."""
    hub, target = _pattern_workspace(tmp_path)
    _write_exclude(target, ["module-a/docs/adr"])

    result = check(_projects(hub, target, [PATTERN]), None, extra_exclude=False, output_format=OutputFormat.VERBOSE)

    git = result.rows[0].git
    assert git is not None
    assert git.missing == {"module-b/docs/adr"}
    assert PATTERN not in git.present | git.missing
    lines = render(result).splitlines()
    assert "    ✗ module-b/docs/adr" in lines
    assert not any("pattern" in line for line in lines if line.startswith("    ✗"))


def _expected_verbose(target: Path, sync_lines: list[str]) -> str:
    header = f"\nChecking team-kit -> {target}\n{'=' * 60}\n"
    return (
        header
        + "\nCopy Status: ✓\n\nCopy Sync Status:\n"
        + "".join(f"{line}\n" for line in sync_lines)
        + ("\nTarget is not a git repository\n")
    )


def test_literal_and_sync_all_output_is_unchanged(tmp_path: Path) -> None:
    """Without an item pattern the verbose transcript carries no label."""
    hub, target = _pattern_workspace(tmp_path)

    literal = _verbose(_projects(hub, target, [".vscode", "module-a/docs/adr"]))
    sync_all = _verbose(_projects(hub, target, None))

    assert literal == _expected_verbose(target, ["  ✓ .vscode (in sync)", "  ✓ module-a/docs/adr (in sync)"])
    assert sync_all == _expected_verbose(
        target, ["  ✓ .vscode (in sync)", "  ✓ module-a (in sync)", "  ✓ module-b (in sync)"]
    )


def test_table_has_no_item_names_so_it_is_unchanged_by_patterns(tmp_path: Path) -> None:
    """The compact table counts problems per mapping unit and never prints item names or labels."""
    hub, target = _pattern_workspace(tmp_path)
    _write(target, "module-b/docs/adr/0001.md", "edited on the target")
    projects = _projects(hub, target, [PATTERN])

    table = render(check(projects, None, extra_exclude=False, output_format=OutputFormat.TABLE))

    assert "✗ (1 mismatch)" in table
    assert "pattern" not in table
    assert "module-b" not in table


def _result_with_copy(copy: LinkCheckResult) -> CheckResult:
    row = CheckRow(project_name="team-kit", target_path="/tmp/target", skip=None, copy=copy, git=None)
    return CheckResult(
        exit_code=0, extra_exclude=False, output_format=OutputFormat.VERBOSE, rows=(row,), not_found=None
    )


def test_pattern_labels_survive_the_ipc_round_trip() -> None:
    """The client rebuilds the labels, and the rendered transcript matches the daemon's."""
    result = _result_with_copy(
        LinkCheckResult(
            exists=["module-a/docs/adr"],
            details=CopyCheckDetails(in_sync=["module-a/docs/adr"]),
            patterns={"module-a/docs/adr": PATTERN},
        )
    )

    payload = to_ipc(result)

    assert payload["rows"][0]["copy"]["patterns"] == {"module-a/docs/adr": PATTERN}
    assert from_ipc(payload) == result
    assert render(from_ipc(payload)) == render(result)
    assert f"  ✓ {LABEL_A} (in sync)" in render(from_ipc(payload)).splitlines()


def test_a_payload_without_labels_still_parses_and_literal_payloads_omit_the_field() -> None:
    """Old payloads have no ``patterns``; a result with no labels sends none."""
    result = _result_with_copy(LinkCheckResult(exists=["a"], details=CopyCheckDetails(in_sync=["a"])))

    payload = to_ipc(result)

    assert "patterns" not in payload["rows"][0]["copy"]
    assert from_ipc(payload).rows[0].copy == LinkCheckResult(
        exists=["a"], details=CopyCheckDetails(in_sync=["a"]), patterns={}
    )
