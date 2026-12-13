// =============================================================================
// Global anchor indexing.
//
// Walk an already-built CPG, locate every API call site that matches an
// anchor rule from the rule pack, and emit a flat JSON facts index. This
// index is purely descriptive: presence here does NOT imply a vulnerability,
// only that a rule predicate matched. Phase 1+ uses it as the global lookup
// layer ("where might source/sink/producer/... live in this repo").
//
// Inputs (all absolute paths, all required):
//   --param cpgPath=/abs/path/to/repo.cpg.bin
//   --param rulesJson=/abs/path/to/_rules_for_indexer.json
//   --param outPath=/abs/path/to/global_anchor_index.json
//
// The Python wrapper (`anchor_indexer.py`) prepares `rulesJson` by flattening
// the validated rule pack so this script can stay JSON-only — no YAML, no
// pydantic, no rule-pack semantics beyond "API name -> tag bag".
//
// What this version covers:
//   - any anchor rule whose projection carries a concrete `apis: []` list,
//     regardless of `query_mode` (dataflow / nullness / standalone_api /
//     state_event / ...). The Python wrapper does the gating; if a rule
//     reaches this script it has API names worth grepping for.
// What this version intentionally does NOT cover (left for v2):
//   - structural anchors (p->field, arr[i], pointer arithmetic)
//   - name_regex / promote_if-driven fallback rules
//   - state_pair_patterns happens-before pairing (Phase 2's job)
//
// Implementation notes:
//   - We rely on `ujson`, which Joern bundles on the classpath. No custom
//     JSON parser, no extra deps.
//   - We walk `cpg.call` exactly once and bucket by group, instead of
//     scanning per-rule. Cost is O(call_sites) regardless of rule count.
//   - For dispatch, both `c.name` and `c.methodFullName` are tried as keys,
//     so operator calls like `<operator>.new` work alongside plain names.
// =============================================================================

import java.nio.file.{Files, Paths}
import scala.collection.mutable.{ArrayBuffer, HashMap, LinkedHashMap}

// ---- public group order kept stable for downstream consumers ----------------
private val GroupOrder: Seq[String] = Seq(
  "sources",
  "sinks",
  "producers",
  "transforms",
  "sanitizers",
  "standalone_misuse",
)

// Internal bucket key for state events, of the form "state_events/<category>".
// We keep them in their own namespace so the top-level groups stay flat and
// the nested {"state_events": {...}} layout maps cleanly at write time.
private val StateGroupPrefix = "state_events/"

@main def main(cpgPath: String, rulesJson: String, outPath: String): Unit = {
  println(s"[anchor-index] importing CPG: $cpgPath")
  importCpg(cpgPath)

  val rules = ujson.read(Files.readString(Paths.get(rulesJson)))
  logRuleSummary(rules)

  val apiIndex = buildApiIndex(rules)
  println(s"[anchor-index] distinct API names to look up: ${apiIndex.size}")

  val buckets = walkCallsAndMatch(apiIndex)
  val totalMatches = buckets.values.map(_.size).sum
  println(s"[anchor-index] matched anchors (with multiplicity): $totalMatches")

  val outJson = renderIndex(cpgPath, buckets, rules)
  val outP = Paths.get(outPath)
  Option(outP.getParent).foreach(Files.createDirectories(_))
  Files.writeString(outP, outJson)
  println(s"[anchor-index] wrote $outPath")
}

// ---------------------------------------------------------------------------
// Step 1: build api_name -> Seq[ApiBinding] lookup.
// ---------------------------------------------------------------------------

/** What we remember per matched call site. The rule object is preserved as a
  * lightweight `ujson.Obj` so we can pass extra fields straight to the output
  * JSON without having to maintain a parallel case-class hierarchy. */
private final case class ApiBinding(
    group: String,
    ruleId: String,
    rulePack: String,
    confidence: String,
    kind: String,
    dangerKind: String,
    apiName: String,
    apiObj: ujson.Obj,   // the full per-API object from the rule (taint_location, size_arg, ...)
)

