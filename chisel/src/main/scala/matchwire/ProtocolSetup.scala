package matchwire

/**
 * Engine register values a catalog program needs, emitted into host/verified_bitstreams.json as "setup".
 * None means the program doesn't use the field or the value is the user's choice (see notes).
 * crcPoly and crcCtrl are global registers shared by all engines.
 */
case class EngineSetup(
  nCfg:      Option[Int]     = None,
  auxCfg:    Option[Int]     = None,
  msbFirst:  Option[Boolean] = None,
  constCfg:  Option[Int]     = None,
  crcPoly:   Option[Int]     = None,
  crcCtrl:   Option[Int]     = None,
  tsCapture: Boolean         = false,
  notes:     String          = ""
)

object ProtocolSetup {
  val byId: Map[String, EngineSetup] = Map(
    "uart_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(false),
      notes = "One bit lasts T0 + 1 cycles."
    ),
    "uart_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(false),
      notes = "T0 is one bit period; T1 is the half-bit delay to the middle of the start bit."
    ),
    "spi_master_mode0" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles. Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "spi_master_mode1" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles. Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "spi_master_mode2" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles. Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "spi_master_mode3" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles. Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "i2c_master_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Needs the open-drain mask on SDA and SCL."
    ),
    "photonic_coincidence" -> EngineSetup(
      notes = "No counter, shift-register or CRC setup needed."
    ),
    "ws2812b_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "T0 and T1 set the two pulse widths; the bit period is T0 + T1."
    ),
    "manchester_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true)
    ),
    "onewire_master_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(1),
      msbFirst = Some(false),
      notes = "aux_cfg lengthens the reset pulse. Needs the open-drain mask on the bus pin."
    ),
    "ps2_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(false)
    ),
    "usb_nrzi_stuff_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      notes = "aux_cfg = 5 stuffs a 0 after six 1s. One bit cell is T0 + 2 cycles. Set msb_first to suit the data (USB itself sends LSB first)."
    ),
    "photonic_timestamp" -> EngineSetup(
      tsCapture = true,
      notes = "ts_capture makes timer-byte loads capture the free-running timestamp."
    ),
    "framed_crc16_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(1),
      msbFirst = Some(true),
      constCfg = Some(0x7e),
      crcPoly = Some(0x1021),
      crcCtrl = Some(0x01),
      notes = "const_cfg is the start and end flag byte; aux_cfg = payload bytes - 1. CRC settings are shared by all engines."
    ),
    "i2c_master_bidir_1x48" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "aux_cfg = bytes to read after a repeated start (0 = write only). const_cfg = (address << 1) + 1. Needs the open-drain mask on SDA and SCL. On a NACK it raises the IRQ, drops everything left in the TX FIFO (including any transfer queued after this one) and sends STOP."
    ),
    "i2s_stereo_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true)
    ),
    "i2s_stereo_rx" -> EngineSetup(
      nCfg = Some(6),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "n_cfg is 6 because the first bit is shifted on entry. LRCLK goes to event input 0 through EvPinSel."
    ),
    "spi_slave_mode0" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true)
    ),
    "spi_slave_cs_mode0" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      constCfg = Some(0x55),
      notes = "const_cfg is the reply byte when the TX FIFO is empty. CS_N goes to event input 0 through EvPinSel. A reply already loaded for the next frame survives FlushFifo; halt the engine to drop it."
    ),
    "dmx512_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      constCfg = Some(0x00),
      notes = "aux_cfg sets the break length (repeats - 1); const_cfg is the start code."
    ),
    "nec_ir_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      notes = "aux_cfg = bytes per frame - 1 (3 for 32-bit NEC)."
    ),
    "event_spi_dac_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "const_cfg is sent when the TX FIFO is empty. The trigger arrives on an event input; set its channel in CtrlEv."
    ),
    "i2c_target_slave" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "const_cfg = own 7-bit address << 1. Needs the open-drain mask on SDA."
    ),
    "spi_snoop_trigger" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "const_cfg is the byte that fires the trigger event."
    ),
    "fault_injector" -> EngineSetup(
      notes = "Fires on an event input from the snooper; set its channel in CtrlEv. Needs the open-drain mask on the target pin."
    ),
    "manchester_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true)
    ),
    "usb_nrzi_unstuff_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      constCfg = Some(0x80),
      notes = "const_cfg = 0x80 matches the USB SYNC byte."
    ),
    "usb_ls_dpll_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      constCfg = Some(0x80),
      notes = "const_cfg = 0x80 matches the USB SYNC byte. T0 = bit cell - 1 (32 at 50 MHz)."
    ),
    "usb_ls_diff_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      notes = "T0 = bit cell - 2, T1 = 2 x bit cell - 1 for the end of packet. Triggered from the event bus; set the channel in CtrlEv."
    ),
    "eth_10baset_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      notes = "aux_cfg = 3 gives the 300 ns TP_IDL at the end of a frame."
    ),
    "eth_10baset_nlp" -> EngineSetup(
      notes = "T0 and aux_cfg set the pulse period: T0 = 65535 with aux_cfg = 11 gives 15.73 ms at 50 MHz."
    ),
    "eth_10baset_sfd_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(false),
      constCfg = Some(0xd5),
      notes = "const_cfg = 0xD5 is the start-of-frame delimiter. T0 = 2."
    ),
    "can_20a_tx_arb" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(true),
      notes = "aux_cfg = 3 stuffs after five equal bits. Needs the open-drain mask on the bus pin."
    ),
    "swd_master_1x48" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      crcPoly = Some(0x0001),
      crcCtrl = Some(0x04),
      notes = "The CRC settings compute the SWD parity bit. To switch a target from JTAG to SWD, send the select sequence with spi_master_mode0 (LSB first) first."
    ),
    "jtag_tap_master" -> EngineSetup(
      msbFirst = Some(false),
      notes = "Set per scan: n_cfg = bits per scan byte - 1; const_cfg and aux_cfg give the TMS path from Run-Test/Idle (Shift-DR: 0x01 and 2, Shift-IR: 0x03 and 3)."
    ),
    "eth_10baset_fcs32_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      constCfg = Some(0xd5),
      crcCtrl = Some(0x0b),
      notes = "Uses the CRC-32 that only E0 has, so run it on E0. T0 = 1, T1 = 2."
    ),
    "modbus_crc16_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(1),
      msbFirst = Some(false),
      crcPoly = Some(0xa001),
      crcCtrl = Some(0x05),
      notes = "aux_cfg = 1 sends the two CRC bytes, low byte first."
    ),
    "usb_ls_data_crc16_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      constCfg = Some(0xc3),
      crcPoly = Some(0xa001),
      crcCtrl = Some(0x07),
      notes = "const_cfg is the PID (0xC3 = DATA0)."
    ),
    "photonic_dt_primary" -> EngineSetup(
      tsCapture = true,
      notes = "Run on E0 with photonic_dt_secondary on E1."
    ),
    "photonic_dt_secondary" -> EngineSetup(
      tsCapture = true,
      notes = "Run on E1 with photonic_dt_primary on E0."
    )
  )

  def apply(id: String): EngineSetup =
    byId.getOrElse(id, sys.error(s"No EngineSetup for catalog protocol '$id'"))
}
