"""Materialize original target functions for baseline detector inputs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.detector.baseline import build_baseline_targets  # noqa: E402
from cross_func_vd.detector.io import read_split_ids, write_jsonl  # noqa: E402
from cross_func_vd.detector.splits import SPLIT_NAMES  # noqa: E402
from cross_func_vd.utils.config import load_yaml  # noqa: E402


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--dataset", default="bigvul")
    ap.add_argument("--splits-dir", default=None)
    ap.add_argument("--csv-path", default=None)
    ap.add_argument("--targets-dir", default=None)
    ap.add_argument("--worktree-root", default=None)
    ap.add_argument("--output-dir", default=None)
    ap.add_argument("--splits", nargs="*", default=list(SPLIT_NAMES))
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)
    splits_dir = Path(args.splits_dir or f"outputs/experiments/{args.dataset}/splits")
    dataset_cfg = cfg.get("dataset", {})
    csv_path = Path(args.csv_path or dataset_cfg["csv_path"])
    chunk_size = int(dataset_cfg.get("chunk_size", 5000))
    out_dir = Path(args.output_dir or f"outputs/experiments/{args.dataset}/inputs/baseline_targets")
    sample_ids: list[str] = []
    for split in args.splits:
        sample_ids.extend(read_split_ids(splits_dir / f"{split}.jsonl"))
    sample_ids = list(dict.fromkeys(sample_ids))
    records = build_baseline_targets(
        sample_ids,
        csv_path=csv_path,
        out_dir=out_dir,
        chunk_size=chunk_size,
    )
    write_jsonl(out_dir / "_index.jsonl", records)
    print(f"[baseline-targets] wrote {out_dir} counts={_counts(records)}")
    if any(row["status"] != "ok" for row in records):
        raise SystemExit("[baseline-targets] aborted: CSV validation failed; existing target.c files were not changed")


def _counts(records: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in records:
        out[row["status"]] = out.get(row["status"], 0) + 1
    return out


if __name__ == "__main__":
    main()
