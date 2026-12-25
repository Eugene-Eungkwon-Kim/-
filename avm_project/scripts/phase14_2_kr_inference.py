#!/usr/bin/env python3
"""
Phase 14.2.KR - Shared Inference Contract (Single Source of Truth)

Builds the exact 32-feature vector the KR models were trained on, in the
trained column order, from a minimal property input plus a macro snapshot.

This module is the canonical reference; iOS (Swift) and Android (Kotlin)
feature engineering MUST reproduce build_feature_vector() identically.

FEATURE_ORDER is the training data's numeric columns minus leak patterns;
tests/test_kr_feature_contract.py checks it against training, iOS and Android.
"""

from typing import Dict, List

import numpy as np

TRAINED_REGIONS = (
    'Seoul', 'Busan', 'Daegu', 'Incheon', 'Daejeon',
    'Gwangju', 'Ulsan', 'Gyeonggi', 'Gangwon', 'Chungbuk',
)

FEATURE_ORDER = (
    'area_m2', 'year_built', 'latitude', 'longitude', 'building_age',
    'interest_rate', 'gdp_growth', 'inflation_rate', 'economic_stress',
    'avg_ltv', 'avg_interest_rate', 'jeonse_ratio', 'is_gangnam',
    'gangnam_premium', 'age_depreciation', 'ltv_impact', 'rate_impact',
    'jeonse_adjustment', 'economic_stress_factor', 'rate_sensitivity',
    'brand_premium', 'price_per_pyeong',
    *(f'region_{name}' for name in TRAINED_REGIONS),
)


def load_contract() -> List[str]:
    return list(FEATURE_ORDER)


# 값은 Android/iOS 앱과 같아야 한다 (tests/test_kr_feature_contract.py).
# 설정 JSON 은 .gitignore(*.json) 때문에 저장소에 없어 코드에 둔다.
MACRO_SNAPSHOT = {
    'interest_rate': 0.035, 'gdp_growth': 0.022, 'inflation_rate': 0.028,
    'economic_stress': 0.07, 'avg_ltv': 0.737646, 'avg_interest_rate': 0.042403,
    'jeonse_ratio': 0.363643, 'ltv_impact': 0.368823, 'rate_impact': -0.084806,
    'jeonse_adjustment': 0.400007, 'economic_stress_factor': -0.105,
    'rate_sensitivity': -0.0,
}

# 지역: (위도, 경도, 브랜드 계수)
REGION_META = {
    'Seoul': (37.22849, 127.534287, 1.0),
    'Busan': (37.301888, 127.646675, 1.04),
    'Gyeonggi': (37.260923, 127.602947, 1.04),
    'Daegu': (37.231418, 127.409407, 1.04),
    'Incheon': (37.280423, 127.209532, 1.04),
}


def load_macro() -> Dict[str, float]:
    return dict(MACRO_SNAPSHOT)


def load_region_meta() -> Dict[str, Dict[str, float]]:
    return {name: {'latitude': lat, 'longitude': lon, 'brand_premium': brand}
            for name, (lat, lon, brand) in REGION_META.items()}


def age_depreciation(building_age: float) -> float:
    """Training age_factor: piecewise depreciation by building age."""
    if building_age <= 5:
        return 1.0
    if building_age <= 10:
        return 0.95
    if building_age <= 15:
        return 0.88
    if building_age <= 20:
        return 0.78
    return 0.65


def build_features(
    region: str,
    area_m2: float,
    year_built: int,
    current_year: int = 2026,
) -> Dict[str, float]:
    """Compute all 32 named features deterministically."""
    macro = load_macro()
    meta = load_region_meta().get(region, {})

    building_age = float(current_year - year_built)
    feats: Dict[str, float] = {
        'area_m2': float(area_m2),
        'year_built': float(year_built),
        'latitude': float(meta.get('latitude', 37.5)),
        'longitude': float(meta.get('longitude', 127.0)),
        'building_age': building_age,
        'interest_rate': macro['interest_rate'],
        'gdp_growth': macro['gdp_growth'],
        'inflation_rate': macro['inflation_rate'],
        'economic_stress': macro['economic_stress'],
        'avg_ltv': macro['avg_ltv'],
        'avg_interest_rate': macro['avg_interest_rate'],
        'jeonse_ratio': macro['jeonse_ratio'],
        'is_gangnam': float(meta.get('is_gangnam', 0)),
        'gangnam_premium': float(meta.get('gangnam_premium', 0.0)),
        'age_depreciation': age_depreciation(building_age),
        'ltv_impact': macro['ltv_impact'],
        'rate_impact': macro['rate_impact'],
        'jeonse_adjustment': macro['jeonse_adjustment'],
        'economic_stress_factor': macro['economic_stress_factor'],
        'rate_sensitivity': macro['rate_sensitivity'],
        'brand_premium': float(meta.get('brand_premium', 1.0)),
        'price_per_pyeong': float(area_m2) / 3.3,
        **{f'region_{name}': float(name == region) for name in TRAINED_REGIONS},
    }
    return feats


def build_feature_vector(
    region: str,
    area_m2: float,
    year_built: int,
    current_year: int = 2026,
) -> np.ndarray:
    """Ordered [1, 32] float32 vector matching the trained column order."""
    order = load_contract()
    feats = build_features(region, area_m2, year_built, current_year)
    vec = np.array([[feats[name] for name in order]], dtype=np.float32)
    return vec
