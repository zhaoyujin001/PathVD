"""Phase 4 entry point: build path-driven slices from existing worktrees."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.pipeline.manifest import Manifest, SampleEntry  # noqa: E402
from cross_func_vd.slicing import SliceConfig, SliceOutcome, SlicingPipeline  # noqa: E402
from cross_func_vd.slicing.writer import SLICES_FILE  # noqa: E402
from cross_func_vd.utils.config import load_yaml  # noqa: E402
from cross_func_vd.utils.logging import setup_logger  # noqa: E402

INDEX_LOG_FILENAME = "_index.jsonl"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build Phase 4 slice JSONs.")
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--targets-dir", default=None, help="Override Phase 1 output dir.")
    ap.add_argument("--evidence-dir", default=None, help="Override Phase 3 output dir.")
    ap.add_argument("--output-dir", default=None, help="Override Phase 4 output dir.")
    ap.add_argument("--worktree-root", default=None, help="Override existing worktree root.")
    ap.add_argument("--projects", nargs="*", default=None)
    ap.add_argument("--sample-ids", nargs="*", default=None, help="Only process these exact sample ids.")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--max-paths-per-sample", type=int, default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)
    setup_logger(
        log_dir=cfg["pipeline"]["log_dir"],
        level=cfg.get("logging", {}).get("level", "INFO"),
        log_file_name="build_slices.log",
    )
    from loguru import logger

    targets_dir = Path(args.targets_dir or cfg.get("subgraph", {}).get("output_dir", "outputs/targets"))
    evidence_dir = Path(args.evidence_dir or cfg.get("resolved_evidence_path", {}).get("output_dir", "outputs/resolved_evidence_paths"))
    sl_cfg = cfg.get("slicing", {})
    output_dir = Path(args.output_dir or sl_cfg.get("output_dir", "outputs/slices"))
    worktree_root = Path(args.worktree_root or sl_cfg.get("worktree_root", "data/worktrees"))
    selected = select_samples(_manifest(cfg), targets_dir, evidence_dir, args.projects, args.limit, args.sample_ids)
    logger.info(f"[slicing] selected {len(selected)} sample(s)")

    if args.dry_run:
        for sample in selected:
            logger.info(f"  {sample.sample_id}")
        return

    pipeline = SlicingPipeline(SliceConfig(
        output_dir=output_dir,
        worktree_root=worktree_root,
        context_lines=int(sl_cfg.get("context_lines", 2)),
        max_segments_per_path=int(sl_cfg.get("max_segments_per_path", 8)),
        max_paths_per_sample=args.max_paths_per_sample if args.max_paths_per_sample is not None else sl_cfg.get("max_paths_per_sample"),
        verified_only=bool(sl_cfg.get("verified_only", True)),
        force=args.force,
    ))
    counts: dict[str, int] = defaultdict(int)
    index_path = output_dir / INDEX_LOG_FILENAME
    index_path.parent.mkdir(parents=True, exist_ok=True)
    sample_index_path = Path(cfg["pipeline"]["samples_index_path"])
    with index_path.open("a", encoding="utf-8") as index_f:
        for sample in selected:
            out_dir = output_dir / sample.sample_id
            if not args.force and (out_dir / SLICES_FILE).exists():
                outcome = SliceOutcome(sample.sample_id, "skipped", out_dir, "output exists")
            else:
                outcome = pipeline.run(targets_dir / sample.sample_id, evidence_dir / sample.sample_id, sample_index_path)
            counts[outcome.status] += 1
            _record(outcome, sample, index_f)

    logger.info(f"[slicing] done. counts={dict(counts)}")
    logger.info(f"[slicing] index appended to {index_path}")


def select_samples(
    manifest: Manifest,
    targets_dir: Path,
    evidence_dir: Path,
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
        target_related = targets_dir / sample.sample_id / "target_related_anchors.json"
        if not target_related.exists() and not (evidence_dir / sample.sample_id).exists():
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


def _record(outcome: SliceOutcome, sample: SampleEntry, index_f) -> None:
    index_f.write(json.dumps(asdict(outcome) | {
        "sample_id": sample.sample_id,
        "cpg_key": sample.cpg_key,
        "project": sample.project,
    }, default=str, ensure_ascii=False) + "\n")
    index_f.flush()


if __name__ == "__main__":
    main()
