"""점검 도구가 평가기의 단지 구분(subgroups) 집계를 읽는지 확인한다. 합성 데이터만 쓴다."""
import json
import sys
from pathlib import Path

import pytest
from sklearn.dummy import DummyRegressor

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import real_data_eval as ev
import stage1_report_check as check
from tests.test_real_data_holdout import frame


@pytest.fixture
def report(monkeypatch: pytest.MonkeyPatch) -> dict:
    for name in ("audit_correlations", "audit_feature_dependence", "audit_split_gap"):
        monkeypatch.setattr(ev, name, lambda *_, **__: [])
    data = frame()
    data["key"] = [f"C{i % 5}" for i in range(100)]
    data.loc[70:74, "key"] = "NEW"
    result = ev.evaluate_frame(data, "price", "time", ["key"], ["a", "b"], {"dummy": DummyRegressor()},
                               {"group_overlap": 1.0})
    return json.loads(json.dumps(result, default=float))


def _summary(tmp_path: Path, report: dict) -> check.RunSummary:
    path = tmp_path / "eval_run1.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return check.summarize(path)


def test_subgroups_from_the_evaluator_are_rendered(tmp_path: Path, report: dict) -> None:
    run = _summary(tmp_path, report)
    text = check.render([run], run)
    assert run.problems == [] and "신규 단지 MAPE" in text
    assert "| dummy | 10 |" in text


def test_much_worse_unseen_complexes_raise_a_warning(tmp_path: Path, report: dict) -> None:
    report["subgroups"]["dummy"]["seen"]["mape"] = 0.10
    report["subgroups"]["dummy"]["unseen"]["mape"] = 0.25
    assert any("암기" in item for item in _summary(tmp_path, report).warnings)
    report["subgroups"]["dummy"]["unseen"]["mape"] = 0.12
    assert not any("암기" in item for item in _summary(tmp_path, report).warnings)


def test_record_level_fields_are_rejected(tmp_path: Path, report: dict) -> None:
    report["subgroups"]["dummy"]["unseen"]["sample_index"] = [3, 4]
    with pytest.raises(Exception, match="단지 구분"):
        _summary(tmp_path, report)
