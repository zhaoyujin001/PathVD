"""Build LLM summaries and augmented target files under one run directory."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.augmentation import LlmAugmentationBuilder, LlmAugmentationConfig  # noqa: E402
from cross_func_vd.llm_summary.builder import SUMMARY_INPUT_FILE  # noqa: E402
from cross_func_vd.llm_summary.providers import make_provider  # noqa: E402
from cross_func_vd.utils.paths import sanitize_filename  # noqa: E402

INDEX_LOG_FILENAME = "_index.jsonl"
TARGET_FILE = "target.c"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--slices-dir", default="outputs/slices")
    ap.add_argument("--baseline-targets-dir", required=True)
    ap.add_argument("--output-dir", default="outputs/augmented_targets")
    ap.add_argument("--run-name", default=None, help="Subdirectory under --output-dir. Defaults to model/provider name.")
    ap.add_argument("--provider", default="mock", choices=["mock", "openai", "openai_compatible"])
    ap.add_argument("--model", default=None, help="Required for API-backed providers.")
    ap.add_argument("--base-url", default=None, help="Base URL for --provider openai_compatible.")
    ap.add_argument("--api-key-env", default="OPENAI_API_KEY", help="Environment variable containing the provider API key.")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-output-tokens", type=int, default=256)
    ap.add_argument("--sample-ids", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--recent", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--force", action="store_true")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    slices_dir = Path(args.slices_dir)
    baseline_targets_dir = Path(args.baseline_targets_dir)
    run_name = sanitize_filename(args.run_name or args.model or args.provider)
    provider = make_provider(
        args.provider,
        model=args.model,
        temperature=args.temperature,
        max_output_tokens=args.max_output_tokens,
        base_url=args.base_url,
        api_key_env=args.api_key_env,
    )
    builder = LlmAugmentationBuilder(
        LlmAugmentationConfig(
            output_dir=Path(args.output_dir),
            run_name=run_name,
            debug=args.debug,
            force=args.force,
        ),
        provider,
    )
    samples = _select_samples(slices_dir, baseline_targets_dir, args.sample_ids, args.limit, args.recent)
    print(f"[llm-augmentation] run={run_name} selected {len(samples)} sample(s)")

    counts: dict[str, int] = {}
    index_path = builder.run_dir / INDEX_LOG_FILENAME
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("a", encoding="utf-8") as index_f:
        for slice_dir in samples:
            outcome = builder.run(slice_dir, baseline_targets_dir / slice_dir.name)
            counts[outcome.status] = counts.get(outcome.status, 0) + 1
            index_f.write(json.dumps(asdict(outcome), default=str, ensure_ascii=False) + "\n")
            index_f.flush()
            suffix = f" detail={outcome.detail}" if outcome.detail else ""
            print(f"[llm-augmentation] {slice_dir.name}: {outcome.status}{suffix}")

    print(f"[llm-augmentation] done. counts={counts}")
    print(f"[llm-augmentation] index appended to {index_path}")


def _select_samples(
    slices_dir: Path,
    baseline_targets_dir: Path,
    sample_ids: list[str] | None,
    limit: int | None,
    recent: bool,
) -> list[Path]:
    if sample_ids:
        samples = [slices_dir / sample_id for sample_id in sample_ids]
    elif slices_dir.exists():
        samples = [
            p
            for p in slices_dir.iterdir()
            if p.is_dir()
            and (p / SUMMARY_INPUT_FILE).exists()
            and (baseline_targets_dir / p.name / TARGET_FILE).exists()
        ]
    else:
        samples = []
    if recent:
        samples = sorted(samples, key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    else:
        samples = sorted(samples, key=lambda p: p.name)
    return samples[:limit] if limit is not None else samples


if __name__ == "__main__":
    main()
