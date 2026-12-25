"""collect_stage1_rtms: 평가기가 그대로 읽는 산출물, 이어받기, 오류 분류."""
import csv
import shlex
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import collect_stage1_rtms as collector
import real_data_eval as ev
from app.integrations.http_client import AuthFetchError, SchemaFetchError, TransientFetchError
from app.integrations.korea_api import KoreaLandAPI, TransactionRecord

RNG = np.random.default_rng(11)


def _record(year: int, month: int, day: int, **changes) -> TransactionRecord:
    area = float(RNG.uniform(40, 140))
    values = {"sgg_code": "11680", "address_dong": "역삼동", "address_jibun": "1",
              "complex_name": f"단지{RNG.integers(0, 5000)}", "property_type": "아파트",
              "contract_year": year, "contract_month": month, "contract_day": day,
              "exclusive_area": area, "floor": int(RNG.integers(1, 25)), "build_year": int(RNG.integers(1990, 2020)),
              "price_manwon": int(30000 + area * 150 + RNG.normal(0, 15000))}
    values.update(changes)
    return TransactionRecord(**values)


def _fetch(sgg, year, month):
    return [_record(year, month, day) for day in range(1, 29)]


def _run(root: Path, fetch, start="202301", end="202403") -> int:
    return collector.main(["--data-root", str(root), "--sgg", "11680", "--start", start, "--end", end], fetch=fetch)


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(collector.time, "sleep", lambda _: None)


def test_output_is_accepted_by_the_development_evaluation(tmp_path, monkeypatch):
    root = tmp_path / "loan4u_avm_data"
    assert _run(root, _fetch) == 0
    monkeypatch.setattr(ev, "model_registry", lambda: {"linear": __import__("sklearn.linear_model").linear_model.LinearRegression()})

    report = ev.run(root, "price", "trade_date", ["complex_id"], manifest=root / "rtms_stage1" / "manifest.json",
                    table="trades", features=["area", "floor", "build_year"], study_dir=tmp_path / "study",
                    audit_thresholds={"correlation": 1, "dependence": 9, "split_gap": 9, "group_overlap": 1})

    assert report["phase"] == "development" and report["models"]


def test_district_is_a_feature_when_more_than_one_is_collected(tmp_path, capsys):
    root = tmp_path / "loan4u_avm_data"
    fetch = lambda sgg, year, month: [_record(year, month, 1, sgg_code=sgg)]
    args = ["--data-root", str(root), "--sgg", "11680", "11650", "--start", "202301", "--end", "202301"]

    assert collector.main(args, fetch=fetch) == 0

    with (root / "rtms_stage1" / "trades.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [(r["sgg_11680"], r["sgg_11650"]) for r in rows] == [("1", "0"), ("0", "1")]
    assert "--features area floor build_year sgg_11680 sgg_11650 " in capsys.readouterr().out
    assert collector.region_features(["11680"]) == []


def test_rows_missing_a_feature_are_left_out():
    base = dict(year=2023, month=1, day=1)
    assert collector.to_row(_record(**base)) is not None
    for change in ({"build_year": None}, {"floor": 0}, {"exclusive_area": 0.0}):
        assert collector.to_row(_record(**base, **change)) is None


def test_rerun_fetches_only_missing_units(tmp_path):
    root, calls = tmp_path / "loan4u_avm_data", []

    def flaky(sgg, year, month):
        calls.append((year, month))
        if month == 2 and calls.count((year, month)) == 1:
            raise TransientFetchError("503")
        return _fetch(sgg, year, month)

    assert _run(root, flaky, end="202303") == 0
    assert _run(root, flaky, end="202303") == 0

    assert calls == [(2023, 1), (2023, 2), (2023, 3), (2023, 2)]
    with (root / "rtms_stage1" / "trades.csv").open(encoding="utf-8") as handle:
        assert len(list(csv.DictReader(handle))) == 84


def test_auth_error_stops_immediately(tmp_path):
    calls = []

    def denied(*unit):
        calls.append(unit)
        raise AuthFetchError("SERVICE KEY")

    assert _run(tmp_path / "loan4u_avm_data", denied) == 2 and len(calls) == 1


def test_schema_error_is_reported_and_others_continue(tmp_path):
    def broken(sgg, year, month):
        if month == 1:
            raise SchemaFetchError("unexpected xml")
        return _fetch(sgg, year, month)

    root = tmp_path / "loan4u_avm_data"
    assert _run(root, broken, end="202302") == 3
    assert (root / "rtms_stage1" / "raw" / "11680_202302.csv").exists()


@pytest.mark.parametrize("folder,start", [("other_name", "202301"), ("loan4u_avm_data", "202313")])
def test_bad_arguments_exit_75(tmp_path, folder, start):
    assert _run(tmp_path / folder, _fetch, start=start) == 75


def test_missing_key_exits_2(tmp_path, monkeypatch):
    for name in collector.KEY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    assert _run(tmp_path / "loan4u_avm_data", None) == 2


def _xml(area_tag: str, cancelled: str = "") -> str:
    item = (f"<item><aptNm>A</aptNm><umdNm>B</umdNm><dealYear>2023</dealYear><dealMonth>1</dealMonth>"
            f"<dealDay>2</dealDay><dealAmount>80,000</dealAmount><{area_tag}>84.9</{area_tag}>"
            f"<floor>3</floor><buildYear>2005</buildYear><cdealType>{cancelled}</cdealType></item>")
    return f"<response><header><resultCode>000</resultCode></header><body><items>{item}</items></body></response>"


def test_items_that_cannot_be_parsed_are_a_schema_error():
    api = KoreaLandAPI(api_key="k")

    assert len(api._parse_xml(_xml("excluUseAr"), "11680", "아파트")) == 1
    assert api._parse_xml(_xml("excluUseAr", cancelled="O"), "11680", "아파트") == []
    with pytest.raises(SchemaFetchError):
        api._parse_xml(_xml("renamedArea"), "11680", "아파트")


def test_losing_a_feature_for_every_trade_is_reported_and_retried(tmp_path):
    root = tmp_path / "loan4u_avm_data"

    def no_build_year(sgg, year, month):
        return [_record(year, month, day, build_year=None) for day in range(1, 29)]

    assert _run(root, no_build_year, end="202301") == 3
    assert _run(root, _fetch, end="202301") == 0
    with (root / "rtms_stage1" / "trades.csv").open(encoding="utf-8") as handle:
        assert len(list(csv.DictReader(handle))) == 28


def test_a_month_still_open_for_filing_is_fetched_again(tmp_path):
    today = date.today()
    this_month = f"{today.year}{today.month:02d}"
    root, size = tmp_path / "loan4u_avm_data", {"n": 4}

    def growing(sgg, year, month):
        return [_record(year, month, day) for day in range(1, size["n"] + 1)]

    _run(root, growing, start=this_month, end=this_month)
    size["n"] = 20
    _run(root, growing, start=this_month, end=this_month)

    with (root / "rtms_stage1" / "trades.csv").open(encoding="utf-8") as handle:
        assert len(list(csv.DictReader(handle))) == 20


def test_next_command_quotes_paths_with_spaces(tmp_path):
    root = tmp_path / "Eugene Kim" / "loan4u_avm_data"

    command = collector.next_command(root, ["11680"])

    parts = shlex.split(command, posix=False)
    assert f'"{root}"' in parts and f'"{root / "rtms_stage1" / "manifest.json"}"' in command
