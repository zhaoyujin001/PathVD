"""Export one bounded interprocedural flow index from an existing CPG."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cross_func_vd.cpg.joern_runner import JoernRunner  # noqa: E402
from cross_func_vd.deep_processing import (  # noqa: E402
    DepthBudget,
    InterproceduralFlowExporter,
)
from cross_func_vd.utils.config import load_yaml  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/default.yaml")
    parser.add_argument("--cpg-path", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--targets-json", required=True, type=Path)
    parser.add_argument("--cpg-key", default=None)
    parser.add_argument("--project", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--caller-expand", type=int, default=2)
    parser.add_argument("--caller-search", type=int, default=4)
    parser.add_argument("--callee-expand", type=int, default=3)
    parser.add_argument("--callee-search", type=int, default=5)
    parser.add_argument(
        "--script",
        type=Path,
        default=Path("scripts/export_interprocedural_flow_index.sc"),
    )
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--keep-log", action="store_true")
    args = parser.parse_args()

    cfg = load_yaml(args.config)
    joern_cfg = cfg["joern"]
    payload = json.loads(args.targets_json.read_text(encoding="utf-8"))
    targets = payload.get("targets") if isinstance(payload, dict) else payload
    if not isinstance(targets, list) or not targets:
        raise ValueError("targets JSON must be a non-empty array or contain a targets array")
    function_index = args.output_dir / "function_index.json"
    call_graph = args.output_dir / "call_graph.json"
    for required in (args.cpg_path, function_index, call_graph):
        if not required.is_file():
            raise FileNotFoundError(required)

    runner = JoernRunner(
        joern_parse_bin=joern_cfg.get("joern_parse_bin", "joern-parse"),
        joern_bin=joern_cfg.get("joern_bin", "joern"),
        jvm_max_heap=joern_cfg.get("jvm_max_heap", "10g"),
        language=joern_cfg.get("language"),
        extra_args=joern_cfg.get("extra_args") or [],
    )
    result = InterproceduralFlowExporter(
        runner,
        args.script,
        timeout=args.timeout or joern_cfg.get("deep_flow_export_timeout", 900),
        write_logs=args.keep_log,
    ).export(
        cpg_path=args.cpg_path,
        output_dir=args.output_dir,
        cpg_key=args.cpg_key or args.output_dir.name,
        project=args.project,
        commit=args.commit,
        targets=targets,
        function_index_path=function_index,
        call_graph_path=call_graph,
        depth_budget=DepthBudget(
            caller_expand=args.caller_expand,
            caller_search=args.caller_search,
            callee_expand=args.callee_expand,
            callee_search=args.callee_search,
        ),
    )
    if not result.success:
        raise SystemExit(result.detail or "deep flow export failed")
    print(f"[deep-flow-export] wrote {result.path}")
    print(f"[deep-flow-export] scope {result.scope_path}")


if __name__ == "__main__":
    main()
