"""Unit tests for item pattern validation at config load.

Covers Config.get_config_projects() end-to-end: a subpath entry that contains
``*`` is an item pattern. A malformed one is rejected with ConfigError; valid
patterns and literal entries load unchanged and unexpanded.
"""

from pathlib import Path

import pytest
import yaml

from beyond_local_file.config import Config, ConfigError

TARGET_NAME = "target"


def write_yaml_text(tmp_path: Path, text: str) -> Path:
    """Write raw YAML text as the config file and return its path."""
    config_path = tmp_path / "config.yml"
    config_path.write_text(text)
    return config_path


def write_config(tmp_path: Path, content: dict) -> Path:
    """Write a YAML config file from a dict and return its path."""
    return write_yaml_text(tmp_path, yaml.dump(content))


def dict_mapping(tmp_path: Path, subpath: object) -> dict:
    """Build a dict mapping to ``tmp_path/target`` with the given subpath value."""
    return {"target": str(tmp_path / TARGET_NAME), "subpath": subpath}


class TestValidPatternsLoadUnchanged:
    """Valid item patterns keep their raw text, in yaml order."""

    def test_list_keeps_raw_pattern_strings(self, tmp_path: Path) -> None:
        """Valid patterns are neither expanded nor reordered."""
        config_path = write_config(
            tmp_path,
            {"docs-hub": dict_mapping(tmp_path, ["module-*/docs/adr", "*/adr"])},
        )

        mapping = Config(config_path).get_config_projects()["docs-hub"].mappings[0]

        assert mapping.subpaths == ["module-*/docs/adr", "*/adr"]

    def test_path_dict_spelling_with_good_pattern_loads(self, tmp_path: Path) -> None:
        """The ``path:`` dict spelling accepts a valid pattern."""
        config_path = write_config(
            tmp_path,
            {"docs-hub": dict_mapping(tmp_path, [{"path": "module-*/docs/adr"}])},
        )

        mapping = Config(config_path).get_config_projects()["docs-hub"].mappings[0]

        assert mapping.subpaths == ["module-*/docs/adr"]


class TestMalformedPatternsAreRejected:
    """A malformed item pattern raises ConfigError naming project, mapping, entry and reason."""

    @pytest.mark.parametrize(
        ("entry", "reason"),
        [
            ("**/adr", "'**' is not allowed in an item pattern"),
            ("a/**", "'**' is not allowed in an item pattern"),
            ("docs/*", "the last segment of an item pattern must not be only '*'"),
            ("*", "the last segment of an item pattern must not be only '*'"),
            ("a//*", "an item pattern must not have an empty segment"),
            ("/a/*", "an item pattern must not be an absolute path"),
            ("../*/x", "an item pattern must not have a '..' segment"),
        ],
    )
    def test_list_entry_error_names_project_mapping_entry_and_reason(
        self, tmp_path: Path, entry: str, reason: str
    ) -> None:
        """Each malformed entry fails with the full message."""
        config_path = write_config(tmp_path, {"docs-hub": dict_mapping(tmp_path, ["ok/file", entry])})

        with pytest.raises(ConfigError) as error:
            Config(config_path).get_config_projects()

        assert str(error.value) == f"Project 'docs-hub' mapping 1: invalid item pattern '{entry}': {reason}"

    def test_scalar_subpath_string_is_validated(self, tmp_path: Path) -> None:
        """The scalar ``subpath: "docs/*"`` form is validated too."""
        config_path = write_config(tmp_path, {"docs-hub": dict_mapping(tmp_path, "docs/*")})

        with pytest.raises(ConfigError) as error:
            Config(config_path).get_config_projects()

        assert str(error.value) == (
            "Project 'docs-hub' mapping 1: invalid item pattern 'docs/*': "
            "the last segment of an item pattern must not be only '*'"
        )

    def test_path_dict_spelling_with_bad_pattern_raises(self, tmp_path: Path) -> None:
        """The ``- path: "x/*/y"`` spelling is validated; the entry text is the path value."""
        config_path = write_config(tmp_path, {"docs-hub": dict_mapping(tmp_path, [{"path": "**/adr"}])})

        with pytest.raises(ConfigError) as error:
            Config(config_path).get_config_projects()

        assert str(error.value) == (
            "Project 'docs-hub' mapping 1: invalid item pattern '**/adr': '**' is not allowed in an item pattern"
        )

    def test_error_in_second_mapping_reports_mapping_two(self, tmp_path: Path) -> None:
        """Mapping index counts from 1 within the project's mapping list."""
        config_path = write_config(
            tmp_path,
            {
                "docs-hub": [
                    dict_mapping(tmp_path, ["module-*/docs/adr"]),
                    {"target": str(tmp_path / "other"), "subpath": ["**/adr"]},
                ]
            },
        )

        with pytest.raises(ConfigError) as error:
            Config(config_path).get_config_projects()

        assert str(error.value) == (
            "Project 'docs-hub' mapping 2: invalid item pattern '**/adr': '**' is not allowed in an item pattern"
        )


class TestLiteralEntriesAreNotValidated:
    """Entries without ``*`` load exactly as before, even when odd."""

    def test_odd_literals_still_load(self, tmp_path: Path) -> None:
        """``../x``, ``/abs`` and ``a//b`` are literals and stay unvalidated."""
        config_path = write_config(tmp_path, {"docs-hub": dict_mapping(tmp_path, ["../x", "/abs", "a//b"])})

        mapping = Config(config_path).get_config_projects()["docs-hub"].mappings[0]

        assert mapping.subpaths == ["../x", "/abs", "a//b"]

    def test_non_string_path_value_is_left_alone(self, tmp_path: Path) -> None:
        """A non-string ``path:`` value is not an item pattern and loads as before."""
        config_path = write_config(tmp_path, {"docs-hub": dict_mapping(tmp_path, [{"path": 5}])})

        mapping = Config(config_path).get_config_projects()["docs-hub"].mappings[0]

        assert mapping.subpaths == [5]


class TestLeadingStarYamlQuoting:
    """A leading ``*`` must be quoted: the mapping files stay standard YAML."""

    def test_quoted_leading_star_loads(self, tmp_path: Path) -> None:
        """A quoted ``"*/adr"`` entry loads as the entry ``*/adr``."""
        config_path = write_yaml_text(
            tmp_path,
            f'docs-hub:\n  target: {tmp_path / TARGET_NAME}\n  subpath:\n    - "*/adr"\n',
        )

        mapping = Config(config_path).get_config_projects()["docs-hub"].mappings[0]

        assert mapping.subpaths == ["*/adr"]

    def test_unquoted_leading_star_is_a_yaml_alias_error(self, tmp_path: Path) -> None:
        """An unquoted ``*/adr`` is rejected by the YAML parser before Config sees it."""
        config_path = write_yaml_text(
            tmp_path,
            f"docs-hub:\n  target: {tmp_path / TARGET_NAME}\n  subpath:\n    - */adr\n",
        )

        with pytest.raises(yaml.YAMLError):
            Config(config_path).get_config_projects()
