#!/usr/bin/env python3
"""
Phase 14.KR - Threshold Checker
모델 성능 임계값 검증 및 배포 승인 결정

합격선(MAPE < 10.5%, R² > 0.84)에 미달한 모델이 하나라도 있거나 모델이 없으면
배포를 막는다.

실행:
    python scripts/phase14_kr_threshold_checker.py --models-dir output/models/korea

종료 코드: 0 승인, 3 차단.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')

MAPE_TARGET = 0.105
R2_TARGET = 0.84
EXIT_BLOCKED = 3


def load_model_metadata(models_dir: Path) -> Dict[str, Dict]:
    """메타데이터 로드"""
    metadata = {}

    for metadata_file in models_dir.glob('*_metadata.json'):
        with open(metadata_file) as f:
            data = json.load(f)
            model_id = data['model_id']
            metadata[model_id] = {
                'mape': data['performance']['test_mape'],
                'r2': data['performance']['test_r2'],
                'n_samples': data['n_samples'],
                'scope': data['scope'],
                'region': data.get('region', 'nationwide'),
            }

    return metadata


def _issues(mape: float, r2: float, mape_target: float, r2_target: float) -> List[str]:
    """미달 사유. NaN 은 비교가 항상 False 라 미달로 잡힌다."""
    issues = []
    if not mape < mape_target:
        issues.append(f"MAPE {mape*100:.2f}% >= target {mape_target*100:.1f}%")
    if not r2 > r2_target:
        issues.append(f"R² {r2:.4f} <= target {r2_target:.2f}")
    return issues


def check_thresholds(
    metadata: Dict[str, Dict],
    mape_target: float = MAPE_TARGET,
    r2_target: float = R2_TARGET,
) -> Dict:
    """모든 모델이 합격선을 넘어야 승인한다."""
    passed: List[Dict] = []
    failed: List[Dict] = []
    for model_id, metrics in metadata.items():
        item = {'model_id': model_id, 'mape': metrics['mape'], 'r2': metrics['r2']}
        issues = _issues(item['mape'], item['r2'], mape_target, r2_target)
        if issues:
            failed.append({**item, 'status': '❌ FAIL', 'issues': issues})
        else:
            passed.append({**item, 'status': '✅ PASS'})

    total = len(metadata)
    summary = {
        'total_models': total,
        'passed': len(passed),
        'failed': len(failed),
        'pass_rate': len(passed) / total if total else 0,
        'avg_mape': sum(m['mape'] for m in metadata.values()) / total if total else 0,
        'avg_r2': sum(m['r2'] for m in metadata.values()) / total if total else 0,
        'mape_target': mape_target,
        'r2_target': r2_target,
        'deployment_approved': total > 0 and not failed,
    }
    return {'timestamp': datetime.now().isoformat(), 'passed': passed, 'failed': failed, 'summary': summary}


def generate_threshold_report(results: Dict, output_path: Path) -> bool:
    """임계값 리포트 생성"""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, 'w') as f:
        json.dump(results, f, indent=2)

    return True


def _print_models(title: str, items: List[Dict]) -> None:
    if not items:
        return
    log.info(f"\n{title} ({len(items)} models):")
    for item in items:
        log.info(f"  {item['model_id']}: MAPE {item['mape']*100:.2f}%, R² {item['r2']:.4f}")
        for issue in item.get('issues', []):
            log.info(f"    - {issue}")


def print_threshold_report(results: Dict) -> None:
    """콘솔 임계값 리포트 출력"""
    summary = results['summary']

    log.info("\n" + "=" * 70)
    log.info("Threshold Check Report")
    log.info("=" * 70)

    log.info("\n📊 Summary:")
    log.info(f"  Total Models: {summary['total_models']}")
    log.info(f"  Passed: {summary['passed']} ✅")
    log.info(f"  Failed: {summary['failed']} ❌")
    log.info(f"  Pass Rate: {summary['pass_rate']*100:.1f}%")

    log.info("\n📈 Performance Metrics:")
    log.info(f"  Avg MAPE: {summary['avg_mape']*100:.2f}% (target: < {summary['mape_target']*100:.1f}%)")
    log.info(f"  Avg R²: {summary['avg_r2']:.4f} (target: > {summary['r2_target']:.2f})")

    _print_models("✅ PASSED", results['passed'])
    _print_models("❌ FAILED", results['failed'])

    deployment_status = '✅ APPROVED' if summary['deployment_approved'] else '❌ BLOCKED'
    log.info(f"\n🎯 Deployment Status: {deployment_status}")

    log.info("\n" + "=" * 70)


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description='Phase 14.KR Threshold Checker')
    parser.add_argument('--models-dir', required=True, help='Directory with trained models')
    parser.add_argument('--mape-target', type=float, default=MAPE_TARGET, help='MAPE must be below this')
    parser.add_argument('--r2-target', type=float, default=R2_TARGET, help='R² must be above this')
    parser.add_argument('--output', default='reports/korea/threshold_check.json')
    args = parser.parse_args(argv)

    models_dir = Path(args.models_dir)
    if not models_dir.exists():
        log.error(f"Models directory not found: {models_dir}")
        return EXIT_BLOCKED

    log.info("🎯 Checking model performance thresholds...")
    results = check_thresholds(load_model_metadata(models_dir), args.mape_target, args.r2_target)
    print_threshold_report(results)

    output_path = Path(args.output)
    generate_threshold_report(results, output_path)
    log.info(f"✅ Report saved: {output_path}")

    return 0 if results['summary']['deployment_approved'] else EXIT_BLOCKED


if __name__ == '__main__':
    raise SystemExit(main())
