"""Group findings that report the same problem in the same place.

A wrong merge hides a defect; a missed merge only shows it twice. So when a pair is in
doubt it stays separate.
"""

from __future__ import annotations

import re

from review.schemas.models import Category, FileLocation, MergeImpact, ReviewFinding

DEDUP_LINE_TOLERANCE = 5

# Two titles make the same claim when they share at least this many words, and those words
# are at least this much of the shorter title. Set on saved panel findings: at 0.60,
# "Unhandled HTTP exceptions in fetch tool" merges with "Unhandled subprocess exceptions
# in shell tool".
MIN_SHARED_WORDS = 3
MIN_TITLE_OVERLAP = 2 / 3

MERGE_IMPACT_ORDER: dict[MergeImpact, int] = {
    MergeImpact.BLOCKER: 0,
    MergeImpact.IMPORTANT: 1,
    MergeImpact.QUESTION: 2,
    MergeImpact.SUGGESTION: 3,
    MergeImpact.NIT: 4,
}

# Words that say nothing about which problem a title names.
_STOPWORDS = frozenset(
    re.findall(
        r"\w+",
        """
        a an and are as at be but by can could for from has have if in into is it its may no non
        not of on one only or so than that the their then there this to too via when which while
        with without lack lacks lacking miss missing need needs test tests testing tested untested
        coverage unit does
        """,
    )
)
_SUFFIXES = ("ization", "ations", "ation", "ions", "ion", "ing", "ies", "ed", "es", "s", "e")
_MIN_STEM = 4


def _file_ranges_overlap(a: FileLocation, b: FileLocation) -> bool:
    if a.path != b.path:
        return False
    if a.start_line is None or b.start_line is None:
        return False
    a_start = a.start_line - DEDUP_LINE_TOLERANCE
    a_end = (a.end_line or a.start_line) + DEDUP_LINE_TOLERANCE
    b_start = b.start_line
    b_end = b.end_line or b.start_line
    return a_start <= b_end and b_start <= a_end


def _symbols_overlap(a: ReviewFinding, b: ReviewFinding) -> bool:
    sa = set(a.location.symbols)
    sb = set(b.location.symbols)
    return bool(sa and sb and sa & sb)


def _same_title(a: ReviewFinding, b: ReviewFinding) -> bool:
    return " ".join(a.claim.title.lower().split()) == " ".join(b.claim.title.lower().split())


def _any_file_overlap(a: ReviewFinding, b: ReviewFinding) -> bool:
    for fa in a.location.files:
        for fb in b.location.files:
            if fa.start_line is None or fb.start_line is None:
                # A finding about the whole file touches every line in it. Treating that as
                # an overlap would chain every finding in the file into one, so without a
                # line on both sides only the same claim counts as a duplicate.
                if fa.path == fb.path and _same_title(a, b):
                    return True
            elif _file_ranges_overlap(fa, fb):
                return True
    return False


def _stem(word: str) -> str:
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= _MIN_STEM:
            return word[: -len(suffix)]
    return word


def _title_words(finding: ReviewFinding) -> set[str]:
    words = re.findall(r"[a-z0-9]+", finding.claim.title.lower())
    return {_stem(w) for w in words if len(w) > 1 and w not in _STOPWORDS}


def _claim_similarity(a: ReviewFinding, b: ReviewFinding) -> float:
    """How far two titles make the same claim, 0 to 1. Zero means they do not."""
    if _same_title(a, b):
        return 1.0
    # "No test for X" shares its words with the defect in X, but fixing one leaves the other.
    if (a.category == Category.TESTING) != (b.category == Category.TESTING):
        return 0.0
    words_a, words_b = _title_words(a), _title_words(b)
    shared = len(words_a & words_b)
    if shared < MIN_SHARED_WORDS:
        return 0.0
    overlap = shared / min(len(words_a), len(words_b))
    return overlap if overlap >= MIN_TITLE_OVERLAP else 0.0


def _duplicate_score(a: ReviewFinding, b: ReviewFinding) -> float:
    if not _any_file_overlap(a, b):
        return 0.0
    if a.category != b.category and not _symbols_overlap(a, b):
        return 0.0
    return _claim_similarity(a, b)


def _priority(finding: ReviewFinding) -> tuple[int, str, str, str]:
    """Sort key: highest impact first, then fixed fields so scan order cannot matter."""
    return (
        MERGE_IMPACT_ORDER[finding.severity.merge_impact],
        finding.reporter.value,
        finding.id,
        finding.claim.title,
    )


def find_duplicate_clusters(findings: list[ReviewFinding]) -> list[list[ReviewFinding]]:
    """Split findings into clusters, each led by the finding to keep.

    Every other member duplicates the lead directly. Duplicates are not chained (A like B,
    B like C), because a chain of near neighbours can join two unrelated defects.
    """
    # Clusters hold list indexes, not ids: ids are only unique within a dimension's numbering
    # (see .claude/skills/review-shared/SKILL.md), and a repair re-scan renumbers from 001, so
    # distinct findings routinely collide on id. Indexes conserve every finding.
    clusters: dict[int, list[int]] = {}
    for idx in sorted(range(len(findings)), key=lambda i: _priority(findings[i])):
        scores = {lead: _duplicate_score(findings[lead], findings[idx]) for lead in clusters}
        best = max(scores, key=scores.__getitem__, default=None)
        if best is not None and scores[best] > 0:
            clusters[best].append(idx)
        else:
            clusters[idx] = [idx]
    return [[findings[i] for i in clusters[lead]] for lead in sorted(clusters)]