/** Build the api-name index covering all rule groups in one pass.
  * Multiple rules may register the same api name; we keep them all and let
  * the matcher emit one anchor per rule (multiplicity is intentional). */
private def buildApiIndex(rules: ujson.Value): HashMap[String, ArrayBuffer[ApiBinding]] = {
  val index = HashMap.empty[String, ArrayBuffer[ApiBinding]]

  def registerRule(group: String, rule: ujson.Value): Unit = {
    val obj = rule.obj
    val ruleId = obj.get("id").map(_.str).getOrElse("")
    if (ruleId.isEmpty) return  // skip malformed rules; the validator should have caught this
    val rulePack  = obj.get("rule_pack").map(_.str).getOrElse("")
    val conf      = obj.get("confidence").map(_.str).getOrElse("")
    val kind      = obj.get("kind").map(_.str).getOrElse("")
    val danger    = obj.get("danger_kind").map(_.str).getOrElse("")
    val apis      = obj.get("apis").map(_.arr).getOrElse(ArrayBuffer.empty)
    apis.foreach { api =>
      val apiObj  = api.obj
      val apiName = apiObj.get("name").map(_.str).getOrElse("")
      if (apiName.nonEmpty) {
        val binding = ApiBinding(group, ruleId, rulePack, conf, kind, danger, apiName, ujson.Obj.from(apiObj))
        index.getOrElseUpdate(apiName, ArrayBuffer.empty) += binding
      }
    }
  }

  // Top-level groups
  GroupOrder.foreach { g =>
    rules.obj.get(g).map(_.arr).foreach(_.foreach(registerRule(g, _)))
  }
  // Nested state_events
  rules.obj.get("state_events").map(_.obj).foreach { categories =>
    categories.foreach { case (cat, ruleList) =>
      ruleList.arr.foreach(registerRule(StateGroupPrefix + cat, _))
    }
  }
  index
}

// ---------------------------------------------------------------------------
// Step 2: scan cpg.call and bucket matches.
// ---------------------------------------------------------------------------

private final case class Anchor(
    binding: ApiBinding,
    methodName: String,
    methodFullName: String,
    file: String,
    line: Int,
    nodeId: Long,
    callArgs: Seq[String],
)

/** Walk every call site in the CPG, look it up in the api index by both
  * `name` (plain calls) and `methodFullName` (operator/overload calls).
  * The output preserves rule-group buckets in stable insertion order so the
  * downstream JSON has a deterministic shape. */
private def walkCallsAndMatch(
    apiIndex: HashMap[String, ArrayBuffer[ApiBinding]],
): LinkedHashMap[String, ArrayBuffer[Anchor]] = {
  val buckets = LinkedHashMap.empty[String, ArrayBuffer[Anchor]]
  // Pre-create plain groups so they always appear (even when empty) in counts.
  GroupOrder.foreach(g => buckets(g) = ArrayBuffer.empty)

  val calls = cpg.call.l
  println(s"[anchor-index] total call sites in CPG: ${calls.size}")

  for (c <- calls) {
    val keys = Seq(c.name, c.methodFullName).filter(s => s != null && s.nonEmpty).distinct
    val bindings = keys.flatMap(apiIndex.get).flatten
    if (bindings.nonEmpty) {
      // NOTE (Joern 4.0.x): `call.method` is a *single* Method node, not a
      // traversal/iterator. Earlier API surfaced it as `Traversal[Method]`
      // and required `.headOption`; doing that here triggers
      // "value headOption is not a member of ... Method" at compile time.
      val m = c.method
      val (mName, mFull, mFile) =
        if (m == null) ("?", "?", "?")
        else (m.name, m.fullName, m.filename)
      val callArgs = c.argument.l
        .filter(_.argumentIndex >= 1)
        .sortBy(_.argumentIndex)
        .map(_.code)
      val anchor = (b: ApiBinding) => Anchor(b, mName, mFull, mFile, c.lineNumber.getOrElse(-1), c.id, callArgs)
      bindings.foreach { b =>
        buckets.getOrElseUpdate(b.group, ArrayBuffer.empty) += anchor(b)
      }
    }
  }
  buckets
}

