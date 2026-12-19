"""A generic plan's figures came from the browser: shown side by side, never judged."""

from backend.app.services.plan_review import build_review, is_synthetic


def test_no_difference_is_called_an_improvement_in_either_direction():
    for before, after in ((0.30, 0.10), (0.10, 0.30)):
        result = build_review({"annual_volatility": before}, {"annual_volatility": after})
        assert (result["verdict"], result["confidence"]) == ("inconclusive", "low")
        assert result["metrics"] == [
            {
                "metric": "annual_volatility",
                "baseline": before,
                "current": after,
                "delta": None,
                "improved": None,
            }
        ]


def test_a_score_from_another_version_says_so():
    result = build_review(
        {"overall_score": 600, "score_version": "v2"}, {"overall_score": 700, "score_version": "v3"}
    )
    assert (result["verdict"], result["reason_code"]) == ("inconclusive", "method_changed")
    same = build_review({"score_version": "v3"}, {"score_version": "v3"})
    assert same["reason_code"] == "source_not_verified"


def test_missing_and_unusable_figures_are_named_not_zero():
    baseline = {"metrics": {"annual_volatility": 0.2}, "overall_score": 600, "leverage": True}
    result = build_review(baseline, {"annual_volatility": float("nan"), "custom": 5})
    assert result["missing_data"] == ["annual_volatility", "overall_score"]
    assert [m["current"] for m in result["metrics"]] == [None, None]


def test_the_demo_label_is_found_at_any_depth():
    assert is_synthetic({"a": [{"b": {"missing_reason": "synthetic_demo"}}]})
    assert not is_synthetic({"analysis_mode": "live_market", "n": 1, "x": None})
