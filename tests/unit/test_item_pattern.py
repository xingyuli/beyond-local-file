"""Item patterns: entry grammar, segment and path matching, static overlap."""

import pytest

from beyond_local_file.item_pattern import (
    covers,
    entries_overlap,
    is_item_pattern,
    item_of,
    matches,
    patterns_in,
    segment_matches,
    segments_intersection,
    validate_entry,
)

# ---------------------------------------------------------------------------
# is_item_pattern
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ("module-*/docs/adr", True),
        ("*/adr", True),
        ("docs/*.md", True),
        ("local-file", False),
        ("docs/adr", False),
        (".vscode", False),
        ("a?[b]{c}", False),
    ],
)
def test_is_item_pattern_is_true_only_when_entry_contains_star(entry: str, expected: bool) -> None:
    """An entry is an item pattern exactly when it contains ``*``."""
    assert is_item_pattern(entry) is expected


# ---------------------------------------------------------------------------
# validate_entry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "entry",
    [
        "module-*/docs/adr",
        "*/adr",
        "uc-*/adr",
        "*c*/adr",
        "module-*/GLOSSARY.md",
        "docs/*.md",
        "docs/adr-*",
        "*-uc-*/x",
    ],
)
def test_validate_entry_accepts_well_formed_item_patterns(entry: str) -> None:
    """Well-formed item patterns have no validation error."""
    assert validate_entry(entry) is None


@pytest.mark.parametrize(
    "entry",
    [
        "local-file",
        "docs/adr",
        "../x",
        "/abs",
        "a//b",
        "./x",
        "a/",
        "",
    ],
)
def test_validate_entry_never_validates_literals(entry: str) -> None:
    """Entries without ``*`` keep today's behavior: no error, even for odd shapes."""
    assert validate_entry(entry) is None


@pytest.mark.parametrize(
    "entry",
    [
        "**/adr",
        "a/**",
        "a/b**c",
        "docs/*",
        "*",
        "*/*",
        "a//*",
        "/a/*",
        "a/*/",
        "./*/x",
        "../*/x",
        "a/./*b",
    ],
)
def test_validate_entry_rejects_malformed_item_patterns_with_a_reason(entry: str) -> None:
    """Each malformed item pattern yields a non-empty reason string."""
    reason = validate_entry(entry)

    assert isinstance(reason, str)
    assert reason


@pytest.mark.parametrize(
    ("entry", "keyword"),
    [
        ("**/adr", "**"),
        ("docs/*", "last"),
        ("*", "last"),
        ("a//*", "empty"),
        ("/a/*", "absolute"),
        ("./*/x", "'.'"),
        ("../*/x", "'..'"),
    ],
)
def test_validate_entry_reason_names_the_problem(entry: str, keyword: str) -> None:
    """The reason mentions what is wrong so a config error can quote it."""
    reason = validate_entry(entry)

    assert reason is not None
    assert keyword in reason


# ---------------------------------------------------------------------------
# segment_matches
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern_segment", "name", "expected"),
    [
        ("module-*", "module-uc", True),
        ("module-*", "module-.x", True),
        ("module-*", "module-", False),
        ("module-*", "module", False),
        ("*", ".git", True),
        ("*", "a", True),
        ("*", "", False),
        (".*", ".git", True),
        (".*", ".", False),
        ("*-uc-*", "a-uc-b", True),
        ("*-uc-*", "-uc-", False),
        ("*-uc-*", "a-uc-", False),
        ("a?", "a?", True),
        ("a?", "ab", False),
        ("a[b]", "a[b]", True),
        ("a[b]", "ab", False),
        ("Module-*", "module-x", False),
        ("module-*", "Module-x", False),
        ("*.md", "notes.md", True),
        ("*.md", ".md", False),
        ("a*a", "aaa", True),
        ("a*a", "aa", False),
        ("literal", "literal", True),
        ("literal", "other", False),
    ],
)
def test_segment_matches(pattern_segment: str, name: str, expected: bool) -> None:
    """``*`` is one or more characters, never zero, never ``/``; matching is case-sensitive."""
    assert segment_matches(pattern_segment, name) is expected