// ---------------------------------------------------------------------------
// Step 3: render to JSON (ujson handles escaping and pretty-printing).
// ---------------------------------------------------------------------------

private def renderIndex(
    cpgPath: String,
    buckets: LinkedHashMap[String, ArrayBuffer[Anchor]],
    rules: ujson.Value,
): String = {
  val plainGroups  = GroupOrder.map(g => g -> buckets.getOrElse(g, ArrayBuffer.empty)).toSeq
  val stateGroups  = buckets.toSeq
    .filter { case (k, _) => k.startsWith(StateGroupPrefix) }
    .map    { case (k, v) => k.stripPrefix(StateGroupPrefix) -> v }

  // counts: include plain groups + per-state-event-category counts
  val countsObj = ujson.Obj()
  plainGroups.foreach { case (g, lst) => countsObj(g) = lst.size }
  stateGroups.foreach { case (g, lst) => countsObj(StateGroupPrefix + g) = lst.size }

  val anchorsObj = ujson.Obj()
  plainGroups.foreach  { case (g, lst) => anchorsObj(g) = ujson.Arr.from(lst.map(anchorToJson)) }
  if (stateGroups.nonEmpty) {
    val stateObj = ujson.Obj()
    stateGroups.foreach { case (g, lst) => stateObj(g) = ujson.Arr.from(lst.map(anchorToJson)) }
    anchorsObj("state_events") = stateObj
  }

  val root = ujson.Obj(
    "schema_version" -> "0.3",
    "cpg_path"       -> cpgPath,
    "index_metadata" -> rules.obj.get("metadata").getOrElse(ujson.Obj()),
    "counts"         -> countsObj,
    "anchors"        -> anchorsObj,
  )
  ujson.write(root, indent = 2)
}

/** Project one matched anchor to a JSON object. `apiObj` carries through any
  * rule-specific extras (taint_location, size_arg, source_arg, conditional,
  * note, etc.) without us having to enumerate them here. We strip the `name`
  * field because it duplicates `api_name`. */
private def anchorToJson(a: Anchor): ujson.Obj = {
  val out = ujson.Obj(
    "rule_id"          -> a.binding.ruleId,
    "api_name"         -> a.binding.apiName,
    "method_name"      -> a.methodName,
    "method_full_name" -> a.methodFullName,
    "file"             -> a.file,
    "line"             -> a.line,
    "node_id"          -> a.nodeId,
  )
  if (a.binding.rulePack.nonEmpty)   out("rule_pack")    = a.binding.rulePack
  if (a.binding.confidence.nonEmpty) out("confidence")   = a.binding.confidence
  if (a.binding.kind.nonEmpty)       out("kind")         = a.binding.kind
  if (a.binding.dangerKind.nonEmpty) out("danger_kind")  = a.binding.dangerKind
  if (a.callArgs.nonEmpty)           out("call_args")    = ujson.Arr.from(a.callArgs)
  // Pass through every per-API key except `name` (already as api_name).
  a.binding.apiObj.value.foreach { case (k, v) => if (k != "name") out(k) = v }
  out
}

// ---------------------------------------------------------------------------
// Diagnostics
// ---------------------------------------------------------------------------

private def logRuleSummary(rules: ujson.Value): Unit = {
  val plain = GroupOrder.map(g => g -> rules.obj.get(g).map(_.arr.size).getOrElse(0))
  val state = rules.obj.get("state_events").map(_.obj).map { o =>
    o.toSeq.map { case (cat, lst) => cat -> lst.arr.size }
  }.getOrElse(Seq.empty)
  val parts =
    plain.map { case (g, n) => s"$g=$n" } ++
    state.map { case (g, n) => s"state_events/$g=$n" }
  println(s"[anchor-index] rule groups loaded: ${parts.mkString(" ")}")
}
