"""Phase 1 entry point: build per-sample cross-function target packages.

Reads everything from Phase 0 artifacts (manifest + function_index +
call_graph + global_anchor_index). The BigVul CSV is NOT touched — by
the time you run this you've already paid for the CPG build, so the
dataset row is fully reflected in `manifest.json` + `samples_index.jsonl`.

For each sample emits four JSON files under
``<output_dir>/<sample_id>/``:
  - target_info.json
  - candidate_callers.json
  - candidate_callees.json
  - target_related_anchors.json

Usage:
    # Default run: caller=2, callee=3 per design-doc §5.3
    python scripts/build_subgraphs.py --config configs/default.yaml

    # Symmetric ablation into a separate output dir
    python scripts/build_subgraphs.py --config configs/default.yaml \
        --caller-depth 2 --callee-depth 2 \
        --output-dir outputs/targets_c2_e2

    # Project filter + limit + force re-write
    python scripts/build_subgraphs.py --config configs/default.yaml \
        --projects tcpdump --limit 50 --force
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

# Allow running this script directly without `pip install -e .`
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.data.sample import Sample                       # noqa: E402
from cross_func_vd.detector.bigvul_targets import load_bigvul_targets  # noqa: E402
from cross_func_vd.pipeline.manifest import (                      # noqa: E402
    CPGEntry,
    Manifest,
    SampleEntry,
)
from cross_func_vd.subgraph import (                               # noqa: E402
    BuilderConfig,
    BuildOutcome,
    SubgraphBuilder,
)
from cross_func_vd.utils.config import load_yaml                   # noqa: E402
from cross_func_vd.utils.logging import setup_logger               # noqa: E402

INDEX_LOG_FILENAME = "_index.jsonl"
MISSES_LOG_FILENAME = "_misses.jsonl"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Build per-sample cross-function subgraph JSONs.",
    )
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--csv-path", default=None)
    ap.add_argument(
        "--baseline-targets-dir",
        default=None,
        help="Read canonical target.c files from this directory instead of scanning the BigVul CSV.",
    )
    ap.add_argument(
        "--limit", type=int, default=None,
        help="Process at most this many samples (post-filter).",
    )
    ap.add_argument(
        "--projects", nargs="*", default=None,
        help="Only process samples whose project is in this list.",
    )
    ap.add_argument(
        "--sample-ids", nargs="*", default=None,
        help="Only process these exact sample ids.",
    )
    ap.add_argument(
        "--caller-depth", type=int, default=None,
        help="Override config.subgraph.caller_depth.",
    )
    ap.add_argument(
        "--callee-depth", type=int, default=None,
        help="Override config.subgraph.callee_depth.",
    )
    ap.add_argument(
        "--output-dir", default=None,
        help="Override config.subgraph.output_dir (e.g. outputs/targets_c2_e2).",
    )
    ap.add_argument(
        "--force", action="store_true",
        help="Re-write subgraph JSONs that already exist on disk.",
    )
    ap.add_argument(
        "--dry-run", action="store_true",
        help="Print what would be built, without loading any CPG bundles.",
    )
    return ap.parse_args()


def build_builder_config(cfg: dict, args: argparse.Namespace) -> BuilderConfig:
    sg = (cfg.get("subgraph") or {})
    return BuilderConfig(
        output_dir=Path(args.output_dir or sg.get("output_dir", "outputs/targets")),
        worktree_root=Path(
            (cfg.get("slicing") or {}).get("worktree_root")
            or (cfg.get("repo") or {}).get("worktree_dir", "data/worktrees")
        ),
        caller_depth=int(args.caller_depth if args.caller_depth is not None else sg.get("caller_depth", 2)),
        callee_depth=int(args.callee_depth if args.callee_depth is not None else sg.get("callee_depth", 3)),
        max_neighbors_per_level=_int_or_none(sg.get("max_neighbors_per_level")),
        max_neighbors_total=_int_or_none(sg.get("max_neighbors_total")),
        force=bool(args.force),
    )


def _int_or_none(v: object) -> int | None:
    """YAML ``null`` -> Python ``None`` (no cap); otherwise coerce to int."""
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def select_samples(
    manifest: Manifest,
    projects: list[str] | None,
    limit: int | None,
    sample_ids: list[str] | None = None,
) -> list[tuple[SampleEntry, CPGEntry]]:
    """Pick samples whose CPG is present in the manifest, group later by cpg_key."""
    out: list[tuple[SampleEntry, CPGEntry]] = []
    project_filter = set(projects) if projects else None
    sample_filter = set(sample_ids) if sample_ids else None

    for sample_id, sample_entry in manifest.samples.items():
        if sample_filter is not None and sample_id not in sample_filter:
            continue
        if project_filter is not None and sample_entry.project not in project_filter:
            continue
        cpg = manifest.cpgs.get(sample_entry.cpg_key)
        if cpg is None:
            continue
        out.append((sample_entry, cpg))
        if limit is not None and len(out) >= limit:
            break
    return out


def group_by_cpg(
    pairs: list[tuple[SampleEntry, CPGEntry]],
) -> list[tuple[CPGEntry, list[SampleEntry]]]:
    """Bucket samples by cpg_key, preserving manifest-insertion order both
    across buckets and within each bucket. Buckets minimize CPG bundle thrash."""
    buckets: dict[str, list[SampleEntry]] = defaultdict(list)
    cpg_by_key: dict[str, CPGEntry] = {}
    order: list[str] = []
    for s, c in pairs:
        if c.cpg_key not in buckets:
            order.append(c.cpg_key)
            cpg_by_key[c.cpg_key] = c
        buckets[c.cpg_key].append(s)
    return [(cpg_by_key[k], buckets[k]) for k in order]


def to_sample(entry: SampleEntry, func_source: str | None = None) -> Sample:
    """Phase 1 only needs sample_id, file_path, func_name — everything else
    is metadata stored alongside on disk. We still populate the standard
    fields so downstream code sees a uniform shape."""
    return Sample(
        sample_id=entry.sample_id,
        project=entry.project,
        repo_url="",                 # not used by Phase 1
        commit_id=entry.commit_id,
        build_commit=entry.build_commit,
        file_path=entry.file_path,
        func_name=entry.func_name,
        func_source=func_source,
        label=entry.label,
        cwe=entry.cwe,
        language=entry.language,
        parent_commit_hint=None,
    )


def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)

    setup_logger(
        log_dir=cfg["pipeline"]["log_dir"],
        level=cfg.get("logging", {}).get("level", "INFO"),
        log_file_name="build_subgraphs.log",
    )
    # Local import so the logger is configured first.
    from loguru import logger

    builder_cfg = build_builder_config(cfg, args)
    logger.info(
        f"[subgraph] config: caller_depth={builder_cfg.caller_depth} "
        f"callee_depth={builder_cfg.callee_depth} "
        f"max_per_level={builder_cfg.max_neighbors_per_level} "
        f"max_total={builder_cfg.max_neighbors_total} "
        f"output_dir={builder_cfg.output_dir} force={builder_cfg.force}"
    )

    manifest = Manifest(
        manifest_path=Path(cfg["pipeline"]["manifest_path"]),
        samples_index_path=Path(cfg["pipeline"]["samples_index_path"]),
        failed_log_path=Path(cfg["pipeline"]["failed_log_path"]),
    )
    pairs = select_samples(manifest, args.projects, args.limit, args.sample_ids)
    logger.info(f"[subgraph] {len(pairs)} sample(s) selected from manifest")

    grouped = group_by_cpg(pairs)
    logger.info(f"[subgraph] grouped into {len(grouped)} CPG bundle(s)")

    if args.dry_run:
        for cpg, samples in grouped:
            logger.info(f"  cpg={cpg.cpg_key:40s}  samples={len(samples)}")
        return

    sample_ids = [sample.sample_id for sample, _ in pairs]
    if args.baseline_targets_dir:
        func_sources, errors = _load_func_sources_from_targets(
            sample_ids,
            Path(args.baseline_targets_dir),
        )
        source_name = str(args.baseline_targets_dir)
    else:
        dataset_cfg = cfg.get("dataset") or {}
        canonical, errors = load_bigvul_targets(
            sample_ids,
            csv_path=Path(args.csv_path or dataset_cfg["csv_path"]),
            chunk_size=int(dataset_cfg.get("chunk_size", 5000)),
        )
        func_sources = {sample_id: target.code for sample_id, target in canonical.items()}
        source_name = str(args.csv_path or dataset_cfg["csv_path"])
    if errors:
        for sample_id, (status, detail) in list(errors.items())[:20]:
            logger.error(f"[subgraph] {sample_id}: {status}: {detail}")
        raise SystemExit(f"[subgraph] cannot load func_before for {len(errors)} selected sample(s)")
    logger.info(f"[subgraph] loaded {len(func_sources)} canonical target(s) from {source_name}")

    builder = SubgraphBuilder(builder_cfg)
    counts: dict[str, int] = defaultdict(int)
    index_path = builder_cfg.output_dir / INDEX_LOG_FILENAME
    misses_path = builder_cfg.output_dir / MISSES_LOG_FILENAME

    with index_path.open("a", encoding="utf-8") as index_f, \
         misses_path.open("a", encoding="utf-8") as misses_f:
        for cpg, samples in grouped:
            for s_entry in samples:
                outcome = builder.build(to_sample(s_entry, func_sources[s_entry.sample_id]), cpg)
                counts[outcome.status] += 1
                _record_outcome(outcome, s_entry, index_f, misses_f)
            builder.release()   # free this CPG's caches before loading the next

    logger.info(f"[subgraph] done. counts={dict(counts)}")
    logger.info(f"[subgraph] index appended to {index_path}")
    logger.info(f"[subgraph] misses appended to {misses_path}")


def _load_func_sources_from_targets(
    sample_ids: list[str],
    baseline_targets_dir: Path,
) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    sources: dict[str, str] = {}
    errors: dict[str, tuple[str, str]] = {}
    for sample_id in sample_ids:
        path = baseline_targets_dir / sample_id / "target.c"
        if not path.is_file():
            errors[sample_id] = ("missing_target_code", f"missing {path}")
            continue
        try:
            code = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as exc:
            errors[sample_id] = ("invalid_target_encoding", f"{path}: {exc}")
            continue
        if not code.strip():
            errors[sample_id] = ("empty_target_code", f"empty {path}")
            continue
        sources[sample_id] = code
    return sources, errors


def _record_outcome(
    outcome: BuildOutcome,
    sample_entry: SampleEntry,
    index_f,
    misses_f,
) -> None:
    """Append a one-line summary per sample.

    Reads the four just-written JSON files for counts. Skips counts when
    the build was skipped (idempotent re-run) or when one of the files is
    missing for any reason.
    """
    row: dict = {
        "sample_id": outcome.sample_id,
        "cpg_key": sample_entry.cpg_key,
        "project": sample_entry.project,
        "status": outcome.status,
    }
    if outcome.detail:
        row["detail"] = outcome.detail
    if (
        outcome.out_dir is not None
        and outcome.out_dir.exists()
        and outcome.status != "skipped"
    ):
        _hydrate_counts_from_disk(outcome.out_dir, row)
    index_f.write(json.dumps(row, ensure_ascii=False) + "\n")
    index_f.flush()

    if outcome.status in {"miss_target", "missing_artifact", "error"}:
        misses_f.write(
            json.dumps(
                asdict(outcome) | {"cpg_key": sample_entry.cpg_key},
                default=str,
                ensure_ascii=False,
            ) + "\n"
        )
        misses_f.flush()


def _hydrate_counts_from_disk(out_dir: Path, row: dict) -> None:
    """Best-effort: read counts from the four output JSONs.

    Failures here are silenced — the row is still useful with just
    ``status`` and ``sample_id``, and a missing file is more interesting
    in the audit script than as a CLI exception.
    """
    try:
        ti = json.loads((out_dir / "target_info.json").read_text(encoding="utf-8"))
        row["target_status"] = (ti.get("target") or {}).get("status")
        row["target_full_name"] = (ti.get("target") or {}).get("full_name")
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    try:
        cc = json.loads((out_dir / "candidate_callers.json").read_text(encoding="utf-8"))
        row["n_callers"] = len(cc.get("callers") or [])
        if cc.get("truncated"):
            row["callers_truncated"] = True
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    try:
        ce = json.loads((out_dir / "candidate_callees.json").read_text(encoding="utf-8"))
        row["n_callees"] = len(ce.get("callees") or [])
        if ce.get("truncated"):
            row["callees_truncated"] = True
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    try:
        an = json.loads((out_dir / "target_related_anchors.json").read_text(encoding="utf-8"))
        row["n_anchors"] = len(an.get("anchors") or [])
    except (FileNotFoundError, json.JSONDecodeError):
        pass


if __name__ == "__main__":
    main()
