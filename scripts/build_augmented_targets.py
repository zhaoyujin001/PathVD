"""Phase 6 entry point: insert detector comments before target functions."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.augmentation import TargetAugmentationBuilder, TargetAugmentationConfig  # noqa: E402
INDEX_LOG_FILENAME = "_index.jsonl"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline-targets-dir", required=True)
    ap.add_argument("--summaries-dir", default="outputs/llm_summaries")
    ap.add_argument("--output-dir", default="outputs/augmented_targets")
    ap.add_argument("--sample-ids", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--recent", action="store_true")
    ap.add_argument("--force", action="store_true")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    baseline_targets_dir = Path(args.baseline_targets_dir)
    summaries_dir = Path(args.summaries_dir)
    output_dir = Path(args.output_dir)
    builder = TargetAugmentationBuilder(
        TargetAugmentationConfig(output_dir=output_dir, force=args.force)
    )
    samples = _select_samples(baseline_targets_dir, summaries_dir, args.sample_ids, args.limit, args.recent)
    print(f"[target-augmentation] selected {len(samples)} sample(s)")

    counts: dict[str, int] = {}
    index_path = output_dir / INDEX_LOG_FILENAME
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("a", encoding="utf-8") as index_f:
        for target_dir in samples:
            outcome = builder.run(target_dir, summaries_dir / target_dir.name)
            counts[outcome.status] = counts.get(outcome.status, 0) + 1
            index_f.write(json.dumps(asdict(outcome), default=str, ensure_ascii=False) + "\n")
            index_f.flush()
            suffix = f" detail={outcome.detail}" if outcome.detail else ""
            print(f"[target-augmentation] {target_dir.name}: {outcome.status}{suffix}")

    print(f"[target-augmentation] done. counts={counts}")
    print(f"[target-augmentation] index appended to {index_path}")


def _select_samples(
    targets_dir: Path,
    summaries_dir: Path,
    sample_ids: list[str] | None,
    limit: int | None,
    recent: bool,
) -> list[Path]:
    if sample_ids:
        samples = [targets_dir / sample_id for sample_id in sample_ids]
    elif summaries_dir.exists():
        samples = [targets_dir / p.name for p in summaries_dir.iterdir() if p.is_dir()]
    else:
        samples = []
    if recent:
        samples = sorted(samples, key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    else:
        samples = sorted(samples, key=lambda p: p.name)
    return samples[:limit] if limit is not None else samples


if __name__ == "__main__":
    main()
