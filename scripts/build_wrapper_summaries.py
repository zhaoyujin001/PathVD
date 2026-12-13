"""Build conservative wrapper summaries from a lightweight flow index."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.deep_processing import (  # noqa: E402
    WrapperAnalyzer,
    load_interprocedural_flow_index,
    write_wrapper_summary_file,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flow-index", required=True)
    parser.add_argument("--output", default=None)
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    flow_path = Path(args.flow_index).resolve()
    output_path = (
        Path(args.output).resolve()
        if args.output
        else flow_path.with_name("wrapper_summaries.json")
    )
    flow_index = load_interprocedural_flow_index(flow_path)
    summaries = WrapperAnalyzer().analyze(flow_index)
    write_wrapper_summary_file(output_path, summaries, force=args.force)
    collapsible = sum(summary.collapsible for summary in summaries.summaries)
    print(
        f"[wrapper-summaries] wrote {output_path} "
        f"functions={len(summaries.summaries)} collapsible={collapsible}"
    )


if __name__ == "__main__":
    main()
