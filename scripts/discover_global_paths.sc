// Global sink-first evidence path discovery.
//
// Inputs are endpoint candidates from target_related_anchors.json. Endpoint
// recall is bounded by the configured target neighborhood, while Joern's
// data-flow query is allowed to traverse the whole CPG.

import java.nio.file.{Files, Paths}
import scala.util.control.NonFatal

@main def main(cpgPath: String, candidatesJson: String, outPath: String, maxFlows: String = "3"): Unit = {
  println(s"[global-discover] importing CPG: $cpgPath")
  importCpg(cpgPath)

  val candidates = ujson.read(Files.readString(Paths.get(candidatesJson))).arr
  val maxFlowCount = try maxFlows.toInt catch { case _: Throwable => 3 }
  val results = ujson.Arr()

  candidates.foreach { value =>
    val candidate = value.obj
    val candidateId = jsonString(candidate, "candidate_id")
    println(s"[global-discover] candidate=$candidateId")
    val row = try resolveOne(candidate, maxFlowCount)
    catch {
      case NonFatal(e) =>
        ujson.Obj(
          "candidate_id" -> candidateId,
          "sample_id" -> jsonString(candidate, "sample_id"),
          "path_status" -> "rejected_candidate",
          "reject_reason" -> "resolver_error",
          "error" -> e.getClass.getName,
          "error_message" -> Option(e.getMessage).getOrElse("")
        )
    }
    results.value.append(row)
  }

  val out = ujson.Obj(
    "schema_version" -> "global_path_discovery_v1",
    "cpg_path" -> cpgPath,
    "n_candidates" -> candidates.size,
    "results" -> results,
  )
  val outP = Paths.get(outPath)
  Option(outP.getParent).foreach(Files.createDirectories(_))
  Files.writeString(outP, ujson.write(out, indent = 2))
  println(s"[global-discover] wrote $outPath")
}

private def resolveOne(candidate: ujson.Obj, maxFlowCount: Int): ujson.Obj = {
  val sink = candidate("sink").obj
  val sources = jsonObjArray(candidate, "source_anchors")
  val sinkFile = jsonString(sink, "file")
  val sinkLine = jsonInt(sink, "line").getOrElse(-1)
  val sinkApi = jsonString(sink, "api_name")
  val dangerIndexes = sink.obj.get("danger_arg_indexes").map(_.arr.flatMap(asInt).toSet).getOrElse(Set.empty[Int])

  val sinkArgs = locateSinkDangerArgs(sinkFile, sinkLine, sinkApi, dangerIndexes).l
  val sourceCalls = locateGlobalSourceAnchorCalls(sources).l
  val flows =
    if (sinkArgs.nonEmpty && sourceCalls.nonEmpty) {
      locateSinkDangerArgs(sinkFile, sinkLine, sinkApi, dangerIndexes)
        .reachableByFlows(locateGlobalSourceAnchorCalls(sources))
        .l
    } else List.empty

  val renderedFlows = ujson.Arr.from(flows.take(maxFlowCount).zipWithIndex.map { case (flow, idx) =>
    renderFlow(flow, idx)
  })
  val firstFlowNodes = renderedFlows.arr.headOption.map(_("nodes").arr).getOrElse(Seq.empty[ujson.Value])
  val status = if (flows.nonEmpty) "valid_dataflow_path" else "rejected_candidate"
  val rejectReason =
    if (flows.nonEmpty) ""
    else if (sinkArgs.isEmpty) "sink_danger_arg_not_located"
    else if (sourceCalls.isEmpty) "source_anchors_not_located"
    else "no_source_to_danger_arg_flow"

  ujson.Obj(
    "candidate_id" -> jsonString(candidate, "candidate_id"),
    "sample_id" -> jsonString(candidate, "sample_id"),
    "target_full_name" -> jsonString(candidate, "target_full_name"),
    "path_status" -> status,
    "path_resolution_mode" -> (if (flows.nonEmpty) "global_sink_first_dataflow" else "unvalidated_global_candidate"),
    "relation_kind" -> (if (flows.nonEmpty) "global_source_anchor_to_sink_danger_arg" else "unvalidated_global_anchor_pair"),
    "reject_reason" -> (if (rejectReason.nonEmpty) rejectReason else ujson.Null),
    "endpoint_scope" -> jsonString(candidate, "endpoint_scope"),
    "flow_scope" -> "whole_cpg",
    "source_anchor_count" -> sources.size,
    "source_call_count" -> sourceCalls.size,
    "sink_danger_arg_count" -> sinkArgs.size,
    "flow_count" -> flows.size,
    "source_anchors" -> ujson.Arr.from(sources),
    "sink_anchor" -> candidate("sink"),
    "source_resolution" -> ujson.Obj(
      "nodes" -> ujson.Arr.from(sourceCalls.take(20).map(renderNode))
    ),
    "sink_resolution" -> ujson.Obj(
      "danger_args" -> ujson.Arr.from(sinkArgs.take(10).map(renderNode))
    ),
    "flows" -> renderedFlows,
    "flow_steps" -> ujson.Arr.from(firstFlowNodes),
    "slice_seeds" -> sliceSeeds(firstFlowNodes),
  )
}

