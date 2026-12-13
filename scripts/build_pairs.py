"""Phase 2 entry point: build target-aware source/sink candidate pairs."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.pairing import PairingConfig, PairingOutcome, PairingPipeline  # noqa: E402
from cross_func_vd.pairing.writer import TARGET_RELEVANT_PAIRS_FILE  # noqa: E402
from cross_func_vd.pipeline.manifest import Manifest, SampleEntry  # noqa: E402
from cross_func_vd.utils.config import load_yaml  # noqa: E402
from cross_func_vd.utils.logging import setup_logger  # noqa: E402

INDEX_LOG_FILENAME = "_index.jsonl"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build Phase 2 candidate pair JSONs.")
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--targets-dir", default=None, help="Override Phase 1 output dir.")
    ap.add_argument("--output-dir", default=None, help="Override Phase 2 output dir.")
    ap.add_argument("--projects", nargs="*", default=None)
    ap.add_argument("--sample-ids", nargs="*", default=None, help="Only process these exact sample ids.")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)
    setup_logger(
        log_dir=cfg["pipeline"]["log_dir"],
        level=cfg.get("logging", {}).get("level", "INFO"),
        log_file_name="build_pairs.log",
    )
    from loguru import logger

    targets_dir = Path(args.targets_dir or cfg.get("subgraph", {}).get("output_dir", "outputs/targets"))
    output_dir = Path(args.output_dir or cfg.get("pairing", {}).get("output_dir", "outputs/pairs"))
    selected = select_samples(_manifest(cfg), targets_dir, args.projects, args.limit, args.sample_ids)
    logger.info(f"[pairing] selected {len(selected)} sample(s)")

    if args.dry_run:
        for sample in selected:
            logger.info(f"  {sample.sample_id}")
        return

    pipeline = PairingPipeline(PairingConfig(output_dir=output_dir, force=args.force))
    counts: dict[str, int] = defaultdict(int)
    index_path = output_dir / INDEX_LOG_FILENAME
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("a", encoding="utf-8") as index_f:
        for sample in selected:
            out_dir = output_dir / sample.sample_id
            if not args.force and (out_dir / TARGET_RELEVANT_PAIRS_FILE).exists():
                outcome = PairingOutcome(sample.sample_id, "skipped", out_dir, "output exists")
            else:
                outcome = pipeline.build(targets_dir / sample.sample_id)
            counts[outcome.status] += 1
            _record(outcome, sample, index_f)

    logger.info(f"[pairing] done. counts={dict(counts)}")
    logger.info(f"[pairing] index appended to {index_path}")


def select_samples(
    manifest: Manifest,
    targets_dir: Path,
    projects: list[str] | None,
    limit: int | None,
    sample_ids: list[str] | None = None,
) -> list[SampleEntry]:
    out: list[SampleEntry] = []
    project_filter = set(projects) if projects else None
    sample_filter = set(sample_ids) if sample_ids else None
    for sample in manifest.samples.values():
        if sample_filter is not None and sample.sample_id not in sample_filter:
            continue
        if project_filter is not None and sample.project not in project_filter:
            continue
        if not (targets_dir / sample.sample_id).exists():
            continue
        out.append(sample)
        if limit is not None and len(out) >= limit:
            break
    return out


def _manifest(cfg: dict) -> Manifest:
    return Manifest(
        manifest_path=Path(cfg["pipeline"]["manifest_path"]),
        samples_index_path=Path(cfg["pipeline"]["samples_index_path"]),
        failed_log_path=Path(cfg["pipeline"]["failed_log_path"]),
    )


def _record(outcome: PairingOutcome, sample: SampleEntry, index_f) -> None:
    index_f.write(json.dumps(asdict(outcome) | {
        "sample_id": sample.sample_id,
        "cpg_key": sample.cpg_key,
        "project": sample.project,
    }, default=str, ensure_ascii=False) + "\n")
    index_f.flush()


if __name__ == "__main__":
    main()
