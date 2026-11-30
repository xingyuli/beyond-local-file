"""Tests for ConfigUpdater's atomic item-pattern splice."""

from pathlib import Path
from unittest.mock import patch

import pytest

from beyond_local_file.config import Config, ConfigError, ConfigUpdater


def test_pattern_is_first_entry_and_consumed_lines_are_deleted(tmp_path: Path) -> None:
    """With no existing pattern, the pattern leads the list and only consumed lines go."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""# preserved header
managed:
  target: {target}
  subpath:
    - keep.txt
    - module-uc/docs/adr
    - module-device/docs/adr
    - .vscode

other: {tmp_path / "elsewhere"}
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert changed is True
    assert config_path.read_text() == (
        f"""# preserved header
managed:
  target: {target}
  subpath:
    - module-*/docs/adr
    - keep.txt
    - .vscode

other: {tmp_path / "elsewhere"}
"""
    )
    config = Config(config_path)
    config.load()
    mapping = config.get_config_projects()["managed"].mappings[0]
    assert mapping.subpaths == ["module-*/docs/adr", "keep.txt", ".vscode"]


def test_pattern_is_written_after_the_last_existing_pattern(tmp_path: Path) -> None:
    """The new pattern sits right after the last existing pattern, before literals."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - "*/GLOSSARY.md"
    - .vscode
    - module-uc/docs/adr
    - module-device/docs/adr
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - "*/GLOSSARY.md"
    - module-*/docs/adr
    - .vscode
"""
    )


def test_pattern_starting_with_star_is_written_double_quoted(tmp_path: Path) -> None:
    """A leading ``*`` would be a YAML alias, so the pattern is double-quoted."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - module-uc/docs/adr
    - module-device/docs/adr
    - .vscode
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - "*/docs/adr"
    - .vscode
"""
    )
    config = Config(config_path)
    config.load()
    assert config.get_config_projects()["managed"].mappings[0].subpaths == ["*/docs/adr", ".vscode"]


def test_pattern_not_starting_with_star_is_written_plain(tmp_path: Path) -> None:
    """A pattern whose first character is not ``*`` is written without quotes."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - module-uc/docs/adr
    - .vscode
"""
    )

    ConfigUpdater(config_path).add_item_pattern("managed", 0, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - module-*/docs/adr
    - .vscode
"""
    )


