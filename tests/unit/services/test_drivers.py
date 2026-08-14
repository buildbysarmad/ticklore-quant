"""Unit tests for the plain-language driver extraction service."""

from __future__ import annotations

from app.services.drivers import coverage_stats, extract_drivers


def _payload() -> dict:
    return {
        "quality": {"metrics": {"roe": 92.0, "net_margin": 35.0, "roce": None}},
        "valuation": {"metrics": {"pe_ratio": 88.0, "pb_ratio": 12.0}},
        "health": {"metrics": {"debt_to_equity": None, "interest_coverage": None}},
    }


class TestExtractDrivers:
    def test_empty_payload(self) -> None:
        result = extract_drivers(None)
        assert result == {"positive": [], "negative": [], "missing": []}

    def test_positive_negative_split(self) -> None:
        result = extract_drivers(_payload(), limit=3)
        pos_metrics = {d["metric"] for d in result["positive"]}
        neg_metrics = {d["metric"] for d in result["negative"]}
        assert pos_metrics == {"roe", "pe_ratio"}  # ≥ 60
        assert neg_metrics == {"net_margin", "pb_ratio"}  # ≤ 40

    def test_missing_metrics_listed(self) -> None:
        result = extract_drivers(_payload())
        missing = {m["metric"] for m in result["missing"]}
        assert missing == {"roce", "debt_to_equity", "interest_coverage"}

    def test_limit_respected(self) -> None:
        result = extract_drivers(_payload(), limit=1)
        assert len(result["positive"]) == 1
        assert len(result["negative"]) == 1

    def test_mid_pack_metric_is_neither(self) -> None:
        payload = {"quality": {"metrics": {"roe": 50.0}}}
        result = extract_drivers(payload)
        assert result["positive"] == []
        assert result["negative"] == []

    def test_driver_has_label_and_phrase(self) -> None:
        payload = {"quality": {"metrics": {"roe": 95.0}}}
        [driver] = extract_drivers(payload)["positive"]
        assert driver["label"] == "ROE"
        assert driver["phrase"] == "strong return on equity"
        assert driver["percentile"] == 95
        assert driver["pillar_label"] == "Quality"


class TestCoverageStats:
    def test_empty(self) -> None:
        stats = coverage_stats(None)
        assert stats["present"] == 0
        assert stats["total"] == 0
        assert stats["fraction"] == 0.0
        assert stats["pillars"] == {}

    def test_counts(self) -> None:
        stats = coverage_stats(_payload())
        assert stats["present"] == 4
        assert stats["total"] == 7
        assert stats["pillars"]["quality"]["present"] == 2
        assert stats["pillars"]["quality"]["total"] == 3
        assert stats["pillars"]["health"]["present"] == 0

    def test_metric_labels_and_percentiles(self) -> None:
        stats = coverage_stats(_payload())
        roe = stats["pillars"]["quality"]["metrics"]["roe"]
        assert roe["label"] == "ROE"
        assert roe["percentile"] == 92
        roce = stats["pillars"]["quality"]["metrics"]["roce"]
        assert roce["percentile"] is None