private def locateCalls(file: String, line: Int, apiName: String) = {
  cpg.call.filter { c =>
    val fileOk = file.isEmpty || Option(c.method).exists(m => Option(m.filename).getOrElse("").endsWith(file))
    val lineOk = line <= 0 || c.lineNumber.contains(line)
    val apiOk = apiName.isEmpty || c.name == apiName || c.methodFullName == apiName || simpleName(c.methodFullName) == apiName
    fileOk && lineOk && apiOk
  }
}

private def locateSinkDangerArgs(file: String, line: Int, apiName: String, dangerIndexes: Set[Int]) = {
  val args = locateCalls(file, line, apiName).argument
  if (dangerIndexes.nonEmpty) args.filter(arg => dangerIndexes.contains(arg.argumentIndex - 1))
  else args.filter(_.argumentIndex >= 1)
}

private def locateGlobalSourceAnchorCalls(anchors: Seq[ujson.Obj]) = {
  val specs = anchors.flatMap { anchor =>
    val file = jsonString(anchor, "file")
    val line = jsonInt(anchor, "line").getOrElse(-1)
    val api = jsonString(anchor, "api_name")
    if (file.nonEmpty && line > 0) Some((file, line, api)) else None
  }
  if (specs.isEmpty) cpg.call.filter(_ => false)
  else cpg.call.filter { c =>
    specs.exists { case (file, line, api) =>
      val fileOk = Option(c.method).exists(m => Option(m.filename).getOrElse("").endsWith(file))
      val lineOk = c.lineNumber.contains(line)
      val apiOk = api.isEmpty || c.name == api || c.methodFullName == api || simpleName(c.methodFullName) == api
      fileOk && lineOk && apiOk
    }
  }
}

private def renderFlow(flow: Any, idx: Int): ujson.Obj = {
  val nodes = ujson.Arr()
  try {
    val elements = flowElements(flow)
    elements.zipWithIndex.foreach { case (elem, elemIdx) =>
      nodes.value.append(renderPathElement(elem, elemIdx))
    }
  } catch {
    case NonFatal(e) =>
      nodes.value.append(ujson.Obj(
        "element_index" -> 0,
        "raw" -> flow.toString,
        "render_error" -> e.getClass.getName,
        "render_error_message" -> Option(e.getMessage).getOrElse("")
      ))
  }
  ujson.Obj("flow_index" -> idx, "raw" -> flow.toString, "nodes" -> nodes)
}

private def renderPathElement(elem: Any, idx: Int): ujson.Obj = {
  val rawNode = try elemNode(elem) catch { case _: Throwable => elem }
  val out = renderNode(rawNode)
  out.obj("element_index") = idx
  out
}

private def renderNode(rawNode: Any): ujson.Obj = {
  val node = rawNode.asInstanceOf[AnyRef]
  ujson.Obj(
    "node_id" -> reflectString(node, "id"),
    "label" -> nodeLabel(node),
    "code" -> nodeCode(node),
    "line" -> nodeLine(node),
    "file" -> nodeFile(node),
    "method" -> nodeMethod(node),
    "raw" -> node.toString,
  )
}

private def nodeLabel(node: AnyRef): String = {
  val direct = reflectString(node, "label")
  if (direct.nonEmpty) direct else node.getClass.getSimpleName.replace("$", "")
}

private def nodeCode(node: AnyRef): String = {
  val direct = reflectString(node, "code")
  if (direct.nonEmpty) direct else ""
}

