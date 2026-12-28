"""AVM 코드가 서로에게서 가져오는 이름이 실제로 있는지 확인한다.

함수 안의 지연 임포트는 그 줄이 실행될 때까지 깨진 것이 드러나지 않는다.
"""
import ast
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import feature_schema

ROOT = Path(__file__).parent.parent
SOURCES = [p for folder in ("app", "scripts", "tests") for p in (ROOT / folder).rglob("*.py")]


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"))


def _module_file(module: str, importer: Path) -> Optional[Path]:
    for base in (importer.parent, ROOT, ROOT / "scripts"):
        target = base.joinpath(*module.split("."))
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if candidate.is_file():
                return candidate
    return None


def _defined(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(_parse(path)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(alias.asname or alias.name).split(".")[0] for alias in node.names}
    return names


def _missing(importer: Path) -> list[str]:
    tree = _parse(importer)
    guarded = {id(n) for block in ast.walk(tree) if isinstance(block, ast.Try) for n in ast.walk(block)}
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ImportFrom) and node.module and node.level == 0) or id(node) in guarded:
            continue
        target = _module_file(node.module, importer)
        if target is None:
            continue
        found += [f"{importer.relative_to(ROOT)}:{node.lineno} {node.module}.{alias.name}"
                  for alias in node.names
                  if alias.name != "*" and alias.name not in _defined(target)
                  and _module_file(f"{node.module}.{alias.name}", importer) is None]
    return found


def test_every_internal_from_import_resolves():
    assert [item for path in SOURCES for item in _missing(path)] == []


def test_saved_feature_schema_is_what_the_server_loads(tmp_path, monkeypatch):
    monkeypatch.setattr(feature_schema, "get_models_path", lambda: tmp_path)

    feature_schema.save_schema(["area_sqm", "floor"])

    assert feature_schema.load_schema() == {"features": ["area_sqm", "floor"], "target": "market_price"}
    assert feature_schema.TARGET not in feature_schema.SERVING_FEATURES


def test_values_computed_from_the_sale_price_are_not_features():
    derived = {"final_sale_price", "price_per_sqm", "debt_to_price_ratio", "price_variance"}

    assert not derived & set(feature_schema.SERVING_FEATURES)
    assert derived <= set(feature_schema.EXCLUDED_COLUMNS)


def test_no_script_builds_a_feature_by_dividing_the_target():
    offenders = [path.name for path in (ROOT / "scripts").rglob("*.py")
                 if "= df['market_price'] / (df['area_sqm']" in path.read_text(encoding="utf-8-sig")]

    assert offenders == []
