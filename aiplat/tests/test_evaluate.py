"""evaluate：部署前冒煙測試的判準。"""

from aiplat.evaluate import check


def test_good_tags_pass():
    verdict = check("orange cat, sitting, soft light, 3d render")
    assert verdict.passed and verdict.problems == []


def test_empty():
    verdict = check("   ")
    assert not verdict.passed and verdict.problems == ["回應是空的"]


def test_no_comma():
    verdict = check("an orange cat sitting in soft light")
    assert not verdict.passed and "逗號" in verdict.problems[0]


def test_too_much_non_ascii():
    verdict = check("橘貓, 坐著, soft light")
    assert not verdict.passed and "非 ASCII" in verdict.problems[0]
