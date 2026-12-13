"""Phase 0 entry point: build per-sample repository CPGs.

Usage:
    # Full build
    python scripts/build_cpg.py --config configs/default.yaml

    # Smoke test: 5 samples on tcpdump only
    python scripts/build_cpg.py --config configs/default.yaml \
        --projects tcpdump --limit 5

    # Dry-run: print decisions without git or Joern (offline-safe)
    python scripts/build_cpg.py --config configs/default.yaml \
        --projects tcpdump --limit 5 --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running this script directly without `pip install -e .`
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.cpg.anchor_indexer import AnchorIndexer      # noqa: E402
from cross_func_vd.cpg.artifact_exporter import ArtifactExporter  # noqa: E402
from cross_func_vd.cpg.cpg_builder import CPGBuilder            # noqa: E402
from cross_func_vd.cpg.joern_runner import JoernRunner          # noqa: E402
from cross_func_vd.cpg.scope_planner import BuildScope, ScopePlanner  # noqa: E402
from cross_func_vd.data.bigvul_loader import BigVulLoader       # noqa: E402
from cross_func_vd.pipeline.build_cpg_pipeline import (         # noqa: E402
    BuildCPGPipeline,
    PipelineConfig,
)
from cross_func_vd.pipeline.dry_run_pipeline import DryRunPipeline  # noqa: E402
from cross_func_vd.pipeline.manifest import Manifest            # noqa: E402
from cross_func_vd.repo.git_manager import GitRepoManager       # noqa: E402
from cross_func_vd.repo.url_resolver import RepoURLResolver     # noqa: E402
from cross_func_vd.rules import load_rule_pack                  # noqa: E402
from cross_func_vd.utils.config import load_yaml                # noqa: E402
from cross_func_vd.utils.logging import setup_logger            # noqa: E402


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build per-sample repository CPGs.")
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument(
        "--limit", type=int, default=None,
        help="Process at most this many samples (post-filter).",
    )
    ap.add_argument(
        "--projects", nargs="*", default=None,
        help="Override config: only process these project names.",
    )
    ap.add_argument(
        "--dry-run", action="store_true",
        help="Enumerate decisions (URL / commit / file_path) without git or Joern.",
    )
    return ap.parse_args()


# --- factory helpers (each builds one collaborator) ------------------------

def build_url_resolver(repo_cfg: dict) -> RepoURLResolver:
    yaml_path = repo_cfg.get("project_repos_yaml")
    if yaml_path:
        return RepoURLResolver.from_yaml(yaml_path)
    return RepoURLResolver({})


def build_loader(
    dataset_cfg: dict,
    url_resolver: RepoURLResolver,
    project_override: list[str] | None,
) -> BigVulLoader:
    name = dataset_cfg.get("name", "bigvul")
    if name != "bigvul":
        raise ValueError(f"Unsupported dataset: {name}")

    if project_override is not None:
        projects = project_override
    else:
        projects = dataset_cfg.get("projects") or None

    return BigVulLoader(
        csv_path=dataset_cfg["csv_path"],
        url_resolver=url_resolver,
        chunk_size=dataset_cfg.get("chunk_size", 5000),
        drop_columns=dataset_cfg.get("drop_columns") or [],
        project_filter=projects,
        label_filter=dataset_cfg.get("label_filter"),
    )


def build_repo_manager(repo_cfg: dict) -> GitRepoManager:
    proxy_env: dict[str, str] = {}
    if repo_cfg.get("http_proxy"):
        proxy_env["http_proxy"] = repo_cfg["http_proxy"]
        proxy_env["HTTP_PROXY"] = repo_cfg["http_proxy"]
    if repo_cfg.get("https_proxy"):
        proxy_env["https_proxy"] = repo_cfg["https_proxy"]
        proxy_env["HTTPS_PROXY"] = repo_cfg["https_proxy"]
    return GitRepoManager(
        cache_dir=Path(repo_cfg["cache_dir"]),
        worktree_dir=Path(repo_cfg["worktree_dir"]),
        clone_timeout=repo_cfg.get("clone_timeout", 1800),
        proxy_env=proxy_env or None,
    )


def build_joern_runner(joern_cfg: dict) -> JoernRunner:
    return JoernRunner(
        joern_parse_bin=joern_cfg.get("joern_parse_bin", "joern-parse"),
        joern_bin=joern_cfg.get("joern_bin", "joern"),
        jvm_max_heap=joern_cfg.get("jvm_max_heap", "10g"),
        language=joern_cfg.get("language"),
        extra_args=joern_cfg.get("extra_args") or [],
    )


def build_cpg_builder(
    joern_cfg: dict, cpg_cfg: dict, runner: JoernRunner
) -> CPGBuilder:
    return CPGBuilder(
        joern=runner,
        scope_planner=ScopePlanner(),
        timeout=joern_cfg.get("build_timeout", 1800),
        enable_fallback=cpg_cfg.get("enable_fallback", True),
        max_tier=BuildScope(cpg_cfg.get("max_fallback_tier", "L3")),
    )


def build_artifact_exporter(
    joern_cfg: dict, cpg_cfg: dict, runner: JoernRunner
) -> ArtifactExporter | None:
    """Return None if export is disabled (script path missing in config)."""
    script = cpg_cfg.get("artifact_export_script")
    if not script:
        return None
    return ArtifactExporter(
        joern=runner,
        script_path=Path(script),
        timeout=joern_cfg.get("artifact_export_timeout", 600),
    )


def build_anchor_indexer(
    joern_cfg: dict, cpg_cfg: dict, runner: JoernRunner
) -> AnchorIndexer | None:
    """Return None if anchor indexing is disabled (script or rules dir missing).

    Validates and loads the rule pack eagerly so a malformed pack fails the
    pipeline at startup instead of after the first CPG build.
    """
    script = cpg_cfg.get("anchor_index_script")
    rules_dir = cpg_cfg.get("rules_dir")
    if not script or not rules_dir:
        return None
    rule_pack = load_rule_pack(rules_dir)
    return AnchorIndexer(
        joern=runner,
        script_path=Path(script),
        rule_pack=rule_pack,
        timeout=joern_cfg.get("anchor_index_timeout", 600),
    )


# --- main ------------------------------------------------------------------

def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)

    setup_logger(
        log_dir=cfg["pipeline"]["log_dir"],
        level=cfg.get("logging", {}).get("level", "INFO"),
        log_file_name="build_cpg.log" if not args.dry_run else "dry_run.log",
    )

    url_resolver = build_url_resolver(cfg["repo"])
    loader = build_loader(cfg["dataset"], url_resolver, args.projects)

    if args.dry_run:
        DryRunPipeline(
            loader=loader,
            use_parent_commit=cfg["dataset"].get("use_parent_commit", True),
            sample_limit=args.limit,
        ).run()
        return

    repo_manager = build_repo_manager(cfg["repo"])
    runner = build_joern_runner(cfg["joern"])
    cpg_builder = build_cpg_builder(cfg["joern"], cfg["cpg"], runner)
    artifact_exporter = build_artifact_exporter(cfg["joern"], cfg["cpg"], runner)
    anchor_indexer = build_anchor_indexer(cfg["joern"], cfg["cpg"], runner)
    manifest = Manifest(
        manifest_path=Path(cfg["pipeline"]["manifest_path"]),
        samples_index_path=Path(cfg["pipeline"]["samples_index_path"]),
        failed_log_path=Path(cfg["pipeline"]["failed_log_path"]),
    )

    pipeline = BuildCPGPipeline(
        loader=loader,
        repo_manager=repo_manager,
        cpg_builder=cpg_builder,
        manifest=manifest,
        config=PipelineConfig(
            cpg_root=Path(cfg["cpg"]["output_dir"]),
            cleanup_worktree=cfg["repo"].get("cleanup_worktree", True),
            use_parent_commit=cfg["dataset"].get("use_parent_commit", True),
            sample_limit=args.limit,
        ),
        artifact_exporter=artifact_exporter,
        anchor_indexer=anchor_indexer,
    )

    pipeline.run()


if __name__ == "__main__":
    main()
