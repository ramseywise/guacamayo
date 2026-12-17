import json
import random
import subprocess

import pytest

from review.deduplication import find_duplicate_clusters
from review.schemas.models import Category, MergeImpact
from tests.review.conftest import REPO_ROOT, make_finding


class TestDeduplication:
    def test_non_overlapping_stay_separate(self):
        f1 = make_finding("AK-001", path="a.py", start_line=1, end_line=5)
        f2 = make_finding("AK-002", path="b.py", start_line=1, end_line=5)
        clusters = find_duplicate_clusters([f1, f2])
        assert len(clusters) == 2

    def test_overlapping_lines_matching_category_clustered(self):
        f1 = make_finding("AK-001", path="a.py", start_line=1, end_line=10)
        f2 = make_finding("AK-002", path="a.py", start_line=8, end_line=15)
        clusters = find_duplicate_clusters([f1, f2])
        assert len(clusters) == 1
        assert len(clusters[0]) == 2

    def test_overlapping_lines_different_category_no_symbols_separate(self):
        f1 = make_finding(
            "AK-001", path="a.py", start_line=1, end_line=10, category=Category.CORRECTNESS
        )
        f2 = make_finding(
            "AK-002", path="a.py", start_line=8, end_line=15, category=Category.SECURITY
        )
        clusters = find_duplicate_clusters([f1, f2])
        assert len(clusters) == 2

    def test_matching_category_no_file_overlap_separate(self):
        f1 = make_finding("AK-001", path="a.py", start_line=1, end_line=5)
        f2 = make_finding("AK-002", path="a.py", start_line=100, end_line=110)
        clusters = find_duplicate_clusters([f1, f2])
        assert len(clusters) == 2

    def test_symbol_overlap_clusters_different_category(self):
        f1 = make_finding(
            "AK-001",
            path="a.py",
            start_line=1,
            end_line=10,
            category=Category.CORRECTNESS,
            symbols=["parse_config"],
        )
        f2 = make_finding(
            "AK-002",
            path="a.py",
            start_line=8,
            end_line=15,
            category=Category.SECURITY,
            symbols=["parse_config"],
        )
        clusters = find_duplicate_clusters([f1, f2])
        assert len(clusters) == 1

    def test_duplicates_are_not_chained(self):
        """The third finding is near the second but not the first, so it is kept."""
        f1 = make_finding("AK-001", path="a.py", start_line=1, end_line=10)
        f2 = make_finding("AK-002", path="a.py", start_line=8, end_line=20)
        f3 = make_finding("AK-003", path="a.py", start_line=18, end_line=30)
        clusters = find_duplicate_clusters([f1, f2, f3])
        assert [[f.id for f in c] for c in clusters] == [["AK-001", "AK-002"], ["AK-003"]]

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ("Cache key missing currency parameter", "Currency ignored in cache key"),
            (
                "Unbounded agentic loop with no iteration limit",
                "Unbounded agentic loop with no iteration limit or timeout",
            ),
            (
                "TOCTOU race condition in file existence check",
                "Race condition between file existence check and open",
            ),
        ],
    )
    def test_same_claim_in_other_words_merges(self, first, second):
        findings = [make_finding("CR-001", title=first), make_finding("CR-002", title=second)]
        assert len(find_duplicate_clusters(findings)) == 1

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (
                "Unhandled HTTP exceptions in fetch tool",
                "Unhandled subprocess exceptions in shell tool",
            ),
            (
                "Unbounded message accumulation in agentic loop",
                "Unbounded agentic loop with no iteration limit",
            ),
            ("Unrestricted shell command execution", "Hardcoded tunable: shell command timeout"),
        ],
    )
    def test_different_claims_on_the_same_lines_stay_separate(self, first, second):
        findings = [make_finding("CR-001", title=first), make_finding("CR-002", title=second)]
        assert len(find_duplicate_clusters(findings)) == 2

    def test_missing_test_is_not_the_defect_it_would_catch(self):
        defect = make_finding(
            "CR-001",
            title="Audit trail invariant violated by optional audit parameter",
            symbols=["grant_role"],
        )
        no_test = make_finding(
            "TE-001",
            title="Contract test missing for audit trail invariant",
            category=Category.TESTING,
            symbols=["grant_role"],
        )
        assert len(find_duplicate_clusters([defect, no_test])) == 2

    def test_result_does_not_depend_on_scan_order(self):
        titles = [
            "Cache key missing currency parameter",
            "Currency ignored in cache key",
            "Cache key omits currency, causing price corruption",
            "Unbounded cache growth with no eviction",
            "Unbounded cache memory growth",
            "Insufficient input validation",
        ]
        findings = [make_finding(f"CR-{n:03}", title=t) for n, t in enumerate(titles, 1)]

        def grouped(order):
            return {tuple(f.id for f in c) for c in find_duplicate_clusters(order)}

        expected = grouped(findings)
        for seed in range(50):
            shuffled = random.Random(seed).sample(findings, len(findings))
            assert grouped(shuffled) == expected

    def test_highest_impact_finding_leads_its_cluster(self):
        nit = make_finding("AK-001", merge_impact=MergeImpact.NIT)
        blocker = make_finding("AK-002", merge_impact=MergeImpact.BLOCKER)
        assert find_duplicate_clusters([nit, blocker]) == [[blocker, nit]]

    def test_no_line_range_merges_only_the_same_claim(self):
        f1 = make_finding("AK-001", path="a.py", start_line=None, end_line=None)
        f2 = make_finding("AK-002", path="a.py", start_line=50, end_line=60)
        clusters = find_duplicate_clusters([f1, f2])
        assert len(clusters) == 1

    def test_all_findings_accounted_for(self):
        findings = [
            make_finding("AK-001", path="a.py", start_line=1, end_line=5),
            make_finding("AK-002", path="b.py", start_line=1, end_line=5),
            make_finding("AK-003", path="a.py", start_line=3, end_line=8),
        ]
        clusters = find_duplicate_clusters(findings)
        all_ids = {f.id for cluster in clusters for f in cluster}
        assert all_ids == {"AK-001", "AK-002", "AK-003"}

    def test_conservation_distinct_findings_sharing_an_id(self):
        """Findings are conserved even when ids collide (BL-001 regression).

        Dimensions number findings independently from 001, and a repair re-scan
        renumbers from 001 again, so distinct findings routinely share an id.
        Keying the working set on id dropped one of them before clustering ran.
        """
        f1 = make_finding("CR-001", path="a.py", start_line=1, end_line=5, title="bug in a")
        f2 = make_finding("CR-001", path="b.py", start_line=1, end_line=5, title="bug in b")
        clusters = find_duplicate_clusters([f1, f2])
        emitted = [f for cluster in clusters for f in cluster]
        assert len(emitted) == 2
        assert {f.claim.title for f in emitted} == {"bug in a", "bug in b"}
        assert len(clusters) == 2  # different files → not semantic duplicates

    def test_conservation_no_finding_lost_or_duplicated(self):
        """N findings in → N findings out, counted by identity not id."""
        findings = [
            make_finding("CR-001", path="a.py", start_line=1, end_line=5),
            make_finding("CR-001", path="b.py", start_line=1, end_line=5),
            make_finding("SF-001", path="c.py", start_line=1, end_line=5),
            make_finding("SF-001", path="c.py", start_line=3, end_line=8),
        ]
        clusters = find_duplicate_clusters(findings)
        emitted = [f for cluster in clusters for f in cluster]
        assert len(emitted) == len(findings)
        # identity check: every input object appears exactly once
        assert sorted(map(id, emitted)) == sorted(map(id, findings))

    def test_cli_dedup(self):
        f1 = make_finding("AK-001", path="a.py", start_line=1, end_line=10)
        f2 = make_finding("AK-002", path="a.py", start_line=8, end_line=15)
        data = json.dumps([f1.model_dump(mode="json"), f2.model_dump(mode="json")])
        result = subprocess.run(
            ["uv", "run", "review-cli", "dedup"],
            input=data,
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        assert result.returncode == 0
        clusters = json.loads(result.stdout)
        assert len(clusters) == 1
        assert set(clusters[0]) == {"AK-001", "AK-002"}
