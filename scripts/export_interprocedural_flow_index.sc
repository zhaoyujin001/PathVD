// Export a bounded interprocedural value-port graph for deep-call processing.
//
// The Python scope planner supplies exact method full names within D_search.
// This script keeps the CPG work bounded to that corridor and emits:
//   - formal, actual, call-return, and function-return value ports;
//   - explicit actual-to-formal call bindings;
//   - direct AST-backed intra-function forwarding relations.

import java.nio.file.{Files, Paths}
import scala.collection.mutable

@main def main(cpgPath: String, scopeJson: String, outPath: String): Unit = {
  println(s"[deep-flow-export] importing CPG: $cpgPath")
  importCpg(cpgPath)

  val scope = ujson.read(Files.readString(Paths.get(scopeJson))).obj
  val scopedNames = scope("functions").arr.map(_("full_name").str).toSet
  val methods = cpg.method.filter(m => scopedNames.contains(m.fullName)).l
    .groupBy(_.fullName).values.map(_.head).toSeq.sortBy(_.fullName)
  val methodNames = methods.map(_.fullName).toSet
  val methodHasBody = methods.map { method =>
    method.fullName -> (!method.isExternal && method.block.code != "<empty>")
  }.toMap
  val unresolvedFunctions = scopedNames.diff(methodNames).toSeq.sorted

  println(s"[deep-flow-export] requested=${scopedNames.size} located=${methods.size}")

  val ports = mutable.LinkedHashMap.empty[String, ujson.Obj]
  val edges = mutable.LinkedHashMap.empty[String, ujson.Obj]
  val callsites = mutable.ArrayBuffer.empty[ujson.Obj]
  val formalPorts = mutable.Map.empty[(String, Int), String]
  val formalNames = mutable.Map.empty[(String, Int), String]
  val methodReturnPorts = mutable.Map.empty[String, String]
  val methodCallsiteIds = mutable.Map.empty[String, mutable.ArrayBuffer[String]]
  val methodEdgeIds = mutable.Map.empty[String, mutable.LinkedHashSet[String]]
  val argumentIdentifiers = mutable.Map.empty[(Long, Int), Set[String]]
  val argumentNestedCallIds = mutable.Map.empty[(Long, Int), Set[Long]]
  val returnedIdentifiers = mutable.Map.empty[String, Set[String]]
  val returnedCallIds = mutable.Map.empty[String, Set[Long]]
  val callRecords = mutable.ArrayBuffer.empty[(Long, String, String, Seq[(Int, String)], String)]

  methods.foreach { method =>
    val methodName = method.fullName
    val file = Option(method.filename).getOrElse("")
    val start = method.lineNumber.getOrElse(1)
    val end = method.lineNumberEnd.getOrElse(start)
    methodCallsiteIds.getOrElseUpdate(methodName, mutable.ArrayBuffer.empty)
    methodEdgeIds.getOrElseUpdate(methodName, mutable.LinkedHashSet.empty)

    method.parameter.l.filter(_.index >= 1).sortBy(_.index).foreach { parameter =>
      val index = parameter.index - 1
      val portId = s"port:${method.id}:formal:$index"
      formalPorts((methodName, index)) = portId
      formalNames((methodName, index)) = parameter.name
      addPort(
        ports, portId, methodName, "formal_parameter", file,
        parameter.lineNumber.getOrElse(start), parameter.name, Some(index),
        Option(parameter.code).getOrElse(parameter.name), parameter.id.toString,
      )
    }

    val returnPortId = s"port:${method.id}:return"
    methodReturnPorts(methodName) = returnPortId
    addPort(
      ports, returnPortId, methodName, "function_return", file, end,
      s"$methodName return", None, "<method-return>", method.id.toString,
    )
  }

  methods.foreach { method =>
    val methodName = method.fullName
    val file = Option(method.filename).getOrElse("")
    val methodStart = method.lineNumber.getOrElse(1)
    val returnNodes = method.ast.isReturn.l
    returnedIdentifiers(methodName) = returnNodes.flatMap(_.ast.isIdentifier.name.l).toSet
    returnedCallIds(methodName) = returnNodes.flatMap(_.ast.isCall.id.l).toSet
    val calls = method.ast.isCall.l.sortBy(_.id)
    calls.foreach { call =>
      val callsiteId = s"call:${call.id}"
      val line = call.lineNumber.getOrElse(methodStart)
      val callees = call.callee.l
      val calleeName = callees.headOption.map(_.fullName).getOrElse(call.name)
      val resolved = callees.nonEmpty
      val actuals = call.argument.l.filter(_.argumentIndex >= 1).sortBy(_.argumentIndex)
      val actualPortRows = actuals.map { argument =>
        val index = argument.argumentIndex - 1
        argumentIdentifiers((call.id, argument.argumentIndex)) =
          argument.ast.isIdentifier.name.toSet
        argumentNestedCallIds((call.id, argument.argumentIndex)) =
          argument.ast.isCall.id.toSet
        val portId = s"port:${call.id}:actual:$index"
        addPort(
          ports, portId, methodName, "call_actual_argument", file,
          argument.lineNumber.getOrElse(line), Option(argument.code).getOrElse(s"arg$index"),
          Some(index), Option(argument.code).getOrElse(""), argument.id.toString,
        )
        (index, portId)
      }
      val callReturnPort = s"port:${call.id}:return"
      addPort(
        ports, callReturnPort, methodName, "call_return", file, line,
        s"$calleeName return", None, Option(call.code).getOrElse(call.name), call.id.toString,
      )
      val formalIds = actualPortRows.flatMap { case (index, _) => formalPorts.get((calleeName, index)) }
      callsites.append(ujson.Obj(
        "callsite_id" -> callsiteId,
        "caller_full_name" -> methodName,
        "callee_full_name" -> calleeName,
        "file" -> file,
        "line" -> line,
        "resolved" -> resolved,
        "actual_port_ids" -> ujson.Arr.from(actualPortRows.map(_._2)),
        "formal_port_ids" -> ujson.Arr.from(formalIds),
        "return_port_id" -> callReturnPort,
      ))
      methodCallsiteIds(methodName).append(callsiteId)
      callRecords.append((
        call.id,
        methodName,
        calleeName,
        actualPortRows,
        callReturnPort,
      ))
    }
  }

  val callsByCaller: Map[
    String,
    Seq[(Long, String, String, Seq[(Int, String)], String)],
  ] = callRecords.toSeq.groupBy(_._2)
  val noCallRecords = Seq.empty[(Long, String, String, Seq[(Int, String)], String)]
  val callReturnPortsById = callRecords.map(row => row._1 -> row._5).toMap

  callRecords.foreach { case (callId, callerName, calleeName, actualPortRows, callReturnPort) =>
    actualPortRows.foreach { case (index, actualPort) =>
      formalPorts.get((calleeName, index)).foreach { formalPort =>
        addEdge(
          edges, methodEdgeIds, callerName, actualPort, formalPort,
          "actual_to_formal", "high",
          Seq("resolved callee and matching argument index"),
          crossesCallBoundary = true,
        )
      }
    }

    actualPortRows.foreach { case (argumentIndex, actualPort) =>
      formalPorts.keys.filter(_._1 == callerName).toSeq.sortBy(_._2).foreach { case (_, parameterIndex) =>
        parameterArgumentEvidence(
          callerName,
          parameterIndex + 1,
          callId,
          argumentIndex + 1,
          formalNames,
          argumentIdentifiers,
        ).foreach { case (confidence, evidence) =>
          val formalPort = formalPorts((callerName, parameterIndex))
          addEdge(
            edges, methodEdgeIds, callerName, formalPort, actualPort,
            "formal_to_call_argument", confidence, Seq(evidence),
          )
        }
      }
      argumentNestedCallIds
        .getOrElse((callId, argumentIndex + 1), Set.empty)
        .toSeq.sorted
        .foreach { sourceCallId =>
          callReturnPortsById.get(sourceCallId).foreach { sourceReturnPort =>
            addEdge(
              edges, methodEdgeIds, callerName, sourceReturnPort, actualPort,
              "call_return_to_call_argument", "high", Seq("call is directly nested in call argument AST"),
            )
          }
        }
    }
  }

  callsByCaller.toSeq.sortBy(_._1).foreach { case (callerName, records) =>
    val latestArgumentByIdentifier = mutable.Map.empty[String, (Long, Int, String)]
    records.sortBy(_._1).foreach { case (callId, _, _, actualPortRows, _) =>
      actualPortRows.foreach { case (argumentIndex, actualPort) =>
        val identifiers = argumentIdentifiers
          .getOrElse((callId, argumentIndex + 1), Set.empty)
          .toSeq.sorted
        val sharedBySource = mutable.LinkedHashMap.empty[
          (Long, Int, String),
          mutable.LinkedHashSet[String],
        ]
        identifiers.foreach { identifier =>
          latestArgumentByIdentifier.get(identifier).foreach { source =>
            sharedBySource
              .getOrElseUpdate(source, mutable.LinkedHashSet.empty)
              .add(identifier)
          }
        }
        sharedBySource.foreach { case ((_, _, sourceActualPort), shared) =>
          addEdge(
            edges, methodEdgeIds, callerName, sourceActualPort, actualPort,
            "call_argument_to_call_argument", "medium",
            Seq(s"shared call-argument identifiers: ${shared.mkString(",")}"),
          )
        }
      }
      actualPortRows.foreach { case (argumentIndex, actualPort) =>
        argumentIdentifiers
          .getOrElse((callId, argumentIndex + 1), Set.empty)
          .foreach { identifier =>
            latestArgumentByIdentifier(identifier) = (callId, argumentIndex, actualPort)
          }
      }
    }
  }

  methods.foreach { method =>
    val methodName = method.fullName
    val returnPort = methodReturnPorts(methodName)
    if (methodHasBody.getOrElse(methodName, false)) {
      formalPorts.keys.filter(_._1 == methodName).toSeq.sortBy(_._2).foreach { case (_, parameterIndex) =>
        if (parameterReturnedDirectly(methodName, parameterIndex + 1, formalNames, returnedIdentifiers)) {
          addEdge(
            edges, methodEdgeIds, methodName, formalPorts((methodName, parameterIndex)), returnPort,
            "formal_to_function_return", "high", Seq("return AST directly references formal parameter"),
          )
        }
      }
      callsByCaller.getOrElse(methodName, noCallRecords).foreach { case (callId, _, _, _, callReturnPort) =>
        if (returnedCallIds.getOrElse(methodName, Set.empty).contains(callId)) {
          addEdge(
            edges, methodEdgeIds, methodName, callReturnPort, returnPort,
            "call_return_to_function_return", "high", Seq("return AST directly contains call"),
          )
        }
      }
    }
  }

  val functions = methods.map { method =>
    val methodName = method.fullName
    val start = method.lineNumber.getOrElse(1)
    ujson.Obj(
      "function_full_name" -> methodName,
      "file" -> Option(method.filename).getOrElse(""),
      "line_start" -> start,
      "line_end" -> method.lineNumberEnd.getOrElse(start),
      "parameter_port_ids" -> ujson.Arr.from(
        formalPorts.toSeq.filter(_._1._1 == methodName).sortBy(_._1._2).map(_._2)
      ),
      "return_port_ids" -> ujson.Arr(methodReturnPorts(methodName)),
      "callsite_ids" -> ujson.Arr.from(methodCallsiteIds(methodName)),
      "edge_ids" -> ujson.Arr.from(methodEdgeIds(methodName)),
      "fact_ids" -> ujson.Arr(),
      "complete" -> methodHasBody.getOrElse(methodName, false),
      "limitations" -> (
        if (methodHasBody.getOrElse(methodName, false)) ujson.Arr("direct_ast_flow_evidence_only")
        else ujson.Arr("external_or_declaration_without_body")
      ),
    )
  }

  val payload = ujson.Obj(
    "schema_version" -> "interprocedural_flow_index_v1",
    "cpg_key" -> scope("cpg_key"),
    "project" -> scope("project"),
    "commit" -> scope("commit"),
    "target_full_names" -> scope("target_full_names"),
    "depth_budget" -> scope("depth_budget"),
    "ports" -> ujson.Arr.from(ports.values),
    "edges" -> ujson.Arr.from(edges.values),
    "callsites" -> ujson.Arr.from(callsites),
    "functions" -> ujson.Arr.from(functions),
    "facts" -> ujson.Arr(),
    "unresolved_functions" -> ujson.Arr.from(unresolvedFunctions),
    "truncated" -> false,
  )
  val output = Paths.get(outPath)
  Option(output.getParent).foreach(Files.createDirectories(_))
  Files.writeString(output, ujson.write(payload, indent = 2))
  println(s"[deep-flow-export] wrote $outPath ports=${ports.size} edges=${edges.size}")
}

