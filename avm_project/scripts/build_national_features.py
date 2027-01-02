"""전국 거래 스냅샷에 지역 시세 지수와 같은 필지의 과거 상대 시세를 더해 평가용 데이터셋을 만든다.

설계: docs/national/NATIONAL_DESIGN.md. 모든 피처는 거래월 m 에서 m-2 이전 거래만 쓴다.

사용 예:
    python scripts/build_national_features.py --data-root <...>/loan4u_avm_data \\
        --manifest <...>/manifest.json --table apt_trades

Manifest 는 price, trade_date, complex_id(PNU 19자리), area, floor, build_year, sido_code 를 매핑해야 하고,
거래 취소 표시가 있으면 canceled 로 매핑한다(값이 있는 행은 연구 전체에서 제외).
출력 폴더가 이미 있으면 덮어쓰지 않는다. 종료 코드: 0 정상, 3 입력 구조 오류, 75 인자/파일 오류.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

from exceptions import DataValidationError
from real_data_contract import TableSpec, load_manifest, to_model_frame

EXIT_OK, EXIT_SCHEMA, EXIT_INPUT = 0, 3, 75
REQUIRED = ("price", "trade_date", "complex_id", "area", "floor", "build_year", "sido_code")
# 지수: 거래월 m 의 m-4 ~ m-2. 이력: m-25 ~ m-2. 신고 기한(30일) 때문에 m-1 은 쓰지 않는다.
LAG_MONTHS = 2
INDEX_SPAN = 3
HISTORY_SPAN = 24
MIN_SGG = 30
MIN_DONG = 20
DEFAULT_OUTPUT = "national_stage1"
NOT_CANCELED = ("", "0", "0.0", "false", "n", "nan", "nat", "none", "null", "<na>", "-")


def month_number(dates: pd.Series) -> np.ndarray:
    return (dates.dt.year * 12 + dates.dt.month).to_numpy()


def canceled_mask(frame: pd.DataFrame) -> pd.Series:
    if "canceled" not in frame.columns:
        return pd.Series(False, index=frame.index)
    text = frame["canceled"].astype("string").str.strip().str.lower()
    return (text.notna() & ~text.isin(NOT_CANCELED)).astype(bool)


def usable_rows(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """가격·시점 결과가 아니라 값의 형식만 보고 제외한다. 이유별 건수는 처음 걸린 이유 기준."""
    stamps = frame["trade_date"]
    checks = {
        "canceled": canceled_mask(frame),
        "bad_date": stamps.isna(),
        "bad_price": ~(frame["price"] > 0),
        "bad_area": ~(frame["area"] > 0),
        "bad_floor": frame["floor"].isna(),
        "bad_build_year": ~((frame["build_year"] >= 1900) & (frame["build_year"] <= stamps.dt.year + 3)),
        "bad_sido": frame["sido_code"].isna(),
    }
    dropped = pd.Series(False, index=frame.index)
    counts: dict[str, int] = {}
    for name, mask in checks.items():
        counts[name] = int((mask & ~dropped).sum())
        dropped |= mask
    return frame[~dropped].reset_index(drop=True), counts


def location_codes(frame: pd.DataFrame) -> pd.DataFrame:
    """PNU 앞 5자리가 시군구, 앞 10자리가 법정동. 형식이 틀리면 시도 코드로 대체하고 필지 키는 없음(-1)."""
    pnu = frame["complex_id"].astype("string").str.strip()
    valid = pnu.str.fullmatch(r"\d{19}").fillna(False).astype(bool)
    sido = frame["sido_code"].astype("int64")
    sgg = pd.to_numeric(pnu.where(valid).str[:5], errors="coerce").fillna(sido * 1000).astype("int64")
    dong = pnu.where(valid).str[:10].fillna("sgg" + sgg.astype("string"))
    return pd.DataFrame({
        "sido": sido.to_numpy(), "sgg": sgg.to_numpy(),
        "dong": pd.factorize(dong)[0], "parcel": np.where(valid, pd.factorize(pnu.where(valid))[0], -1)})


def window_stats(keys: np.ndarray, month: np.ndarray, value: np.ndarray, span: int) -> pd.DataFrame:
    """(키, 월) 칸마다 같은 키의 [m-LAG-span+1, m-LAG] 월 값의 중위와 건수."""
    order = np.lexsort((month, keys))
    k, m, v = keys[order], month[order], value[order]
    starts = np.concatenate(([0], np.flatnonzero(np.diff(k)) + 1))
    ends = np.concatenate((starts[1:], [len(k)]))
    parts = []
    for first, last in zip(starts, ends):
        group_month, group_value = m[first:last], v[first:last]
        cells = np.unique(group_month)
        low = np.searchsorted(group_month, cells - LAG_MONTHS - span + 1, side="left")
        high = np.searchsorted(group_month, cells - LAG_MONTHS, side="right")
        median = [np.median(group_value[a:b]) if b > a else np.nan for a, b in zip(low, high)]
        parts.append(pd.DataFrame({"key": k[first], "month": cells, "median": median, "count": high - low}))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["key", "month", "median", "count"])


def lookup(cells: pd.DataFrame, keys: np.ndarray, month: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    got = cells.set_index(["key", "month"]).reindex(pd.MultiIndex.from_arrays([keys, month]))
    return got["median"].to_numpy(dtype=float), got["count"].fillna(0).to_numpy(dtype=float)


def price_index(loc: pd.DataFrame, month: np.ndarray, ppa: np.ndarray) -> pd.DataFrame:
    """시군구 → 시도 → 전국 대체 사슬의 idx_sgg 와 법정동 → 시군구 대체의 idx_dong."""
    levels = {name: lookup(window_stats(codes, month, ppa, INDEX_SPAN), codes, month)
              for name, codes in (("sgg", loc["sgg"].to_numpy()), ("sido", loc["sido"].to_numpy()),
                                  ("nation", np.zeros(len(month), dtype=np.int64)),
                                  ("dong", loc["dong"].to_numpy()))}
    sgg_v, sgg_n = levels["sgg"]
    idx_sgg = np.where(sgg_n >= MIN_SGG, sgg_v, np.where(levels["sido"][1] >= MIN_SGG, levels["sido"][0],
                                                      levels["nation"][0]))
    dong_v, dong_n = levels["dong"]
    return pd.DataFrame({"idx_sgg": idx_sgg, "idx_n_sgg": sgg_n,
                         "idx_dong": np.where(dong_n >= MIN_DONG, dong_v, idx_sgg), "idx_n_dong": dong_n})


def complex_history(loc: pd.DataFrame, month: np.ndarray, ppa: np.ndarray, idx_sgg: np.ndarray,
                    full_window: np.ndarray) -> pd.DataFrame:
    """같은 필지의 과거 거래 '㎡당 가격 ÷ 그 거래월의 idx_sgg' 중위와 건수. 이력이 없으면 1.0 과 0."""
    parcel = loc["parcel"].to_numpy()
    ratio = ppa / idx_sgg
    usable = (parcel >= 0) & full_window & np.isfinite(ratio)
    result = pd.DataFrame({"cx_rel": 1.0, "cx_n": 0.0}, index=range(len(month)))
    if usable.any():
        cells = window_stats(parcel[usable], month[usable], ratio[usable], HISTORY_SPAN)
        median, count = lookup(cells, parcel, month)
        has = (parcel >= 0) & (count > 0)
        result.loc[has, "cx_rel"] = median[has]
        result.loc[has, "cx_n"] = count[has]
    return result


def build_features(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, object]]:
    missing = [name for name in REQUIRED if name not in frame.columns]
    if missing:
        raise KeyError(f"입력에 없는 컬럼: {', '.join(missing)}")
    rows, dropped = usable_rows(frame)
    if rows.empty:
        raise KeyError("사용할 수 있는 행이 없습니다")
    month = month_number(rows["trade_date"])
    ppa = (rows["price"] / rows["area"]).to_numpy(dtype=float)
    loc = location_codes(rows)
    index = price_index(loc, month, ppa)
    full_window = month - (LAG_MONTHS + INDEX_SPAN - 1) >= month.min()
    history = complex_history(loc, month, ppa, index["idx_sgg"].to_numpy(), full_window)
    out = pd.DataFrame({
        "price": rows["price"], "trade_date": rows["trade_date"].dt.strftime("%Y-%m-%d"),
        "complex_id": rows["complex_id"], "area": rows["area"], "floor": rows["floor"],
        "build_year": rows["build_year"], "sido_code": rows["sido_code"],
        "age_years": rows["trade_date"].dt.year - rows["build_year"], "sgg_code": loc["sgg"].to_numpy(),
    }).join(index).assign(ref_value=lambda d: d["area"] * d["idx_dong"]).join(history)
    out = out[full_window].sort_values("trade_date", kind="stable").reset_index(drop=True)
    return out, summarize(len(frame), dropped, out, index[full_window])


def summarize(source_rows: int, dropped: dict[str, int], out: pd.DataFrame, index: pd.DataFrame) -> dict[str, object]:
    """집계만. 개별 거래·주소는 담지 않는다."""
    kept = len(out)
    return {"source_rows": source_rows, "dropped_by_reason": dropped,
            "dropped_for_incomplete_index_window": source_rows - sum(dropped.values()) - kept, "output_rows": kept,
            "date_range": [str(out["trade_date"].min()), str(out["trade_date"].max())] if kept else [],
            "share_sgg_index_from_own_sgg": float((index["idx_n_sgg"] >= MIN_SGG).mean()),
            "share_dong_index_from_own_dong": float((index["idx_n_dong"] >= MIN_DONG).mean()),
            "share_without_complex_history": float((out["cx_n"] == 0).mean())}


def write_dataset(folder: Path, data: pd.DataFrame, summary: dict[str, object]) -> list[str]:
    if folder.exists():
        raise FileExistsError(f"이미 있는 산출물 폴더는 덮어쓰지 않습니다: {folder}")
    folder.mkdir(parents=True)
    data.to_csv(folder / "trades.csv", index=False, encoding="utf-8")
    columns = list(data.columns)
    numeric = [name for name in columns if name not in ("trade_date", "complex_id")]
    manifest = {"schema": "avm.real-data.manifest.v1", "tables": [{
        "name": "trades", "path": "trades.csv", "encoding": "utf-8", "columns": {name: name for name in columns},
        "dtypes": {"trade_date": "datetime", "complex_id": "string", **{name: "numeric" for name in numeric}}}]}
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "build_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return [name for name in columns if name not in ("price", "trade_date", "complex_id")]


def select_spec(manifest: Path, table: str) -> TableSpec:
    specs = [spec for spec in load_manifest(manifest) if spec.name == table]
    if len(specs) != 1:
        raise DataValidationError(f"Manifest 에 테이블 {table!r} 이 하나만 있어야 합니다")
    return specs[0]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 24), b""):
            digest.update(chunk)
    return digest.hexdigest()


def provenance(spec: TableSpec, hash_source: bool) -> dict[str, object]:
    """원천 파일과 빌더 코드의 신원. 경로는 담지 않고 파일명·크기·수정시각만 남긴다."""
    stat = spec.path.stat()
    source = {"file_name": spec.path.name, "size_bytes": stat.st_size,
              "modified_utc": pd.Timestamp(stat.st_mtime, unit="s", tz="UTC").isoformat(),
              "table": spec.table, "sha256": file_sha256(spec.path) if hash_source else None}
    return {"source": source, "builder_sha256": file_sha256(Path(__file__).resolve()),
            "parameters": {"lag_months": LAG_MONTHS, "index_span": INDEX_SPAN, "history_span": HISTORY_SPAN,
                           "min_sgg": MIN_SGG, "min_dong": MIN_DONG}}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--table", required=True)
    parser.add_argument("--output-name", default=DEFAULT_OUTPUT)
    parser.add_argument("--hash-source", action="store_true", help="원천 파일 SHA-256 을 기록(큰 파일은 오래 걸림)")
    args = parser.parse_args(argv)
    try:
        spec = select_spec(args.manifest, args.table)
        data, summary = build_features(to_model_frame(spec))
        summary.update(provenance(spec, args.hash_source))
        features = write_dataset(args.data_root / args.output_name, data, summary)
    except (OSError, DataValidationError) as error:
        print(f"입력/출력 오류: {error}")
        return EXIT_INPUT
    except (KeyError, ValueError) as error:
        print(f"입력 구조 오류: {error}")
        return EXIT_SCHEMA
    print(f"행 {summary['source_rows']:,} -> {summary['output_rows']:,}, 이력 없는 행 비율 "
          f"{summary['share_without_complex_history']:.1%}")
    print("features: " + " ".join(features))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
