# Rules Pack (`configs/rules/`)

Modular rule pack for target-function-centered source-to-sink evidence
extraction. Originally derived from `vuln_anchors_improved.yaml`; current
canonical location is `configs/rules/`.

## Layout

- `meta/`: metadata, schema (incl. `joern_node_matching`), and enabled rule packs.
- `anchors/`: source / sink / transform / producer / structural / state-event anchors.
- `policies/`: pairing, target relevance (with `d_expand` / `d_search`), CPG
  path search, LLM trigger, deduplication, slicing, summary, position-aware
  injection, and evaluation policies.
- `index.yaml`: load order and recommended experiment profiles.

## Intended execution model

1. Load rule packs from `index.yaml`.
2. Build a whole-repository CPG once (Phase 0 step 0.2).
3. Run lightweight repository-level anchor indexing once (Phase 0 step 0.4)
   producing `global_anchor_index.json` — **no source/sink pairing here**.
4. For each target function, retrieve only target-related anchors (Phase 1).
5. Generate compatible source-sink pairs using
   `policies/pairing_rules.yaml` and apply target-relevance filters (Phase 2).
6. Run CPG path search on target-related pairs (Phase 3) up to `d_search`
   depth; functions beyond `d_expand` use binding-chain compression.
7. Deduplicate, slice, summarize, and inject evidence (Phase 4–6).
