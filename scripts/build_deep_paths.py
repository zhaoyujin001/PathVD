"""Plan and verify target-mediated deep paths from lightweight artifacts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.deep_processing import (  # noqa: E402
    AnchorPortResolver,
    DeepPathSearcher,
    DeepSearchPlanner,
    load_interprocedural_flow_index,
    load_wrapper_summary_file,
    write_deep_artifact,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-id", required=True)
    parser.add_argument("--flow-index", required=True)
    parser.add_argument("--wrapper-summaries", required=True)
    parser.add_argument("--anchor-index", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir).resolve()
    request_path = output_dir / "deep_search_requests.json"
    paths_path = output_dir / "deep_paths.json"
    flow = load_interprocedural_flow_index(Path(args.flow_index))
    wrappers = load_wrapper_summary_file(
        Path(args.wrapper_summaries), flow_index=flow
    )
    endpoints = AnchorPortResolver().resolve(flow, Path(args.anchor_index))
    requests = DeepSearchPlanner().plan(
        sample_id=args.sample_id, index=flow, endpoints=endpoints
    )
    paths = DeepPathSearcher().search(
        index=flow, wrappers=wrappers, request_file=requests
    )
    write_deep_artifact(request_path, requests.to_dict(), force=args.force)
    write_deep_artifact(paths_path, paths.to_dict(), force=args.force)
    print(
        f"[deep-paths] requests={len(requests.requests)} "
        f"verified={len(paths.paths)} unresolved={len(paths.unresolved_paths)} "
        f"unresolved_anchors={len(requests.unresolved_anchor_ids)} "
        f"output_dir={output_dir}"
    )


if __name__ == "__main__":
    main()
