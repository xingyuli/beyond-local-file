"""Property-based tests for item pattern overlap against a brute-force oracle.

The oracle enumerates every candidate name over a small alphabet and asks
``segment_matches`` whether both segment patterns accept it. It never uses
``segments_intersection`` or ``entries_overlap``.
"""

from __future__ import annotations

from functools import cache
from itertools import product

from hypothesis import given, settings
from hypothesis import strategies as st

from beyond_local_file.item_pattern import (
    entries_overlap,
    matches,
    segment_matches,
    segments_intersection,
)

_ALPHABET = "ab."
_MAX_SEGMENT_PATTERN_LENGTH = 4

# Exactness bound: a shortest name accepted by two patterns is never longer than
# the two patterns put together (each name character is explained by a token of
# each pattern, and a star never needs to grow past the other pattern's length).
# Patterns here have at most 4 characters, so names up to 8 characters are exact.
# The names use only the pattern alphabet; any other character behaves like the
# filler for a star, which the alphabet already contains.
_MAX_NAME_LENGTH = 2 * _MAX_SEGMENT_PATTERN_LENGTH

_CANDIDATE_NAMES = [
    "".join(chars) for length in range(1, _MAX_NAME_LENGTH + 1) for chars in product(_ALPHABET, repeat=length)
]

_segment_pattern = st.text(alphabet=_ALPHABET + "*", min_size=1, max_size=_MAX_SEGMENT_PATTERN_LENGTH)
_entry = st.lists(_segment_pattern, min_size=1, max_size=3).map("/".join)


@cache
def _accepted_names(pattern_segment: str) -> frozenset[str]:
    """Return every candidate name the segment pattern accepts."""
    return frozenset(name for name in _CANDIDATE_NAMES if segment_matches(pattern_segment, name))


def _oracle_shares_a_name(left: str, right: str) -> bool:
    """Brute force: does any candidate name match both segment patterns?"""
    return not _accepted_names(left).isdisjoint(_accepted_names(right))


def _oracle_entries_overlap(left: str, right: str) -> bool:
    """Brute force per position over the first N segments of both entries."""
    return all(
        _oracle_shares_a_name(left_segment, right_segment)
        for left_segment, right_segment in zip(left.split("/"), right.split("/"), strict=False)
    )


@settings(max_examples=200, deadline=None)
@given(left=_segment_pattern, right=_segment_pattern)
def test_segments_intersection_exists_iff_the_oracle_finds_a_common_name(left: str, right: str) -> None:
    """Property: a common name exists exactly when ``segments_intersection`` returns one."""
    name = segments_intersection(left, right)

    assert (name is not None) == _oracle_shares_a_name(left, right)


@settings(max_examples=200, deadline=None)
@given(left=_segment_pattern, right=_segment_pattern)
def test_segments_intersection_result_is_matched_by_both_patterns(left: str, right: str) -> None:
    """Property: any returned name is matched by both segment patterns."""
    name = segments_intersection(left, right)

    if name is not None:
        assert segment_matches(left, name)
        assert segment_matches(right, name)


@settings(max_examples=200, deadline=None)
@given(left=_segment_pattern, right=_segment_pattern)
def test_segments_intersection_is_symmetric_in_existence(left: str, right: str) -> None:
    """Property: swapping the patterns does not change whether they intersect."""
    assert (segments_intersection(left, right) is None) == (segments_intersection(right, left) is None)


@settings(max_examples=200, deadline=None)
@given(left=_entry, right=_entry)
def test_entries_overlap_exists_iff_every_compared_position_shares_a_name(left: str, right: str) -> None:
    """Property: entries overlap exactly when the oracle finds a name at every compared position."""
    witness = entries_overlap(left, right)

    assert (witness is not None) == _oracle_entries_overlap(left, right)


@settings(max_examples=200, deadline=None)
@given(left=_entry, right=_entry)
def test_entries_overlap_witness_is_matched_by_both_entries_at_the_compared_depth(left: str, right: str) -> None:
    """Property: the witness has N segments and matches the first N segments of each entry."""
    witness = entries_overlap(left, right)

    if witness is not None:
        depth = min(len(left.split("/")), len(right.split("/")))
        assert len(witness.split("/")) == depth
        assert matches("/".join(left.split("/")[:depth]), witness)
        assert matches("/".join(right.split("/")[:depth]), witness)