private def addPort(
  ports: mutable.LinkedHashMap[String, ujson.Obj],
  portId: String,
  functionName: String,
  kind: String,
  file: String,
  line: Int,
  symbol: String,
  index: Option[Int],
  code: String,
  nodeId: String,
): Unit = {
  if (!ports.contains(portId)) {
    val safeSymbol = Option(symbol).map(_.trim).filter(_.nonEmpty).getOrElse(
      index.map(value => s"$kind[$value]").getOrElse(kind)
    )
    ports(portId) = ujson.Obj(
      "port_id" -> portId,
      "function_full_name" -> functionName,
      "kind" -> kind,
      "file" -> file,
      "line" -> math.max(1, line),
      "symbol" -> safeSymbol,
      "index" -> index.map(value => ujson.Num(value.toDouble)).getOrElse(ujson.Null),
      "code" -> code,
      "node_id" -> nodeId,
    )
  }
}

private def addEdge(
  edges: mutable.LinkedHashMap[String, ujson.Obj],
  methodEdgeIds: mutable.Map[String, mutable.LinkedHashSet[String]],
  ownerMethod: String,
  fromPort: String,
  toPort: String,
  relation: String,
  confidence: String,
  evidence: Seq[String],
  crossesCallBoundary: Boolean = false,
): Unit = {
  val edgeId = s"edge:$relation:$fromPort:$toPort"
  if (!edges.contains(edgeId)) {
    edges(edgeId) = ujson.Obj(
      "edge_id" -> edgeId,
      "from_port_id" -> fromPort,
      "to_port_id" -> toPort,
      "relation" -> relation,
      "confidence" -> confidence,
      "evidence" -> ujson.Arr.from(evidence),
      "file" -> ujson.Null,
      "line" -> ujson.Null,
      "code" -> ujson.Null,
      "transform_kinds" -> ujson.Arr(),
      "fact_ids" -> ujson.Arr(),
      "crosses_call_boundary" -> crossesCallBoundary,
    )
    methodEdgeIds.getOrElseUpdate(ownerMethod, mutable.LinkedHashSet.empty).add(edgeId)
  }
}

private def parameterArgumentEvidence(
  methodName: String,
  parameterIndex: Int,
  callId: Long,
  argumentIndex: Int,
  formalNames: mutable.Map[(String, Int), String],
  argumentIdentifiers: mutable.Map[(Long, Int), Set[String]],
): Option[(String, String)] = {
  val parameterName = formalNames.getOrElse((methodName, parameterIndex - 1), "")
  val identifiers = argumentIdentifiers.getOrElse((callId, argumentIndex), Set.empty)
  if (parameterName.nonEmpty && identifiers.contains(parameterName)) {
    Some(("high", "call argument AST directly references formal parameter"))
  } else {
    None
  }
}

private def parameterReturnedDirectly(
  methodName: String,
  parameterIndex: Int,
  formalNames: mutable.Map[(String, Int), String],
  returnedIdentifiers: mutable.Map[String, Set[String]],
): Boolean = {
  val parameterName = formalNames.getOrElse((methodName, parameterIndex - 1), "")
  parameterName.nonEmpty && returnedIdentifiers.getOrElse(methodName, Set.empty).contains(parameterName)
}
