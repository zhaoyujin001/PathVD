"""Build one verified and wrapper-compressed binding chain."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.deep_processing import (  # noqa: E402
    BindingChainBuilder,
    load_interprocedural_flow_index,
    load_wrapper_summary_file,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flow-index", required=True)
    parser.add_argument("--wrapper-summaries", required=True)
    parser.add_argument("--start-port", required=True)
    parser.add_argument("--end-port", required=True)
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--output", required=True)
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    
    output = Path(args.output).resolve()
    if output.exists() and not args.force:
        raise FileExistsError(f"binding chain output exists: {output}")
    flow_index = load_interprocedural_flow_index(Path(args.flow_index))
    summaries = load_wrapper_summary_file(
        Path(args.wrapper_summaries),
        flow_index=flow_index,
    )
    result = BindingChainBuilder(flow_index, summaries).build(
        args.start_port,
        args.end_port,
        max_steps=args.max_steps,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(output)
    print(
        f"[binding-chain] status={result.status} "
        f"original_steps={len(result.original_steps)} "
        f"compressed_steps={len(result.compressed_steps)} "
        f"collapsed_wrappers={len(result.collapsed_wrapper_ids)} "
        f"output={output}"
    )


if __name__ == "__main__":
    main()
