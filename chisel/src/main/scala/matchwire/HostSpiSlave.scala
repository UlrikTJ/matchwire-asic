package matchwire

import chisel3._
import chisel3.util._

class HostSpiSlave extends Module {
  import MatchWireSpec._

  val io = IO(new Bundle {
    val sclk       = Input(Bool())
    val csN        = Input(Bool())
    val mosi       = Input(Bool())
    val miso       = Output(Bool())

    val ruleWrEn   = Output(Bool())
    val ruleWrIdx  = Output(UInt(6.W))
    val ruleWrData = Output(UInt(RuleWidth.W))

    val cfgWrEn    = Output(Bool())
    val cfgWrAddr  = Output(UInt(8.W))
    val cfgWrData  = Output(UInt(8.W))

    val txPushEn   = Output(Bool())
    val txPushEng  = Output(UInt(2.W))
    val txPushData = Output(UInt(8.W))

    val rxPopEn    = Output(Bool())
    val rxPopEng   = Output(UInt(2.W))
    val rxPopData  = Input(UInt(8.W))

    val statusAddr = Output(UInt(8.W))
    val statusData = Input(UInt(8.W))
    val statusRdEn = Output(Bool())
  })

  // Unconditional 2-FF input synchronizers (zero CDC)
  val csSync   = RegNext(RegNext(io.csN, true.B), true.B)
  val csPrev   = RegNext(csSync, true.B)
  val sclkSync = RegNext(RegNext(io.sclk, false.B), false.B)
  val sclkPrev = RegNext(sclkSync, false.B)
  val mosiSync = RegNext(RegNext(io.mosi, false.B), false.B)

  val csFall   = !csSync && csPrev
  val sclkRise = !csSync && sclkSync && !sclkPrev
  val sclkFall = !csSync && !sclkSync && sclkPrev

  val bitIdx   = RegInit(0.U(3.W))
  val byteIdx  = RegInit(0.U(4.W))
  val rxShift  = RegInit(0.U(7.W))
  val cmdReg   = RegInit(0.U(8.W))
  val cfgAddr  = RegInit(0.U(8.W))
  val engSel   = RegInit(0.U(2.W))
  val staging  = RegInit(0.U(RuleWidth.W))
  val misoReg  = RegInit(0.U(8.W))
  val misoHold = RegInit(false.B)

  // Combinational status/pop readback lookup from current received byte (when byteIdx == 1)
  val rxNextByte = Cat(rxShift, mosiSync)
  io.statusAddr := rxNextByte
  io.rxPopEng   := Mux(byteIdx === 1.U, rxNextByte(1, 0), engSel)

  // Single-cycle pulse outputs
  val ruleWrEnReg   = RegInit(false.B)
  val ruleWrIdxReg  = RegInit(0.U(6.W))
  val cfgWrEnReg    = RegInit(false.B)
  val cfgWrAddrReg  = RegInit(0.U(8.W))
  val cfgWrDataReg  = RegInit(0.U(8.W))
  val txPushEnReg   = RegInit(false.B)
  val txPushEngReg  = RegInit(0.U(2.W))
  val txPushDataReg = RegInit(0.U(8.W))
  val rxPopEnWire   = WireDefault(false.B)
  val statusRdEnWire = WireDefault(false.B)

  ruleWrEnReg := false.B
  cfgWrEnReg  := false.B
  txPushEnReg := false.B

  when(csSync || csFall) {
    bitIdx   := 0.U
    byteIdx  := 0.U
    cmdReg   := 0.U
    misoReg  := 0.U
    misoHold := false.B
  }.otherwise {
    when(sclkRise) {
      rxShift := rxNextByte(6, 0)
      when(bitIdx === 7.U) {
        bitIdx := 0.U
        when(byteIdx =/= 15.U) {
          byteIdx := byteIdx + 1.U
        }

        when(byteIdx === 0.U) {
          cmdReg := rxNextByte
        }.otherwise {
          switch(cmdReg) {
            is(SpiCmd.WriteStaging.U) {
              staging := Cat(staging(RuleWidth - 9, 0), rxNextByte)
            }
            is(SpiCmd.CommitRule.U) {
              when(byteIdx === 1.U) {
                ruleWrEnReg  := true.B
                ruleWrIdxReg := rxNextByte(5, 0)
              }
            }
            is(SpiCmd.WriteCfg.U) {
              when(byteIdx === 1.U) {
                cfgAddr := rxNextByte
              }.otherwise {
                cfgWrEnReg   := true.B
                cfgWrAddrReg := cfgAddr
                cfgWrDataReg := rxNextByte
                cfgAddr      := cfgAddr + 1.U
              }
            }
            is(SpiCmd.ReadStatus.U) {
              when(byteIdx === 1.U) {
                statusRdEnWire := true.B
                misoReg        := io.statusData
                misoHold       := true.B
              }
            }
            is(SpiCmd.PushTx.U) {
              when(byteIdx === 1.U) {
                engSel := rxNextByte(1, 0)
              }.otherwise {
                txPushEnReg   := true.B
                txPushEngReg  := engSel
                txPushDataReg := rxNextByte
              }
            }
            is(SpiCmd.PopRx.U) {
              when(byteIdx === 1.U) {
                engSel      := rxNextByte(1, 0)
                rxPopEnWire := true.B
                misoReg     := io.rxPopData
                misoHold    := true.B
              }.elsewhen(rxNextByte(0)) {
                rxPopEnWire := true.B
                misoReg     := io.rxPopData
                misoHold    := true.B
              }
            }
          }
        }
      }.otherwise {
        bitIdx := bitIdx + 1.U
      }
    }.elsewhen(sclkFall) {
      when(misoHold) {
        misoHold := false.B
      }.otherwise {
        misoReg := Cat(misoReg(6, 0), false.B)
      }
    }
  }

  io.miso       := Mux(csSync, false.B, misoReg(7))
  io.ruleWrEn   := ruleWrEnReg
  io.ruleWrIdx  := ruleWrIdxReg
  io.ruleWrData := staging

  io.cfgWrEn    := cfgWrEnReg
  io.cfgWrAddr  := cfgWrAddrReg
  io.cfgWrData  := cfgWrDataReg

  io.txPushEn   := txPushEnReg
  io.txPushEng  := txPushEngReg
  io.txPushData := txPushDataReg

  io.rxPopEn    := rxPopEnWire
  io.statusRdEn := statusRdEnWire
}
