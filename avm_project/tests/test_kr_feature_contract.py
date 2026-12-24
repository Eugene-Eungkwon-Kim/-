"""학습 데이터의 입력 열과 Python·Android·iOS 추론의 입력 순서가 같아야 한다."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import phase14_2_kr_inference as inference
from phase13_korea_model_trainer import KoreaModelTrainer
from phase13_real_data_kr import KoreaCollector

MOBILE_SOURCES = {
    "android": ("android_app/Loan4U_Android/app/src/main/kotlin/com/loan4u/features/FeatureEngineering.kt",
                r"val featureOrder = listOf\((.*?)\n    \)"),
    "ios": ("ios_app/Loan4U_iOS/Features/FeatureEngineering.swift",
            r"static let featureOrder: \[String\] = \[(.*?)\n    \]"),
}


def _trained_columns() -> list:
    frame = KoreaCollector().collect_enriched(n_records=200)
    return KoreaModelTrainer.prepare_training_data(None, frame)[2]


def test_python_contract_matches_training_columns() -> None:
    assert inference.load_contract() == _trained_columns()


@pytest.mark.parametrize("platform", sorted(MOBILE_SOURCES))
def test_mobile_contract_matches_python(platform: str) -> None:
    path, pattern = MOBILE_SOURCES[platform]
    block = re.search(pattern, (ROOT / path).read_text(encoding="utf-8"), re.S)

    assert block and re.findall(r'"([^"]+)"', block.group(1)) == inference.load_contract()


def test_vector_marks_only_the_requested_region(monkeypatch: pytest.MonkeyPatch) -> None:
    macro = {name: 0.0 for name in inference.load_contract()}
    monkeypatch.setattr(inference, "load_macro", lambda: macro)
    monkeypatch.setattr(inference, "load_region_meta", lambda: {})

    feats = inference.build_features("Busan", 84.0, 2015)

    assert [n for n, v in feats.items() if n.startswith("region_") and v == 1.0] == ["region_Busan"]
    assert inference.build_feature_vector("Busan", 84.0, 2015).shape == (1, len(inference.load_contract()))
