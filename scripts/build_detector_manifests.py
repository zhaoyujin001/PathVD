"""Build detector manifests with sample_id, label, and code_path."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.detector.io import load_sample_index, write_json  # noqa: E402
from cross_func_vd.detector.manifests import build_detector_manifests  # noqa: E402


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", default="bigvul")
    ap.add_argument("--detector", default="codebert")
    ap.add_argument("--variant", required=True, help="baseline or LLM run name such as deepseek-chat.")
    ap.add_argument("--samples-index", default="outputs/samples_index.jsonl")
    ap.add_argument("--splits-dir", default=None)
    ap.add_argument("--baseline-dir", default=None)
    ap.add_argument("--augmented-root", default=None)
    ap.add_argument("--output-dir", default=None)
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    base = Path(f"outputs/experiments/{args.dataset}")
    out_dir = Path(args.output_dir or base / "detector_manifests" / args.detector / args.variant)
    counts = build_detector_manifests(
        split_dir=Path(args.splits_dir or base / "splits"),
        sample_index=load_sample_index(Path(args.samples_index)),
        output_dir=out_dir,
        variant=args.variant,
        baseline_dir=Path(args.baseline_dir or base / "inputs" / "baseline_targets"),
        augmented_root=Path(args.augmented_root or base / "inputs" / "llm_augmented"),
    )
    write_json(out_dir / "manifest_meta.json", {
        "dataset": args.dataset,
        "detector": args.detector,
        "variant": args.variant,
        "counts": counts,
    })
    print(f"[detector-manifests] wrote {out_dir} counts={counts}")


if __name__ == "__main__":
    main()
