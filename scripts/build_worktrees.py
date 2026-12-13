"""Checkout worktrees for specific projects from Manifest/Samples index."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running this script directly without `pip install -e .`
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.repo.git_manager import GitRepoManager
from cross_func_vd.repo.url_resolver import RepoURLResolver
from cross_func_vd.pipeline.manifest import Manifest
from cross_func_vd.utils.config import load_yaml
from cross_func_vd.utils.logging import setup_logger
from loguru import logger


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Checkout worktrees for specific projects.")
    ap.add_argument("--config", default="configs/default.yaml")
    ap.add_argument(
        "--projects", nargs="+", default=["tcpdump", "libexpat"],
        help="Projects to checkout worktrees for.",
    )
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_yaml(args.config)

    setup_logger(
        log_dir=cfg["pipeline"]["log_dir"],
        level=cfg.get("logging", {}).get("level", "INFO"),
        log_file_name="build_worktrees.log",
    )

    # 1. Initialize managers
    yaml_path = cfg["repo"].get("project_repos_yaml")
    url_resolver = RepoURLResolver.from_yaml(yaml_path) if yaml_path else RepoURLResolver({})

    proxy_env = {}
    if cfg["repo"].get("http_proxy"):
        proxy_env["http_proxy"] = cfg["repo"]["http_proxy"]
        proxy_env["HTTP_PROXY"] = cfg["repo"]["http_proxy"]
    if cfg["repo"].get("https_proxy"):
        proxy_env["https_proxy"] = cfg["repo"]["https_proxy"]
        proxy_env["HTTPS_PROXY"] = cfg["repo"]["https_proxy"]

    repo_manager = GitRepoManager(
        cache_dir=Path(cfg["repo"]["cache_dir"]),
        worktree_dir=Path(cfg["repo"]["worktree_dir"]),
        clone_timeout=cfg["repo"].get("clone_timeout", 1800),
        proxy_env=proxy_env or None,
    )

    manifest = Manifest(
        manifest_path=Path(cfg["pipeline"]["manifest_path"]),
        samples_index_path=Path(cfg["pipeline"]["samples_index_path"]),
        failed_log_path=Path(cfg["pipeline"]["failed_log_path"]),
    )

    # 2. Filter samples belonging to target projects
    target_projects = set(args.projects)
    logger.info(f"Target projects to checkout: {target_projects}")

    matching_samples = [
        s for s in manifest.samples.values()
        if s.project in target_projects
    ]

    if not matching_samples:
        logger.warning("No matching samples found in samples_index.jsonl!")
        return

    logger.info(f"Found {len(matching_samples)} samples to checkout.")

    # 3. Perform the worktree checkouts
    success_count = 0
    fail_count = 0

    for idx, s in enumerate(matching_samples, 1):
        # Resolve Git URL for the project
        repo_url = url_resolver.resolve(s.project, None)
        if not repo_url:
            logger.error(f"[{idx}/{len(matching_samples)}] Could not resolve Git URL for project {s.project}")
            fail_count += 1
            continue

        try:
            logger.info(
                f"[{idx}/{len(matching_samples)}] Checking out worktree for {s.sample_id} "
                f"({s.project} @ {s.build_commit[:8]})"
            )
            # This is idempotent: if it already exists, it returns the existing path immediately.
            repo_manager.add_worktree(
                repo_url=repo_url,
                commit_sha=s.build_commit,
                sample_id=s.cpg_key,
            )
            success_count += 1
        except Exception as e:
            logger.error(f"Failed to checkout worktree for {s.sample_id}: {e}")
            fail_count += 1

    logger.info(f"Worktree checkout complete: {success_count} succeeded, {fail_count} failed.")


if __name__ == "__main__":
    main()