# ---------------------------------------------------------------------------
# matches
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "rel", "expected"),
    [
        ("*/adr", "x/adr", True),
        ("*/adr", ".git/adr", True),
        ("*/adr", "adr", False),
        ("*/adr", "x/y/adr", False),
        ("*/adr", "x/adr/0001.md", False),
        ("module-*/docs/adr", "module-uc/docs/adr", True),
        ("module-*/docs/adr", "module-uc/docs/other", False),
        ("docs/*.md", "docs/a.md", True),
        ("docs/*.md", "docs/a.txt", False),
        ("*/*/x", "a/b/x", True),
        ("*/*/x", "a/x", False),
        ("local-file", "local-file", True),
        ("local-file", "local-file/a.md", False),
        ("local-file", "local-file-x", False),
        ("a/b", "a/b", True),
        ("a/b", "a/c", False),
    ],
)
def test_matches_requires_the_same_depth_and_per_segment_match(entry: str, rel: str, expected: bool) -> None:
    """A path is matched only at full depth, each segment matching its pattern segment."""
    assert matches(entry, rel) is expected


# ---------------------------------------------------------------------------
# item_of
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "rel", "expected"),
    [
        ("module-*/docs/adr", "module-uc/docs/adr", "module-uc/docs/adr"),
        ("module-*/docs/adr", "module-uc/docs/adr/0001.md", "module-uc/docs/adr"),
        ("module-*/docs/adr", "module-uc/docs/adr/a/b.md", "module-uc/docs/adr"),
        ("module-*", "module-uc/docs/adr", "module-uc"),
        ("*/adr", "x/adr/0001.md", "x/adr"),
        ("module-*/docs/adr", "module-uc/docs", None),
        ("module-*/docs/adr", "module-uc", None),
        ("module-*/docs/adr", "module-uc/docs/other/0001.md", None),
        ("module-*", "other/docs", None),
        ("*/adr", "", None),
    ],
)
def test_item_of_returns_the_leading_path_a_pattern_matches(pattern: str, rel: str, expected: str | None) -> None:
    """The item is the first N segments of the path (N = pattern depth) when the pattern matches them."""
    assert item_of(pattern, rel) == expected


# ---------------------------------------------------------------------------
# patterns_in
# ---------------------------------------------------------------------------


def test_patterns_in_keeps_item_patterns_in_order() -> None:
    """Literals are dropped; patterns keep their relative order."""
    entries = ["b.md", "module-*/adr", "docs", "*/x", "module-*/adr"]

    assert patterns_in(entries) == ["module-*/adr", "*/x", "module-*/adr"]


def test_patterns_in_of_nothing_is_empty() -> None:
    """No entries, or literals only, yield an empty list."""
    assert patterns_in([]) == []
    assert patterns_in(iter(["a", "b/c"])) == []


# ---------------------------------------------------------------------------
# covers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "rel", "expected"),
    [
        ("module-*/docs/adr", "module-uc/docs/adr/0001.md", True),
        ("module-*/docs/adr", "module-uc/docs/adr", True),
        ("module-*/docs/adr", "module-uc/docs", False),
        ("module-*/docs/adr", "module-uc/docs/adr-x", False),
        ("module-*", "module-uc/docs/adr", True),
        ("module-*", "other/docs", False),
        ("*/adr", "x/adr/a/b.md", True),
        ("*/adr", "adr", False),
        ("local-file", "local-file/a.md", True),
        ("local-file", "local-file", True),
        ("local-file", "local-file-x/a.md", False),
        ("local-file", "local", False),
    ],
)
def test_covers_matches_the_path_or_anything_under_a_match(entry: str, rel: str, expected: bool) -> None:
    """A path is covered when a prefix of it, as deep as the entry, is matched."""
    assert covers(entry, rel) is expected


