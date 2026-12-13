// Export derived artifacts (call_graph.json + function_index.json) from an
// already-built CPG. The output JSONs are what Phase 1 reads instead of the
// .bin CPG.
//
// Produces two JSON files alongside the CPG:
//   - function_index.json : every internal method (name, file, line range,
//                           parameters, signature, injection_points). Used by
//                           Phase 1 to locate the target function from a
//                           (file_path, func_name) and to compute summary
//                           injection sites for Phase 6.
//   - call_graph.json     : every call site (caller, callee, file, line,
//                           resolved-or-not, arguments). Used by Phase 1 to
//                           fan out caller/callee neighborhoods around `ft`
//                           and by Phase 2 to know which actual args flow
//                           into a callee.
//
// Invoked by JoernRunner.script:
//
//   joern --script scripts/export_cpg_artifacts.sc \
//       --param cpgPath=/abs/path/to/repo.cpg.bin \
//       --param outDir=/abs/path/to/outputs/cpg/<cpg_key>
//
// Both args must be absolute paths. The script does NOT delete or rebuild the
// CPG; it only reads it via importCpg.

import java.nio.file.{Files, Paths}

@main def main(cpgPath: String, outDir: String): Unit = {
  println(s"[export] importing CPG: $cpgPath")
  importCpg(cpgPath)

  val outDirP = Paths.get(outDir)
  Files.createDirectories(outDirP)

  // ---- function_index.json -------------------------------------------------
  val rawMethods = cpg.method.filter(m => isIndexableMethod(m)).l
  val methods = rawMethods
    .groupBy(m => (m.fullName, m.filename, m.lineNumber.getOrElse(-1)))
    .values
    .map(_.head)
    .toList
    .sortBy(m => (Option(m.filename).getOrElse(""), m.lineNumber.getOrElse(Int.MaxValue), m.fullName))
  val sourceBackedExternal = methods.count(m => m.isExternal && hasSourceLocation(m))
  println(s"[export] functions: ${methods.size} (source-backed external-like: $sourceBackedExternal)")

  val funcSb = new StringBuilder
  funcSb.append("{\n  \"functions\": [\n")
  methods.zipWithIndex.foreach { case (m, i) =>
    val params = m.parameter.l.map { p =>
      s"""{"index": ${p.index}, "name": ${esc(p.name)}, "type": ${esc(p.typeFullName)}}"""
    }.mkString(", ")
    // injection_points: where Phase 6 may insert evidence summaries.
    //   - function_entry      : the line of the function definition itself
    //   - before_callsite_lines: every line that contains a call into another
    //                            *internal* function. Calls to library/extern
    //                            symbols are excluded since we never have a
    //                            callee summary for them.
    val funcEntry = m.lineNumber.getOrElse(-1)
    val callsInM = m.call.l
    val internalCallLines = callsInM
      .filter(c => c.callee.l.exists(callee => isIndexableMethod(callee)))
      .flatMap(_.lineNumber.toList)
      .distinct
      .sorted
    val ipBefore = "[" + internalCallLines.mkString(", ") + "]"
    val injectionPoints =
      s"""{"function_entry": $funcEntry, "before_callsite_lines": $ipBefore}"""
    funcSb.append("    {")
    funcSb.append(s""""name": ${esc(m.name)}, """)
    funcSb.append(s""""full_name": ${esc(m.fullName)}, """)
    funcSb.append(s""""file": ${esc(m.filename)}, """)
    funcSb.append(s""""start_line": ${m.lineNumber.getOrElse(-1)}, """)
    funcSb.append(s""""end_line": ${m.lineNumberEnd.getOrElse(-1)}, """)
    funcSb.append(s""""signature": ${esc(m.signature)}, """)
    funcSb.append(s""""parameters": [$params], """)
    funcSb.append(s""""injection_points": $injectionPoints""")
    funcSb.append("}")
    if (i < methods.size - 1) funcSb.append(",")
    funcSb.append("\n")
  }
  funcSb.append("  ]\n}\n")
  Files.writeString(outDirP.resolve("function_index.json"), funcSb.toString)
  println("[export] wrote function_index.json")

  // ---- call_graph.json -----------------------------------------------------
  val calls = cpg.call.l
  println(s"[export] call sites: ${calls.size}")

  val cgSb = new StringBuilder
  cgSb.append("{\n  \"edges\": [\n")
  calls.zipWithIndex.foreach { case (c, i) =>
    val callerFn = c.method
    val callees = c.callee.l
    val resolvedName = callees.headOption.map(_.fullName).getOrElse(c.name)
    val isResolved = callees.nonEmpty
    // Actual arguments at this callsite, ordered by Joern's argumentIndex so
    // index 0 in the output matches the callee's first declared parameter.
    // argumentIndex == 0 is reserved for the receiver (`this`/instance) and
    // is dropped here -- BigVul C code rarely produces one but a few
    // transpiled C++ samples do.
    val argsCode = c.argument.l
      .filter(_.argumentIndex >= 1)
      .sortBy(_.argumentIndex)
      .map(a => esc(a.code))
    val argsJson = "[" + argsCode.mkString(", ") + "]"
    cgSb.append("    {")
    cgSb.append(s""""caller": ${esc(callerFn.name)}, """)
    cgSb.append(s""""caller_full_name": ${esc(callerFn.fullName)}, """)
    cgSb.append(s""""caller_file": ${esc(callerFn.filename)}, """)
    cgSb.append(s""""call_line": ${c.lineNumber.getOrElse(-1)}, """)
    cgSb.append(s""""callee": ${esc(resolvedName)}, """)
    cgSb.append(s""""callee_name_at_site": ${esc(c.name)}, """)
    cgSb.append(s""""is_resolved": $isResolved, """)
    cgSb.append(s""""arguments": $argsJson""")
    cgSb.append("}")
    if (i < calls.size - 1) cgSb.append(",")
    cgSb.append("\n")
  }
  cgSb.append("  ]\n}\n")
  Files.writeString(outDirP.resolve("call_graph.json"), cgSb.toString)
  println("[export] wrote call_graph.json")

  println("[export] done.")
}

// JSON-escape a string and wrap it in double quotes. Returns the literal
// string "null" (no quotes) for null inputs, which keeps downstream loaders
// from choking on missing fields.
def esc(s: String): String = {
  if (s == null) return "null"
  val sb = new StringBuilder
  sb.append('"')
  s.foreach {
    case '\\' => sb.append("\\\\")
    case '"'  => sb.append("\\\"")
    case '\b' => sb.append("\\b")
    case '\f' => sb.append("\\f")
    case '\n' => sb.append("\\n")
    case '\r' => sb.append("\\r")
    case '\t' => sb.append("\\t")
    case c if c < 0x20 => sb.append(f"\\u${c.toInt}%04x")
    case c => sb.append(c)
  }
  sb.append('"')
  sb.toString
}

def isIndexableMethod(m: io.shiftleft.codepropertygraph.generated.nodes.Method): Boolean = {
  if (isSyntheticMethodName(m.name)) return false
  !m.isExternal || hasSourceLocation(m)
}

def hasSourceLocation(m: io.shiftleft.codepropertygraph.generated.nodes.Method): Boolean = {
  val file = Option(m.filename).getOrElse("")
  file.nonEmpty && !file.startsWith("<") && m.lineNumber.isDefined
}

def isSyntheticMethodName(name: String): Boolean = {
  if (name == null) return true
  name.startsWith("<operator>") ||
    name.startsWith("<builtin>") ||
    name.startsWith("<unresolved")
}
