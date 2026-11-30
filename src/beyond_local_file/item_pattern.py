"""Item patterns: subpath entries that contain ``*``.

An *entry* is a posix, relative subpath. An *item pattern* is an entry that
contains ``*``. Inside one segment ``*`` stands for one or more characters of
any kind (including ``.``), never ``/``. A segment that is only ``*`` is any
one segment. Depth is fixed: a pattern with N segments matches only paths with
exactly N segments. ``*`` is the only special character; matching is
case-sensitive.

This module is pure: it never touches the filesystem and decides overlap on the
entries alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache

__all__ = [
    "covers",
    "entries_overlap",
    "is_item_pattern",
    "item_of",
    "matches",
    "patterns_in",
    "segment_matches",
    "segments_intersection",
    "validate_entry",
]

_STAR = "*"
_SEPARATOR = "/"
_FILLER = "x"
_MATCH_CACHE_SIZE = 8192
"""Recent ``matches`` answers kept; live ticks re-ask the same pattern/name pairs for every recorded row."""


def is_item_pattern(entry: str) -> bool:
    """Return whether *entry* is an item pattern.

    Args:
        entry: Subpath entry.

    Returns:
        True when the entry contains ``*``.
    """
    return _STAR in entry


def patterns_in(entries: Iterable[str]) -> list[str]:
    """Return the item patterns among *entries*, in the given order.

    Args:
        entries: Subpath entries, literal or item pattern.

    Returns:
        The entries that contain ``*``; literals are dropped.
    """
    return [entry for entry in entries if is_item_pattern(entry)]


def validate_entry(entry: str) -> str | None:
    """Return why *entry* is not an acceptable item pattern, or ``None``.

    Entries without ``*`` are literals and are never validated here.

    Args:
        entry: Subpath entry.

    Returns:
        ``None`` when the entry is a literal or a well-formed item pattern,
        otherwise a short reason naming the problem.
    """
    if not is_item_pattern(entry):
        return None
    segments = entry.split(_SEPARATOR)
    rules = (
        (entry.startswith(_SEPARATOR), "an item pattern must not be an absolute path"),
        ("" in segments, "an item pattern must not have an empty segment"),
        ("." in segments, "an item pattern must not have a '.' segment"),
        (".." in segments, "an item pattern must not have a '..' segment"),
        ("**" in entry, "'**' is not allowed in an item pattern"),
        (segments[-1] == _STAR, "the last segment of an item pattern must not be only '*'"),
    )
    return next((reason for violated, reason in rules if violated), None)


def segment_matches(pattern_segment: str, name: str) -> bool:
    """Return whether one path segment *name* matches *pattern_segment*.

    Args:
        pattern_segment: Segment that may contain ``*`` (one or more characters).
        name: Concrete path segment; an empty name never matches.

    Returns:
        True when the whole name is matched.
    """
    if not name:
        return False
    tokens = _tokenize(pattern_segment)
    states = _closure(tokens, {0})
    for char in name:
        next_states: set[int] = set()
        for index in states:
            if index == len(tokens):
                continue
            token = tokens[index]
            if token is None or token == char:
                next_states.add(index + 1)
            elif token == _STAR:
                next_states.add(index)
        states = _closure(tokens, next_states)
    return len(tokens) in states


@lru_cache(maxsize=_MATCH_CACHE_SIZE)
def matches(entry: str, rel: str) -> bool:
    """Return whether *rel* is matched by *entry* at full depth.

    Args:
        entry: Subpath entry, literal or item pattern.
        rel: Posix path relative to a replica or hub root.

    Returns:
        True when both have the same number of segments and every segment matches.
    """
    entry_segments = entry.split(_SEPARATOR)
    rel_segments = rel.split(_SEPARATOR)
    if len(entry_segments) != len(rel_segments):
        return False
    return all(_segment_fits(pattern, name) for pattern, name in zip(entry_segments, rel_segments, strict=True))


def covers(entry: str, rel: str) -> bool:
    """Return whether *rel* is matched by *entry* or sits under a path it matches.

    Literal entries keep the rule of ``discovery.item_covers_rel``: *rel* equals
    the entry or starts with the entry and a separator.

    Args:
        entry: Subpath entry, literal or item pattern.
        rel: Posix path relative to a replica or hub root.

    Returns:
        True when *rel* belongs to a path the entry matches.
    """
    if not is_item_pattern(entry):
        return rel == entry or rel.startswith(f"{entry}{_SEPARATOR}")
    return item_of(entry, rel) is not None


def item_of(pattern: str, rel: str) -> str | None:
    """Return the item name *rel* belongs to under *pattern*, or ``None``.

    The item name is the leading part of *rel* as deep as *pattern* is. *rel*
    may be the item itself or a path under it.

    Args:
        pattern: Subpath entry, normally an item pattern.
        rel: Posix path relative to a replica or hub root.

    Returns:
        The first N segments of *rel* (N being the segment count of *pattern*)
        when *pattern* matches them, otherwise ``None``. A *rel* with fewer
        than N segments yields ``None``.
    """
    depth = pattern.count(_SEPARATOR) + 1
    name = _SEPARATOR.join(rel.split(_SEPARATOR)[:depth])
    return name if matches(pattern, name) else None


def entries_overlap(left: str, right: str) -> str | None:
    """Return a witness path when two entries can overlap, else ``None``.

    Only the first N segments are compared, N being the segment count of the
    shorter entry. The entries overlap when at every one of those positions the
    two segments can match a common non-empty name. For two literals this is
    the equal-or-path-prefix rule.

    Args:
        left: First subpath entry.
        right: Second subpath entry.

    Returns:
        ``None`` when no path can match both. Otherwise a concrete posix path of
        N segments that both entries match at that depth. Compare with
        ``is not None``: a witness built from empty literal segments is falsy.
    """
    left_segments = left.split(_SEPARATOR)
    right_segments = right.split(_SEPARATOR)
    witness: list[str] = []
    for left_segment, right_segment in zip(left_segments, right_segments, strict=False):
        name = segments_intersection(left_segment, right_segment)
        if name is None:
            return None
        witness.append(name)
    return _SEPARATOR.join(witness)


def segments_intersection(left: str, right: str) -> str | None:
    """Return a shortest name matched by both segment patterns, or ``None``.

    Args:
        left: First segment pattern.
        right: Second segment pattern.

    Returns:
        A concrete segment both patterns match, or ``None`` when none exists.
    """
    left_tokens = _tokenize(left)
    right_tokens = _tokenize(right)
    goal = (len(left_tokens), len(right_tokens))
    filler = _filler_char(left + right)
    start = (0, 0)
    # state -> (previous state, character consumed to reach it; "" for a skip)
    reached: dict[tuple[int, int], tuple[tuple[int, int], str]] = {start: (start, "")}
    layer = [start]
    while layer:
        layer = _skip_stars(layer, left_tokens, right_tokens, reached)
        if goal in reached:
            return _spell(goal, start, reached)
        layer = _consume(layer, left_tokens, right_tokens, filler, reached)
    return None


def _filler_char(patterns: str) -> str:
    """Return the character used where both patterns accept any character.

    Reuses the last literal character of the patterns so witnesses stay readable.
    """
    literals = [char for char in patterns if char != _STAR]
    return literals[-1] if literals else _FILLER


def _skip_stars(
    layer: list[tuple[int, int]],
    left_tokens: list[str | None],
    right_tokens: list[str | None],
    reached: dict[tuple[int, int], tuple[tuple[int, int], str]],
) -> list[tuple[int, int]]:
    """Extend *layer* with states reachable by skipping a zero-or-more token; record them in *reached*."""
    result = list(layer)
    pending = list(layer)
    while pending:
        state = pending.pop()
        left_index, right_index = state
        skips = []
        if left_index < len(left_tokens) and left_tokens[left_index] == _STAR:
            skips.append((left_index + 1, right_index))
        if right_index < len(right_tokens) and right_tokens[right_index] == _STAR:
            skips.append((left_index, right_index + 1))
        for target in skips:
            if target not in reached:
                reached[target] = (state, "")
                result.append(target)
                pending.append(target)
    return result


def _consume(
    layer: list[tuple[int, int]],
    left_tokens: list[str | None],
    right_tokens: list[str | None],
    filler: str,
    reached: dict[tuple[int, int], tuple[tuple[int, int], str]],
) -> list[tuple[int, int]]:
    """Return the unseen states one more shared character leads to; record them in *reached*."""
    following: list[tuple[int, int]] = []
    for state in layer:
        left_index, right_index = state
        if left_index == len(left_tokens) or right_index == len(right_tokens):
            continue
        left_token = left_tokens[left_index]
        right_token = right_tokens[right_index]
        char = _shared_char(left_token, right_token, filler)
        if char is None:
            continue
        target = (
            left_index if left_token == _STAR else left_index + 1,
            right_index if right_token == _STAR else right_index + 1,
        )
        if target not in reached:
            reached[target] = (state, char)
            following.append(target)
    return following


def _shared_char(left_token: str | None, right_token: str | None, filler: str) -> str | None:
    """Return the character both tokens accept when at least one is a wildcard, else ``None``."""
    left_literal = left_token if left_token not in (None, _STAR) else None
    right_literal = right_token if right_token not in (None, _STAR) else None
    if left_literal is not None and right_literal is not None:
        return left_literal if left_literal == right_literal else None
    return left_literal or right_literal or filler


def _spell(
    goal: tuple[int, int],
    start: tuple[int, int],
    reached: dict[tuple[int, int], tuple[tuple[int, int], str]],
) -> str:
    """Read the consumed characters on the recorded path from *start* to *goal*."""
    chars: list[str] = []
    state = goal
    while state != start:
        state, char = reached[state]
        chars.append(char)
    return "".join(reversed(chars))


def _segment_fits(pattern_segment: str, name: str) -> bool:
    """Return whether *name* fits *pattern_segment*; literal segments compare by equality."""
    if not is_item_pattern(pattern_segment):
        return pattern_segment == name
    return segment_matches(pattern_segment, name)


def _tokenize(segment: str) -> list[str | None]:
    """Compile a segment pattern into tokens.

    A literal character is itself. ``*`` (one or more characters) becomes
    ``None`` (exactly one character) followed by ``"*"`` (zero or more).
    A literal ``*`` cannot occur, so ``"*"`` is unambiguous.
    """
    tokens: list[str | None] = []
    for char in segment:
        if char == _STAR:
            tokens.extend([None, _STAR])
        else:
            tokens.append(char)
    return tokens


def _closure(tokens: list[str | None], states: set[int]) -> set[int]:
    """Add every state reachable by skipping zero-or-more tokens."""
    result = set(states)
    pending = list(states)
    while pending:
        index = pending.pop()
        if index < len(tokens) and tokens[index] == _STAR and index + 1 not in result:
            result.add(index + 1)
            pending.append(index + 1)
    return result
