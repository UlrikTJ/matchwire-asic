package matchwire

import java.nio.charset.StandardCharsets
import java.nio.file.{Files, Paths}

/**
 * Verified Scala -> JSON Bitstream Exporter.
 *
 * Verifies every entry in ProtocolCatalog with MatchWireVerifier before emitting
 * packed 69-bit (9-byte big-endian) Host SPI staging payloads for the Python / RP2040 SDK.
 */
object EmitBitstreams extends App {
  private val DefaultOutPath = "../host/verified_bitstreams.json"

  private def escapeJson(s: String): String = {
    val sb = new StringBuilder(s.length)
    s.foreach {
      case '\\' => sb.append("\\\\")
      case '"'  => sb.append("\\\"")
      case '\n' => sb.append("\\n")
      case '\r' => sb.append("\\r")
      case '\t' => sb.append("\\t")
      case c if c < ' ' => sb.append(f"\\u${c.toInt}%04x")
      case c => sb.append(c)
    }
    sb.toString()
  }

  private def optJson[T](v: Option[T]): String = v.map(_.toString).getOrElse("null")

  /** Engine register values the host must write before running the program (see ProtocolSetup). */
  private def renderSetup(s: EngineSetup): String = {
    def field(key: String, value: String): String = "        \"" + key + "\": " + value
    Seq(
      "      \"setup\": {",
      field("n_cfg", optJson(s.nCfg)) + ",",
      field("aux_cfg", optJson(s.auxCfg)) + ",",
      field("msb_first", optJson(s.msbFirst)) + ",",
      field("const_cfg", optJson(s.constCfg)) + ",",
      field("crc_poly", optJson(s.crcPoly)) + ",",
      field("crc_ctrl", optJson(s.crcCtrl)) + ",",
      field("ts_capture", s.tsCapture.toString) + ",",
      field("notes", "\"" + escapeJson(s.notes) + "\""),
      "      },"
    ).mkString("\n")
  }

  def renderJson(rulesPerBank: Int = 12): String = {
    val entriesJson = ProtocolCatalog.all.map { entry =>
      val report = MatchWireVerifier.verify(entry.rules, entry.verifyCfg)
      if (!report.isStrictClean) {
        val issues = (report.errors.map("ERR: " + _) ++ report.warnings.map("WARN: " + _)).mkString("; ")
        sys.error(s"Refusing to emit unverified protocol '${entry.id}' (${entry.name}): $issues")
      }
      val hexRules = entry.rules
        .map(r => "\"" + r.stagingBytes.map(b => f"$b%02X").mkString + "\"")
        .mkString(",\n        ")
      val t0Str = entry.verifyCfg.t0.map(_.toString).getOrElse("null")
      val t1Str = entry.verifyCfg.t1.map(_.toString).getOrElse("null")
      val setupJson = renderSetup(ProtocolSetup(entry.id))
      s"""    "${escapeJson(entry.id)}": {
         |      "name": "${escapeJson(entry.name)}",
         |      "banks_required": ${entry.banksRequired},
         |      "bank_capacity": ${entry.verifyCfg.bankCapacity},
         |      "rule_count": ${entry.rules.length},
         |      "reachable_states": ${report.reachableStates.size},
         |      "max_latency_cycles": ${report.maxLatencyCycles},
         |      "verified_strict": ${report.isStrictClean},
         |      "open_drain_a": ${entry.verifyCfg.openDrainA},
         |      "open_drain_b": ${entry.verifyCfg.openDrainB},
         |      "od_mask_enabled": ${entry.verifyCfg.odMaskEnabled},
         |      "wdog_limit": ${entry.verifyCfg.wdogLimit},
         |      "bidir_pin_a": ${entry.verifyCfg.bidirPinA},
         |      "bidir_pin_b": ${entry.verifyCfg.bidirPinB},
         |      "t0": $t0Str,
         |      "t1": $t1Str,
         |      "sr_eq_mode": ${entry.srEqMode},
         |      "sr_eq_7bit": ${entry.srEq7Bit},
         |      "nrzi_rx_mode": ${entry.nrziRxMode},
         |      "phase_key_mode": ${entry.phaseKeyMode},
         |$setupJson
         |      "rules_hex": [
         |        $hexRules
         |      ]
         |    }""".stripMargin
    }.mkString(",\n")

    s"""{
       |  "schema_version": 1,
       |  "architecture": "MatchWire v1.4 (4x12 <-> 2x24 <-> 1x48)",
       |  "rules_per_bank": $rulesPerBank,
       |  "protocols": {
       |$entriesJson
       |  }
       |}
       |""".stripMargin
  }

  val outPath = Paths.get(args.headOption.getOrElse(DefaultOutPath))
  Option(outPath.getParent).foreach(p => Files.createDirectories(p))
  Files.writeString(outPath, renderJson(), StandardCharsets.UTF_8)
  println(s"Emitted ${ProtocolCatalog.all.size} strict-verified protocol bitstreams to $outPath")
}