# ---------------------------------------------------------------------------
# segments_intersection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("*", "*"),
        ("uc-*", "*c*"),
        ("a*", "*b"),
        ("module-*", "module-device"),
        ("*a*", "*b*"),
        ("a*b", "*c*"),
        ("same", "same"),
        ("*.md", "notes.*"),
        ("a*", "*a"),
    ],
)
def test_segments_intersection_returns_a_name_matched_by_both(left: str, right: str) -> None:
    """When two segment patterns can share a name, the returned name matches both."""
    name = segments_intersection(left, right)

    assert name is not None
    assert segment_matches(left, name)
    assert segment_matches(right, name)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("a-*", "b-*"),
        ("a*", "a"),
        ("*", ""),
        ("a", "b"),
        ("*a", "b*c"),
        ("ab*", "a"),
    ],
)
def test_segments_intersection_is_none_when_no_name_matches_both(left: str, right: str) -> None:
    """Segment patterns with no common non-empty name have no intersection."""
    assert segments_intersection(left, right) is None


def test_segments_intersection_returns_the_shortest_name() -> None:
    """The witness is as short as the two patterns allow."""
    assert len(segments_intersection("*", "*") or "") == 1
    assert segments_intersection("a*", "*a") == "aa"
    assert segments_intersection("a*", "*b") == "ab"
    assert segments_intersection("same", "same") == "same"


# ---------------------------------------------------------------------------
# entries_overlap
# ---------------------------------------------------------------------------

_USER_EXAMPLE = ["*/adr", "uc-*/adr", "*c*/adr"]


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("*/adr", "uc-*/adr"),
        ("*/adr", "*c*/adr"),
        ("uc-*/adr", "*c*/adr"),
        ("uc-*/adr", "*/adr"),
        ("module-*/adr", "module-device/adr"),
        ("module-*", "module-uc/docs/adr"),
        ("module-uc/docs/adr", "module-*"),
        ("local-file", "local-file/devops/k8s.md"),
        ("local-file/devops/k8s.md", "local-file"),
        ("same/path", "same/path"),
        ("a*", "*b"),
        ("*/x", "*/x/y/z"),
    ],
)
def test_entries_overlap_returns_a_witness_matched_by_both_entries(left: str, right: str) -> None:
    """Overlapping entries yield a path that matches the first N segments of each entry."""
    witness = entries_overlap(left, right)

    assert witness is not None
    compared_depth = min(len(left.split("/")), len(right.split("/")))
    assert len(witness.split("/")) == compared_depth
    assert matches("/".join(left.split("/")[:compared_depth]), witness)
    assert matches("/".join(right.split("/")[:compared_depth]), witness)


def test_the_three_user_example_entries_overlap_pairwise() -> None:
    """``*/adr``, ``uc-*/adr`` and ``*c*/adr`` all overlap each other."""
    for left in _USER_EXAMPLE:
        for right in _USER_EXAMPLE:
            witness = entries_overlap(left, right)

            assert witness is not None
            assert matches(left, witness)
            assert matches(right, witness)


def test_entries_overlap_witness_for_uc_dash_star_and_star_c_star() -> None:
    """The witness for ``uc-*/adr`` vs ``*c*/adr`` is a readable path both entries match."""
    witness = entries_overlap("uc-*/adr", "*c*/adr")

    assert witness == "uc-c/adr"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("a-*/x", "b-*/x"),
        ("module-*", "other/docs"),
        ("a*", "a"),
        (".vscode", ".kiro/hooks"),
        ("local-file", "local-file-x"),
        ("*/adr", "*/docs"),
        ("*/adr/x", "uc-*/docs/x"),
    ],
)
def test_entries_overlap_is_none_when_no_path_can_match_both(left: str, right: str) -> None:
    """Entries whose compared segments cannot share a name do not overlap."""
    assert entries_overlap(left, right) is None


def test_entries_overlap_a_star_needs_at_least_one_character() -> None:
    """``a*`` and ``a`` do not overlap, ``a*`` and ``ab`` do."""
    assert entries_overlap("a*", "a") is None
    assert entries_overlap("a*", "ab") == "ab"


def test_entries_overlap_a_star_and_star_a_share_the_two_character_name() -> None:
    """``a*`` and ``*a`` both match ``aa``: each star takes one character."""
    assert entries_overlap("a*", "*a") == "aa"
