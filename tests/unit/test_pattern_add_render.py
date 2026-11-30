"""How an applied `pattern_add` result reads in the shell, for cases a real daemon cannot be made to produce."""

from __future__ import annotations

from beyond_local_file.operations.result import payload_text


def _applied(**fields: object) -> dict[str, object]:
    """Return the IPC envelope of an applied pattern add that replaced one entry, with *fields* overriding."""
    return {
        "exit_code": 0,
        "kind": "pattern_add",
        "outcome": "applied",
        "errors": [],
        "project_name": "proj",
        "config_path": "/maps/config.yml",
        "targets": ["/work/target"],
        "pattern": "module-*/docs/adr",
        "consumed": ["module-uc/docs/adr"],
        "absent": [],
        "extras": [],
        "adopted": [],
        "git_excludes": [],
        **fields,
    }


def test_a_persist_warning_follows_the_result_lines() -> None:
    """A failed state save is printed after the lines that say what was applied."""
    response = _applied(
        adopted=[["module-new/docs/adr", True, 2]],
        git_excludes=[["module-new/docs/adr", "/work/a"], ["module-new/docs/adr", "/work/b"]],
        errors=["Warning: could not save the daemon state."],
    )

    assert payload_text(response) == (
        "Added module-*/docs/adr to /maps/config.yml, replacing 1 entry\n"
        "Adopted module-new/docs/adr: copied to the hub, fanned out to 2 targets\n"
        "git exclude +module-new/docs/adr on 2 targets\n"
        "Warning: could not save the daemon state.\n"
    )


def test_an_item_the_hub_already_held_omits_the_hub_step_and_one_without_targets_omits_the_fan_out() -> None:
    """Each adopted line names only the steps that happened."""
    response = _applied(adopted=[["held/docs/adr", False, 1], ["only-hub/docs/adr", True, 0]])

    assert payload_text(response) == (
        "Added module-*/docs/adr to /maps/config.yml, replacing 1 entry\n"
        "Adopted held/docs/adr: fanned out to 1 target\n"
        "Adopted only-hub/docs/adr: copied to the hub\n"
    )


def test_an_item_that_needed_no_copy_is_still_listed() -> None:
    """An extra every replica already held is adopted into the mapping and gets a plain line."""
    response = _applied(adopted=[["everywhere/docs/adr", False, 0]])

    assert payload_text(response) == (
        "Added module-*/docs/adr to /maps/config.yml, replacing 1 entry\nAdopted everywhere/docs/adr\n"
    )
