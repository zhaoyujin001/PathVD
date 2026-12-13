"""Discover evidence paths from Phase 0 target-neighborhood anchors.

This experiment deliberately does not read Phase 3 ranked_paths.json. Endpoints
come from outputs/targets/<sample_id>/target_related_anchors.json, which is
already bounded by the configured caller/callee neighborhood. Joern is then
allowed to prove dataflow through the whole CPG.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.cpg.joern_runner import JoernRunner  # noqa: E402
from cross_func_vd.pipeline.manifest import Manifest, SampleEntry  # noqa: E402
from cross_func_vd.utils.config import load_yaml  # noqa: E402
from cross_func_vd.utils.logging import setup_logger  # noqa: E402

TARGET_RELATED_ANCHORS_FILE = "target_related_anchors.json"
RESOLVED_PATHS_FILE = "resolved_evidence_paths.json"
REPORT_FILE = "path_resolution_report.json"
INDEX_LOG_FILENAME = "_index.jsonl"


@dataclass(slots=True)
class DiscoveryOutcome:
    sample_id: str
    status: str
    out_dir: Path
    detail: str | None = None


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument("--targets-dir", default=None)
    ap.add_argument("--output-dir", default="outputs/global_resolved_evidence_paths")
    ap.add_argument("--script", default="scripts/discover_global_paths.sc")
    ap.add_argument("--projects", nargs="*", default=None)
    ap.add_argument("--sample-ids", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--danger-kinds", nargs="*", default=None)
    ap.add_argument("--max-sinks-per-sample", type=int, default=20)
    ap.add_argument("--max-sources-per-sink", type=int, default=30)
    ap.add_argument("--max-flows", type=int, default=3)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)
    setup_logger(
        log_dir=cfg["pipeline"]["log_dir"],
        level=cfg.get("logging", {}).get("level", "INFO"),
        log_file_name="discover_global_evidence_paths.log",
    )

    manifest = Manifest(
        manifest_path=Path(cfg["pipeline"]["manifest_path"]),
        samples_index_path=Path(cfg["pipeline"]["samples_index_path"]),
        failed_log_path=Path(cfg["pipeline"]["failed_log_path"]),
    )
    targets_dir = Path(args.targets_dir or cfg.get("subgraph", {}).get("output_dir", "outputs/targets"))
    output_dir = Path(args.output_dir)
    selected = select_samples(manifest, targets_dir, args.projects, args.limit, args.sample_ids)
    print(f"[global-discovery] selected {len(selected)} sample(s)")

    danger_kinds = set(args.danger_kinds) if args.danger_kinds else None
    batches_by_cpg, sample_payloads = build_batches(
        selected,
        targets_dir=targets_dir,
        danger_kinds=danger_kinds,
        max_sinks_per_sample=args.max_sinks_per_sample,
        max_sources_per_sink=args.max_sources_per_sink,
    )
    total_sinks = sum(len(v) for v in batches_by_cpg.values())
    print(f"[global-discovery] sink batches: {total_sinks} across {len(batches_by_cpg)} CPG bundle(s)")

    output_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir = output_dir / "_joern_inputs"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = scratch_dir / "candidate_manifest.json"
    manifest_path.write_text(json.dumps({
        "schema_version": "global_discovery_manifest_v1",
        "n_samples": len(selected),
        "n_sink_batches": total_sinks,
        "batches_by_cpg": batches_by_cpg,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[global-discovery] wrote {manifest_path}")

    if args.dry_run:
        for cpg_key, batches in sorted(batches_by_cpg.items()):
            print(f"  {cpg_key}: {len(batches)} sink batch(es)")
        return

    runner = JoernRunner(
        joern_parse_bin=cfg["joern"].get("joern_parse_bin", "joern-parse"),
        joern_bin=cfg["joern"].get("joern_bin", "joern"),
        jvm_max_heap=cfg["joern"].get("jvm_max_heap", "10g"),
        language=cfg["joern"].get("language"),
        extra_args=cfg["joern"].get("extra_args") or [],
    )
    cpg_root = Path(cfg["cpg"]["output_dir"])
    result_files: list[Path] = []
    failed_cpgs: dict[str, str] = {}
    for cpg_key, batches in sorted(batches_by_cpg.items()):
        cpg_path = cpg_root / cpg_key / "repo.cpg.bin"
        if not cpg_path.exists():
            raise SystemExit(f"missing CPG for {cpg_key}: {cpg_path}")
        batch_path = scratch_dir / f"{cpg_key}_global_candidates.json"
        result_path = scratch_dir / f"{cpg_key}_global_resolved.json"
        batch_path.write_text(json.dumps(batches, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[global-discovery] {cpg_key}: {len(batches)} sink batch(es)")
        result = runner.script(
            Path(args.script).resolve(),
            params={
                "cpgPath": str(cpg_path.resolve()),
                "candidatesJson": str(batch_path.resolve()),
                "outPath": str(result_path.resolve()),
                "maxFlows": str(args.max_flows),
            },
            timeout=cfg["joern"].get("path_resolution_timeout", 900),
            log_file=scratch_dir / f"{cpg_key}_global_joern.log",
        )
        if result.returncode != 0:
            log_path = scratch_dir / f"{cpg_key}_global_joern.log"
            failed_cpgs[cpg_key] = str(log_path)
            print(f"  -> FAILED, see {log_path}")
        else:
            print("  -> ok")
            result_files.append(result_path)

    rows_by_sample = load_results_by_sample(result_files)
    counts: Counter[str] = Counter()
    index_path = output_dir / INDEX_LOG_FILENAME
    with index_path.open("a", encoding="utf-8") as index_f:
        for sample in selected:
            out_dir = output_dir / sample.sample_id
            out_file = out_dir / RESOLVED_PATHS_FILE
            if out_file.exists() and not args.force:
                outcome = DiscoveryOutcome(sample.sample_id, "skipped", out_dir, "output exists")
            elif sample.cpg_key in failed_cpgs:
                outcome = write_failed_sample(
                    sample,
                    out_dir,
                    detail=f"Joern global discovery failed for {sample.cpg_key}; see {failed_cpgs[sample.cpg_key]}",
                )
            else:
                outcome = write_sample_outputs(
                    sample,
                    out_dir,
                    sample_payloads.get(sample.sample_id) or {},
                    rows_by_sample.get(sample.sample_id, []),
                )
            counts[outcome.status] += 1
            index_f.write(json.dumps(asdict(outcome) | {
                "sample_id": sample.sample_id,
                "cpg_key": sample.cpg_key,
                "project": sample.project,
            }, default=str, ensure_ascii=False) + "\n")
            index_f.flush()

    print(f"[global-discovery] done. counts={dict(counts)}")
    print(f"[global-discovery] index appended to {index_path}")


def select_samples(
    manifest: Manifest,
    targets_dir: Path,
    projects: list[str] | None,
    limit: int | None,
    sample_ids: list[str] | None,
) -> list[SampleEntry]:
    out: list[SampleEntry] = []
    project_filter = set(projects) if projects else None
    sample_filter = set(sample_ids) if sample_ids else None
    for sample in manifest.samples.values():
        if sample_filter is not None and sample.sample_id not in sample_filter:
            continue
        if project_filter is not None and sample.project not in project_filter:
            continue
        if not (targets_dir / sample.sample_id / TARGET_RELATED_ANCHORS_FILE).exists():
            continue
        out.append(sample)
        if limit is not None and len(out) >= limit:
            break
    return out


def build_batches(
    samples: list[SampleEntry],
    *,
    targets_dir: Path,
    danger_kinds: set[str] | None,
    max_sinks_per_sample: int,
    max_sources_per_sink: int,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    batches_by_cpg: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sample_payloads: dict[str, dict[str, Any]] = {}
    for sample in samples:
        payload = json.loads((targets_dir / sample.sample_id / TARGET_RELATED_ANCHORS_FILE).read_text(encoding="utf-8"))
        sample_payloads[sample.sample_id] = payload
        anchors = payload.get("anchors") or []
        sources = [compact_anchor(a) for a in anchors if a.get("group") == "sources"]
        sinks = [compact_anchor(a) for a in anchors if a.get("group") == "sinks"]
        if danger_kinds is not None:
            sinks = [s for s in sinks if s.get("danger_kind") in danger_kinds]
        sinks = sorted(sinks, key=sink_sort_key)[:max_sinks_per_sample]
        for idx, sink in enumerate(sinks, start=1):
            source_candidates = select_sources_for_sink(sources, sink, max_sources_per_sink)
            if not source_candidates:
                continue
            batches_by_cpg[sample.cpg_key].append({
                "candidate_id": f"{sample.sample_id}:GS{idx:04d}",
                "sample_id": sample.sample_id,
                "target_full_name": payload.get("target_full_name") or sample.func_name,
                "sink": sink,
                "source_anchors": source_candidates,
                "endpoint_scope": "target_neighborhood",
            })
    return dict(batches_by_cpg), sample_payloads


def compact_anchor(anchor: dict[str, Any]) -> dict[str, Any]:
    extras = anchor.get("extras") or {}
    return {
        "rule_id": anchor.get("rule_id"),
        "api_name": anchor.get("api_name"),
        "method_full_name": anchor.get("method_full_name"),
        "role": anchor.get("role"),
        "depth": anchor.get("depth"),
        "group": anchor.get("group"),
        "file": anchor.get("file"),
        "line": anchor.get("line"),
        "rule_pack": anchor.get("rule_pack"),
        "confidence": anchor.get("confidence"),
        "kind": anchor.get("kind"),
        "danger_kind": anchor.get("danger_kind"),
        "extras": extras,
        "danger_arg_indexes": danger_arg_indexes(extras),
    }


def danger_arg_indexes(extras: dict[str, Any]) -> list[int]:
    danger = extras.get("danger_location") or {}
    indexes: set[int] = set()
    if isinstance(danger, dict):
        index = danger.get("index")
        if isinstance(index, int):
            indexes.add(index)
        expression = danger.get("expression")
        if isinstance(expression, str):
            for token in expression.replace("*", " ").replace("+", " ").split():
                if token.startswith("arg") and token[3:].isdigit():
                    indexes.add(int(token[3:]))
    return sorted(indexes)


def sink_sort_key(sink: dict[str, Any]) -> tuple[int, int, int, str, int]:
    confidence_rank = {"high": 0, "medium": 1, "low": 2}.get(str(sink.get("confidence") or ""), 3)
    role_rank = {"target": 0, "callee": 1, "caller": 2}.get(str(sink.get("role") or ""), 3)
    depth = int(sink.get("depth") or 0)
    return (role_rank, depth, confidence_rank, str(sink.get("file") or ""), int(sink.get("line") or 0))


def select_sources_for_sink(sources: list[dict[str, Any]], sink: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    sink_file = sink.get("file")
    sink_method = sink.get("method_full_name")
    sink_line = int(sink.get("line") or 0)
    ranked = sorted(sources, key=lambda src: (
        0 if src.get("method_full_name") == sink_method else 1,
        0 if src.get("file") == sink_file else 1,
        0 if int(src.get("line") or 0) <= sink_line else 1,
        abs(int(src.get("line") or 0) - sink_line),
        {"high": 0, "medium": 1, "low": 2}.get(str(src.get("confidence") or ""), 3),
        int(src.get("depth") or 0),
    ))
    return ranked[:limit]


def load_results_by_sample(result_files: list[Path]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result_file in result_files:
        payload = json.loads(result_file.read_text(encoding="utf-8"))
        for row in payload.get("results") or []:
            sample_id = row.get("sample_id")
            if sample_id:
                out[str(sample_id)].append(row)
    return dict(out)


def write_sample_outputs(
    sample: SampleEntry,
    out_dir: Path,
    target_payload: dict[str, Any],
    rows: list[dict[str, Any]],
) -> DiscoveryOutcome:
    out_dir.mkdir(parents=True, exist_ok=True)
    valid = [row for row in rows if row.get("path_status") == "valid_dataflow_path"]
    report = build_report(rows)
    payload = {
        "schema_version": "global_resolved_evidence_paths_v1",
        "sample_id": sample.sample_id,
        "target_full_name": target_payload.get("target_full_name") or sample.func_name,
        "endpoint_scope": "target_neighborhood",
        "flow_scope": "whole_cpg",
        "paths": valid,
        "n_candidates": len(rows),
        "n_valid_dataflow_paths": len(valid),
        "report": report,
    }
    write_json(out_dir / RESOLVED_PATHS_FILE, payload)
    write_json(out_dir / REPORT_FILE, {
        "schema_version": "global_path_resolution_report_v1",
        "sample_id": sample.sample_id,
        "target_full_name": payload["target_full_name"],
        **report,
    })
    return DiscoveryOutcome(sample.sample_id, "ok", out_dir)


def write_failed_sample(sample: SampleEntry, out_dir: Path, *, detail: str) -> DiscoveryOutcome:
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "global_resolved_evidence_paths_v1",
        "sample_id": sample.sample_id,
        "paths": [],
        "n_candidates": 0,
        "n_valid_dataflow_paths": 0,
        "status": "joern_failed",
        "detail": detail,
    }
    write_json(out_dir / RESOLVED_PATHS_FILE, payload)
    write_json(out_dir / REPORT_FILE, {"status": "joern_failed", "detail": detail})
    return DiscoveryOutcome(sample.sample_id, "joern_failed", out_dir, detail)


def build_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(row.get("path_status") or "unknown" for row in rows)
    reject_reasons = Counter(row.get("reject_reason") for row in rows if row.get("reject_reason"))
    modes = Counter(row.get("path_resolution_mode") for row in rows if row.get("path_resolution_mode"))
    return {
        "counts": dict(counts),
        "reject_reasons": dict(reject_reasons),
        "path_resolution_modes": dict(modes),
    }


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
