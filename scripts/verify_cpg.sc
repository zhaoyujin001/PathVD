// scripts/verify_cpg.sc
//
// Verify a CPG produced by Phase 0:
//   1) sanity counts
//   2) top files by method count
//   3) presence of expected target functions
//   4) full method list in a specific file (for spot-checking against source)
//
// Usage:
//   joern --script scripts/verify_cpg.sc \
//     --param cpgPath=outputs/cpg/tcpdump__15d235ca/repo.cpg.bin

@main def main(
    cpgPath: String,
    targets: String = "handle_bap,handle_chap,handle_ctrl_proto,handle_mlppp,handle_pap",
    spotFile: String = "print-ppp.c",
) = {
  val sep = "=" * 64
  println(s"Loading CPG: $cpgPath")
  importCpg(cpgPath)

  println(sep)
  println("1) Sanity counts")
  println(sep)
  val nFiles    = cpg.file.size
  val nMethods  = cpg.method.size
  val nDefined  = cpg.method.filterNot(_.isExternal).size
  val nExternal = cpg.method.filter(_.isExternal).size
  val nCalls    = cpg.call.size
  val nIds      = cpg.identifier.size
  println(f"  files (incl. <unknown>) : $nFiles%6d")
  println(f"  methods total           : $nMethods%6d")
  println(f"    of which defined      : $nDefined%6d   <-- functions with bodies in source")
  println(f"    of which external     : $nExternal%6d   <-- stubs for libc/headers")
  println(f"  call sites              : $nCalls%6d")
  println(f"  identifiers             : $nIds%6d")

  println()
  println(sep)
  println("2) Top 10 files by defined-method count")
  println(sep)
  cpg.file.l
    .filterNot(_.name.startsWith("<"))           // skip <unknown>
    .map(f => (f.name, f.method.filterNot(_.isExternal).size))
    .sortBy(-_._2)
    .take(10)
    .foreach { case (name, n) => println(f"  $n%5d  $name") }

  println()
  println(sep)
  println("3) Target function presence")
  println(sep)
  targets.split(",").map(_.trim).filter(_.nonEmpty).foreach { name =>
    val methods = cpg.method.name(name).l
    if (methods.isEmpty) {
      println(f"  MISSING  $name")
    } else {
      methods.foreach { m =>
        val ln = m.lineNumber.map(_.toString).getOrElse("?")
        val ext = if (m.isExternal) " [EXTERNAL]" else ""
        println(f"  FOUND    $name%-22s  file=${m.filename}  line=$ln$ext")
      }
    }
  }

  println()
  println(sep)
  println(s"4) All defined methods in: $spotFile")
  println(sep)
  val spotMethods = cpg.method
    .filterNot(_.isExternal)
    .filter(_.filename.endsWith(spotFile))
    .l
    .sortBy(_.lineNumber.getOrElse(0))
  if (spotMethods.isEmpty) {
    println(s"  (no methods found whose file ends with '$spotFile')")
  } else {
    println(f"  ${spotMethods.size} method(s):")
    spotMethods.foreach { m =>
      val ln = m.lineNumber.map(_.toString).getOrElse("?")
      println(f"    line=$ln%5s  ${m.name}")
    }
  }

  println()
  println(sep)
  println("5) Cross-function sanity: callers of one target function")
  println(sep)
  val pickName = targets.split(",").map(_.trim).find(_.nonEmpty).getOrElse("")
  if (pickName.nonEmpty) {
    val pick = cpg.method.name(pickName).headOption
    pick match {
      case None => println(s"  (target '$pickName' not found, skipping)")
      case Some(m) =>
        println(s"  Target: ${m.name}  at ${m.filename}:${m.lineNumber.getOrElse(-1)}")
        val callers = m.callIn.method.dedup.l
        if (callers.isEmpty) {
          println("  No callers found in this CPG (function may be called only externally).")
        } else {
          println(f"  Called by ${callers.size} function(s):")
          callers.take(10).foreach { c =>
            println(f"    ${c.name}  at ${c.filename}:${c.lineNumber.getOrElse(-1)}")
          }
        }
    }
  }

  println()
  println(sep)
  println("Verification done.")
  println(sep)
}