def test_only_the_selected_mapping_of_a_list_project_is_edited(tmp_path: Path) -> None:
    """With two mappings, index 1 edits the second and leaves the first's same-named entry."""
    first_target = tmp_path / "first"
    second_target = tmp_path / "second"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  - target: {first_target}
    subpath:
      - module-uc/docs/adr
      - .vscode

  - target: {second_target}
    subpath:
      - module-uc/docs/adr
      - module-device/docs/adr
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern(
        "managed", 1, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  - target: {first_target}
    subpath:
      - module-uc/docs/adr
      - .vscode

  - target: {second_target}
    subpath:
      - module-*/docs/adr
"""
    )


def test_consuming_every_entry_leaves_only_the_pattern(tmp_path: Path) -> None:
    """When every entry is consumed the list holds just the pattern, never ``[]``."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - module-uc/docs/adr
    - module-device/docs/adr

other: {tmp_path / "elsewhere"}
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - module-*/docs/adr

other: {tmp_path / "elsewhere"}
"""
    )


def test_scalar_subpath_becomes_a_block_list_holding_the_pattern(tmp_path: Path) -> None:
    """A consumed scalar ``subpath`` is rewritten as a block list at key indent plus two."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath: module-uc/docs/adr

other: {tmp_path / "elsewhere"}
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern("managed", 0, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - module-*/docs/adr

other: {tmp_path / "elsewhere"}
"""
    )
    config = Config(config_path)
    config.load()
    assert config.get_config_projects()["managed"].mappings[0].subpaths == ["module-*/docs/adr"]


def test_flow_style_subpath_list_is_refused_and_the_file_is_untouched(tmp_path: Path) -> None:
    """A flow-style list raises the documented ConfigError and leaves the file as it was."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"managed:\n  target: {target}\n  subpath: [module-uc/docs/adr, .vscode]\n")
    original = config_path.read_bytes()

    with pytest.raises(ConfigError) as raised:
        ConfigUpdater(config_path).add_item_pattern("managed", 0, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert str(raised.value) == (
        "Error: the subpath of project 'managed' mapping 1 is a flow-style list. "
        "Rewrite it as a block list, then run the command again."
    )
    assert config_path.read_bytes() == original


def test_trailing_comment_of_a_consumed_line_goes_and_other_comments_stay(tmp_path: Path) -> None:
    """A deleted line takes its trailing comment; full-line and kept-line comments stay."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    # architecture docs
    - module-uc/docs/adr  # uc
    - keep.txt  # kept
    - module-device/docs/adr  # device
    - .vscode
"""
    )

    ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    # architecture docs
    - module-*/docs/adr
    - keep.txt  # kept
    - .vscode
"""
    )


def test_full_line_comment_between_a_consumed_line_and_the_next_entry_stays(tmp_path: Path) -> None:
    """A comment line that follows a consumed entry is not deleted with it."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - module-uc/docs/adr
    # editor settings
    - .vscode
    - module-device/docs/adr
    # last note
"""
    )

    ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - module-*/docs/adr
    # editor settings
    - .vscode
    # last note
"""
    )


_ONE_LITERAL_BODY = "  target: {t}\n  subpath:\n    - module-uc/docs/adr\n"


@pytest.mark.parametrize(
    ("body", "project", "mapping_index", "consumed"),
    [
        pytest.param(
            _ONE_LITERAL_BODY,
            "managed",
            0,
            ["module-uc/docs/adr", "module-device/docs/adr"],
            id="consumed-entry-absent",
        ),
        pytest.param(_ONE_LITERAL_BODY, "unknown", 0, ["module-uc/docs/adr"], id="project-missing"),
        pytest.param("  target: {t}\n", "managed", 0, ["module-uc/docs/adr"], id="sync-all-mapping"),
        pytest.param(_ONE_LITERAL_BODY, "managed", 1, ["module-uc/docs/adr"], id="mapping-index-out-of-range"),
        pytest.param(
            "  - {t}\n  - target: {t}\n    subpath:\n      - module-uc/docs/adr\n",
            "managed",
            0,
            ["module-uc/docs/adr"],
            id="string-mapping-has-no-subpath",
        ),
        pytest.param(
            "  target: {t}\n  subpath: other.txt\n", "managed", 0, ["module-uc/docs/adr"], id="scalar-not-consumed"
        ),
        pytest.param(_ONE_LITERAL_BODY, "managed", 0, [], id="nothing-consumed"),
        pytest.param(" {t}\n", "managed", 0, ["module-uc/docs/adr"], id="project-is-a-string-mapping"),
    ],
)
def test_nothing_is_written_when_the_plan_no_longer_fits_the_file(
    tmp_path: Path, body: str, project: str, mapping_index: int, consumed: list[str]
) -> None:
    """A guard failure returns False and leaves the file bytes unchanged."""
    config_path = tmp_path / "config.yml"
    config_path.write_text("managed:\n" + body.format(t=tmp_path / "target"))
    original = config_path.read_bytes()

    changed = ConfigUpdater(config_path).add_item_pattern(project, mapping_index, "module-*/docs/adr", consumed)

    assert changed is False
    assert config_path.read_bytes() == original


def test_splice_is_one_atomic_replace(tmp_path: Path) -> None:
    """Deleting two lines and inserting the pattern takes exactly one Path.replace."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"managed:\n  target: {target}\n  subpath:\n    - module-uc/docs/adr\n    - module-device/docs/adr\n"
    )
    original_replace = Path.replace

    def replace_once(source: Path, destination: Path) -> Path:
        """Delegate the atomic replacement while recording its invocation."""
        return original_replace(source, destination)

    with patch.object(Path, "replace", autospec=True, side_effect=replace_once) as replace:
        changed = ConfigUpdater(config_path).add_item_pattern(
            "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
        )

    assert changed is True
    assert replace.call_count == 1
    assert config_path.read_text() == f"managed:\n  target: {target}\n  subpath:\n    - module-*/docs/adr\n"


def test_failed_atomic_replace_leaves_the_original_file_and_propagates(tmp_path: Path) -> None:
    """When the replacement fails the original bytes remain and the OSError propagates."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"managed:\n  target: {target}\n  subpath:\n    - module-uc/docs/adr\n")
    original = config_path.read_bytes()

    with (
        patch.object(Path, "replace", autospec=True, side_effect=OSError("disk failure")),
        pytest.raises(OSError, match="disk failure"),
    ):
        ConfigUpdater(config_path).add_item_pattern("managed", 0, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert config_path.read_bytes() == original


def test_consumed_legacy_path_dict_entry_is_deleted_with_all_its_lines(tmp_path: Path) -> None:
    """A consumed ``- path:`` entry loses its whole multi-line block."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - path: module-uc/docs/adr
      note: legacy
    - .vscode
    - module-device/docs/adr
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern(
        "managed", 0, "module-*/docs/adr", ["module-uc/docs/adr", "module-device/docs/adr"]
    )

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - module-*/docs/adr
    - .vscode
"""
    )


def test_pattern_after_a_last_pattern_that_ends_the_file_is_appended(tmp_path: Path) -> None:
    """A pattern that follows an existing pattern on the file's final line is still written."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  target: {target}
  subpath:
    - module-uc/docs/adr
    - "*/GLOSSARY.md"
"""
    )

    changed = ConfigUpdater(config_path).add_item_pattern("managed", 0, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  target: {target}
  subpath:
    - "*/GLOSSARY.md"
    - module-*/docs/adr
"""
    )


def test_pattern_is_appended_to_a_file_without_a_final_newline(tmp_path: Path) -> None:
    """When the file's last line has no newline the appended pattern starts on its own line."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"managed:\n  target: {target}\n  subpath:\n    - module-uc/docs/adr\n    - '*/GLOSSARY.md'")

    changed = ConfigUpdater(config_path).add_item_pattern("managed", 0, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert changed is True
    assert (
        config_path.read_text()
        == f"managed:\n  target: {target}\n  subpath:\n    - '*/GLOSSARY.md'\n    - module-*/docs/adr"
    )


def test_pattern_that_plain_yaml_would_misread_is_double_quoted(tmp_path: Path) -> None:
    """A pattern whose plain form is not a YAML string (here a leading ``[``) is quoted."""
    target = tmp_path / "target"
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"managed:\n  target: {target}\n  subpath:\n    - '[uc]-a/docs/adr'\n    - .vscode\n")

    changed = ConfigUpdater(config_path).add_item_pattern("managed", 0, "[uc]-*/docs/adr", ["[uc]-a/docs/adr"])

    assert changed is True
    assert config_path.read_text() == (
        f'managed:\n  target: {target}\n  subpath:\n    - "[uc]-*/docs/adr"\n    - .vscode\n'
    )
    config = Config(config_path)
    config.load()
    assert config.get_config_projects()["managed"].mappings[0].subpaths == ["[uc]-*/docs/adr", ".vscode"]


def test_mapping_index_counts_string_mappings_like_the_config_loader(tmp_path: Path) -> None:
    """Index 1 of a list that starts with a string mapping is the dict mapping Config loads second."""
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"""managed:
  - {tmp_path / "plain"}
  - target: {tmp_path / "selective"}
    subpath:
      - module-uc/docs/adr
      - .vscode
"""
    )
    config = Config(config_path)
    config.load()
    assert config.get_config_projects()["managed"].mappings[1].subpaths == ["module-uc/docs/adr", ".vscode"]

    changed = ConfigUpdater(config_path).add_item_pattern("managed", 1, "module-*/docs/adr", ["module-uc/docs/adr"])

    assert changed is True
    assert config_path.read_text() == (
        f"""managed:
  - {tmp_path / "plain"}
  - target: {tmp_path / "selective"}
    subpath:
      - module-*/docs/adr
      - .vscode
"""
    )


@pytest.mark.parametrize(
    ("subpath_lines", "project", "index", "expected"),
    [
        ("  subpath: [module-uc/docs/adr, .vscode]\n", "managed", 0, True),
        ("  subpath:\n    - module-uc/docs/adr\n    - .vscode\n", "managed", 0, False),
        ("  subpath: module-uc/docs/adr\n", "managed", 0, False),
        ("  subpath: [module-uc/docs/adr, .vscode]\n", "other", 0, False),
        ("  subpath: [module-uc/docs/adr, .vscode]\n", "managed", 3, False),
    ],
    ids=["flow-list", "block-list", "scalar", "unknown-project", "unknown-mapping"],
)
def test_has_flow_style_subpath_reports_only_a_flow_list_and_writes_nothing(
    subpath_lines: str, project: str, index: int, expected: bool, tmp_path: Path
) -> None:
    """Only a flow-style `subpath` list of the named mapping is reported; the file is never written."""
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"managed:\n  target: {tmp_path / 'target'}\n{subpath_lines}")
    original = config_path.read_bytes()

    assert ConfigUpdater(config_path).has_flow_style_subpath(project, index) is expected
    assert config_path.read_bytes() == original
