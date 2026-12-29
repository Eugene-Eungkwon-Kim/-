"""특성 스키마"""
import json
from pathlib import Path
from typing import Any, Dict, Optional

from data_path_config import get_models_path


TARGET = "market_price"

# 학습/서빙 공통 특성(순서 = 모델 입력 순서). 서빙(PropertyData)이 모두 제공할 수 있는 수치만 둔다.
SERVING_FEATURES = [
    "area_sqm", "year_built", "floor", "total_floor", "rooms", "bathrooms", "parking", "original_price",
    "appraised_price", "outstanding_debt", "transaction_count_1y", "ltv", "loan_term_months", "days_on_market",
    "appraisal_rounds", "age_years",
]

# final_sale_price 와 numeric_*, 그리고 매각가로 계산한 파생값은 타깃이 섞여 있어 누수다.
EXCLUDED_COLUMNS = [
    "property_id", "final_sale_price", "price_per_sqm", "debt_to_price_ratio", "price_variance", "numeric_mean", "numeric_std", "numeric_max", "numeric_min",
    "property_type", "region", "district", "condition", TARGET,
]


def save_schema(features: list[str], target: str = TARGET, path: Optional[Path] = None) -> Path:
    """학습에 실제로 쓴 특성 목록을 서빙이 읽는 위치에 저장한다."""
    path = path or get_models_path() / "feature_schema.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"features": features, "target": target}, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    return path


def load_schema() -> Dict[str, Any]:
    """models/feature_schema.json에서 학습 시점 특성 스키마를 로드한다."""
    schema_path = get_models_path() / "feature_schema.json"
    with open(schema_path, encoding="utf-8") as f:
        return json.load(f)
