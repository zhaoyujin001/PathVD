"""Build Phase 4 source slices from verified deep_paths.json."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.deep_processing import load_deep_path_file  # noqa: E402
from cross_func_vd.slicing import DeepPathSliceExtractor  # noqa: E402

OUTPUT_NAME = "deep_slices.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deep-paths", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project", default="")
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    deep_paths = load_deep_path_file(Path(args.deep_paths))
    payload = DeepPathSliceExtractor().extract(
        deep_paths,
        worktree=Path(args.worktree),
        project=args.project,
    )
    output_path = Path(args.output_dir) / OUTPUT_NAME
    if output_path.exists() and not args.force:
        raise FileExistsError(f"deep slice artifact exists: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(output_path)
    print(
        f"[deep-slices] verified={payload.n_paths_sliced} "
        f"partial={payload.n_paths_partial} "
        f"unresolved_skipped={payload.n_unresolved_paths_skipped} "
        f"binding_facts={payload.n_binding_fact_segments} "
        f"output={output_path}"
    )


if __name__ == "__main__":
    main()