private def nodeLine(node: AnyRef): Int = {
  val direct = reflectOptionInt(node, "lineNumber")
  if (direct > 0) direct else -1
}

private def nodeFile(node: AnyRef): String = {
  val direct = reflectString(node, "filename")
  if (direct.nonEmpty) return direct
  try {
    val method = node.getClass.getMethod("method").invoke(node)
    if (method == null) "" else reflectString(method.asInstanceOf[AnyRef], "filename")
  } catch { case _: Throwable => "" }
}

private def nodeMethod(node: AnyRef): String = {
  try {
    val method = node.getClass.getMethod("method").invoke(node)
    if (method == null) "" else reflectString(method.asInstanceOf[AnyRef], "fullName")
  } catch { case _: Throwable => "" }
}

private def sliceSeeds(nodes: Iterable[ujson.Value]): ujson.Obj = {
  val lines = nodes.flatMap(v => asInt(v("line"))).filter(_ > 0).distinct.sorted
  val nodeIds = nodes.map(v => jsonString(v.obj, "node_id")).filter(_.nonEmpty).distinct
  val functions = nodes.map(v => jsonString(v.obj, "method")).filter(_.nonEmpty).distinct
  val files = nodes.map(v => jsonString(v.obj, "file")).filter(_.nonEmpty).distinct
  ujson.Obj(
    "node_ids" -> ujson.Arr.from(nodeIds),
    "lines" -> ujson.Arr.from(lines),
    "functions" -> ujson.Arr.from(functions),
    "files" -> ujson.Arr.from(files),
  )
}

private def flowElements(flow: Any): Seq[Any] = {
  try {
    flow.getClass.getMethod("elements").invoke(flow) match {
      case it: Iterable[_] => it.toSeq
      case arr: Array[_] => arr.toSeq
      case other => Seq(other)
    }
  } catch {
    case _: Throwable =>
      try {
        flow.getClass.getMethod("path").invoke(flow) match {
          case it: Iterable[_] => it.toSeq
          case arr: Array[_] => arr.toSeq
          case other => Seq(other)
        }
      } catch { case _: Throwable => Seq(flow) }
  }
}

private def elemNode(elem: Any): Any = {
  val ref = elem.asInstanceOf[AnyRef]
  try ref.getClass.getMethod("node").invoke(ref)
  catch { case _: Throwable => elem }
}

private def jsonString(obj: ujson.Obj, key: String): String = {
  obj.obj.get(key).map {
    case ujson.Str(s) => s
    case ujson.Null => ""
    case other => other.toString
  }.getOrElse("")
}

private def jsonInt(obj: ujson.Obj, key: String): Option[Int] = {
  obj.obj.get(key).flatMap(asInt)
}

private def asInt(v: ujson.Value): Option[Int] = {
  try Some(v.num.toInt) catch {
    case _: Throwable =>
      v match {
        case ujson.Str(s) => try Some(s.toInt) catch { case _: Throwable => None }
        case _ => None
      }
  }
}

private def jsonObjArray(obj: ujson.Obj, key: String): Seq[ujson.Obj] = {
  obj.obj.get(key).map { value =>
    try value.arr.flatMap(asObj).toSeq catch { case _: Throwable => Seq.empty[ujson.Obj] }
  }.getOrElse(Seq.empty[ujson.Obj])
}

private def asObj(v: ujson.Value): Option[ujson.Obj] = v match {
  case o: ujson.Obj => Some(o)
  case _ => None
}

private def reflectString(node: AnyRef, name: String): String = {
  try {
    val v = node.getClass.getMethod(name).invoke(node)
    if (v == null) "" else v.toString
  } catch { case _: Throwable => "" }
}

private def reflectOptionInt(node: AnyRef, name: String): Int = {
  try {
    node.getClass.getMethod(name).invoke(node) match {
      case Some(v: Int) => v
      case Some(v) => v.toString.toInt
      case v: Int => v
      case v if v != null => v.toString.toInt
      case _ => -1
    }
  } catch { case _: Throwable => -1 }
}

private def simpleName(name: String): String = {
  if (name == null || name.isEmpty) return ""
  val noSignature = name.split("\\(", 2)(0)
  noSignature.split(":").last.split("\\.").last
}
