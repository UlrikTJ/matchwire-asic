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
      notes = "One bit lasts T0 + 1 cycles (T0 = cycles per bit - 1). The start bit is sampled T1 + 1 cycles after its falling edge, so T1 = cycles per bit / 2 - 1."
    ),
    "spi_master_mode0" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles (use T0 >= 3 for full-duplex MISO through the 2-FF synchronizer). Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "spi_master_mode1" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles (use T0 >= 3 for full-duplex MISO through the 2-FF synchronizer). Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "spi_master_mode2" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles (use T0 >= 3 for full-duplex MISO through the 2-FF synchronizer). Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "spi_master_mode3" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half an SCLK period is T0 + 1 cycles (use T0 >= 3 for full-duplex MISO through the 2-FF synchronizer). Clear msb_first for LSB-first devices. Start the engine before queuing bytes: uo_out pins drive 0 while halted, so CS_N only idles high once the program runs."
    ),
    "i2c_master_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Writes every byte in the TX FIFO as one transaction: START, the bytes (the first is (address << 1) + 0), STOP when the FIFO is empty. On a NACK it raises the IRQ, drops what is left in the TX FIFO and sends STOP. Needs the open-drain mask on SDA and SCL and match mode 0x08 (phase key). SCL low is 2 x (T0 + 1) cycles; pick T0 and T1 with matchwire_timing.i2c_master()."
    ),
    "photonic_coincidence" -> EngineSetup(
      notes = "No counter, shift-register or CRC setup needed."
    ),
    "ws2812b_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "A 1 is high for T0 + 1 cycles, a 0 for T1 + 1; every bit lasts T0 + T1 + 2 cycles, plus one low cycle between bytes (T0 = 39, T1 = 19 at 50 MHz). The program doesn't time the latch: stop queuing bytes for at least 50 us (280 us for newer parts)."
    ),
    "manchester_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Each half bit lasts T0 + 1 cycles."
    ),
    "onewire_master_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(6),
      msbFirst = Some(false),
      notes = "Each batch pushed to the TX FIFO is one transaction: reset and presence check, then the bytes. The RX FIFO gets a presence byte (0x00 = a device answered, 0x80 = nobody), then the bus as sampled for every byte: the byte itself for a write, the answer for a read (send 0xFF). Pop as they come: the RX FIFO holds 4. Queue the next batch only once the engine is back in state 0. T0 + 1 is the short time (6 us: T0 = 299 at 50 MHz), T1 + 1 the long time (70 us: T1 = 3499); reset and recovery are (aux_cfg + 1) x (T1 + 1) = 490 us with aux_cfg = 6. Needs the open-drain mask on the bus pin."
    ),
    "ps2_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(false),
      notes = "Checks odd parity and the stop bit: a bad frame is dropped and raises the IRQ. T0 + 1 cycles without a clock edge in the middle of a frame also raises the IRQ and resyncs: make it longer than a clock period (T0 = 9999, 200 us at 50 MHz). Needs match mode 0x08 (phase key; the parity is kept in outC, which isn't a PS/2 line)."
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
      notes = "aux_cfg = bytes to read after a repeated start (0 = write only). const_cfg = (address << 1) + 1. Needs the open-drain mask on SDA and SCL. On a NACK it raises the IRQ, drops everything left in the TX FIFO (including any transfer queued after this one) and sends STOP. START hold, repeated-START setup, STOP setup and bus free time are 2 x (T0 + 1) cycles; pick T0 and T1 with matchwire_timing.i2c_master()."
    ),
    "i2s_stereo_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "Half a BCLK period is T0 + 1 cycles; words are 8 bits, MSB first, left-justified. Keep the TX FIFO fed: after an underrun the next word always goes out as Left."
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
      auxCfg = Some(11),
      msbFirst = Some(false),
      constCfg = Some(0x00),
      notes = "T0 + 1 = one bit cell (4 us: T0 = 199 at 50 MHz), T1 + 1 = two cells (T1 = 399). Break = (aux_cfg + 1) x (T1 + 1) cycles: aux_cfg = 11 gives 96 us. Mark-after-break = T1 + T0 + 2 cycles (12 us). const_cfg is the start code."
    ),
    "nec_ir_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      notes = "aux_cfg = bytes per frame - 1 (3 for 32-bit NEC); it also sets the repeat-code threshold, aux_cfg x (T1 + 1) after the leader. T0 + 1 cycles is the shortest leader low accepted (a glitch filter; the 16-bit timer can't time the whole 9 ms). T1 + 1 cycles separates a 0 space (562 us) from a 1 space (1687 us) and is the unit for the timeouts: about 1.125 ms, T1 = 56249 at 50 MHz. A repeat code raises the IRQ without pushing anything; a frame pushes its bytes and raises the IRQ after the last."
    ),
    "event_spi_dac_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "const_cfg is sent when the TX FIFO is empty. The trigger is event input 0 (set its channel in CtrlEv); event input 1 is ignored. CS setup and hold are T0 + 1 cycles. Each update also pushes a byte to the RX FIFO: pop it, or the FIFO overflows after 4 updates."
    ),
    "i2c_target_slave" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "const_cfg = own 7-bit address << 1. Set t0 = 4 (SCL hold/release wait). Needs the open-drain mask on SDA. The RX FIFO holds 4 bytes, so pop promptly during multi-byte writes."
    ),
    "spi_snoop_trigger" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "const_cfg is the byte that fires the trigger event. T0 + 1 cycles is the idle timeout that realigns to a byte boundary: make it longer than the longest SCLK high or low phase and shorter than the gap between frames."
    ),
    "fault_injector" -> EngineSetup(
      notes = "Fires on event input 0 from the snooper (set its channel in CtrlEv); event input 1 is ignored. The glitch starts T0 + 1 cycles after the trigger and lasts T1 + 1 cycles. Needs the open-drain mask on the target pin."
    ),
    "manchester_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(true),
      notes = "With h cycles per half bit: T0 = 1.5 x h - 1 (locks out the edges between bits), T1 = 2.5 x h (end of frame). The first bit of every burst must be 1: send a preamble that starts with a 1."
    ),
    "usb_nrzi_unstuff_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      constCfg = Some(0x80),
      notes = "const_cfg = 0x80 matches the USB SYNC byte. T0 = bit cell - 1, T1 = bit cell / 2 - 1. Matches the 1-bit EOP from usb_nrzi_stuff_tx; for standard differential USB with a 2-bit SE0 EOP, use usb_ls_dpll_rx."
    ),
    "usb_ls_dpll_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      constCfg = Some(0x80),
      notes = "const_cfg = 0x80 matches the USB SYNC byte. T0 = bit cell - 1 (32 at 50 MHz), T1 = bit cell / 2 - 2 (15). Bit-stuff errors (seven 1s) aren't flagged: check the CRC."
    ),
    "usb_ls_diff_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      notes = "T0 = bit cell - 2, T1 = 2 x bit cell - 1: the SE0 of the EOP and the wait before answering (USB's minimum inter-packet delay of 2 bit times). Triggered by event input 0 (set its channel in CtrlEv); event input 1 is ignored. Both lines are released while idle, so put them on uio pins shared with the receiver; on uo_out pins released reads as 0 (SE0)."
    ),
    "eth_10baset_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(4),
      msbFirst = Some(false),
      notes = "T0 = 1, T1 = 2 at 50 MHz (2 + 3 cycle half bits). The TP_IDL pulse at the end of a frame lasts (aux_cfg + 1) x (T1 + 1) cycles: aux_cfg = 4 gives 300 ns."
    ),
    "eth_10baset_nlp" -> EngineSetup(
      auxCfg = Some(11),
      notes = "T0 and aux_cfg set the pulse period: T0 = 65535 with aux_cfg = 11 gives 15.73 ms at 50 MHz. T1 = 4 gives the 100 ns pulse."
    ),
    "eth_10baset_sfd_rx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(0),
      msbFirst = Some(false),
      constCfg = Some(0xd5),
      notes = "const_cfg = 0xD5 is the start-of-frame delimiter. T0 = 2, T1 = 4 at 50 MHz. The RX FIFO holds 4 bytes, so pop while the frame arrives."
    ),
    "can_20a_tx_arb" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(true),
      notes = "aux_cfg = 3 stuffs after five equal bits. One bit lasts T0 + T1 + 2 cycles (Seg1 = T0 + 1 >= 4, Seg2 = T1 + 1 >= 4). Needs the open-drain mask on the bus pin."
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
      notes = "Use T0 >= 3 and T1 >= 1. Set per scan: n_cfg = bits per scan byte - 1; const_cfg and aux_cfg give the TMS path from Run-Test/Idle (Shift-DR: 0x01 and 2, Shift-IR: 0x03 and 3)."
    ),
    "eth_10baset_fcs32_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(3),
      msbFirst = Some(false),
      constCfg = Some(0xd5),
      crcCtrl = Some(0x0b),
      notes = "Uses the CRC-32 that only E0 has, so run it on E0. T0 = 1, T1 = 2. Sends SFD (0xD5) directly without a 7-byte 0x55 preamble; aux_cfg = 3 gives a 240 ns TP_IDL."
    ),
    "eth_10baset_frame_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(6),
      msbFirst = Some(false),
      constCfg = Some(0xd5),
      crcCtrl = Some(0x0b),
      notes = "Run on E0 with eth_10baset_frame_clock on E2 and ev_in0 = 4, ev_in1 = 5 (E2's events). Leave in_a on 13 (constant 0). T0 = 1, T1 = 2 at 50 MHz; T0 = T1 = 2 at 60 MHz. Set the watchdog (65535 covers a 1514-byte frame at 50 MHz): it's what reports a host that fell behind. Push a frame in one SPI burst and wait for the IRQ before the next."
    ),
    "eth_10baset_frame_clock" -> EngineSetup(
      nCfg = Some(12),
      auxCfg = Some(3),
      notes = "Run on E2 with eth_10baset_frame_tx on E0 and ev_in0 = 0 (E0's event 0). T0 = 68 byte times - 5 and T1 = one byte time - 1: 2715 and 39 at 50 MHz, 3259 and 47 at 60 MHz."
    ),
    "modbus_crc16_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(1),
      msbFirst = Some(false),
      crcPoly = Some(0xa001),
      crcCtrl = Some(0x05),
      notes = "T0 + 1 cycles per bit (T0 = cycles per bit - 1). The stop bits last T1 + 1 cycles together: T1 = 2 x bit - 1 for 8N2, which Modbus RTU uses without parity; T1 = T0 for 8N1. The host leaves the 3.5-character gap between frames."
    ),
    "usb_ls_data_crc16_tx" -> EngineSetup(
      nCfg = Some(7),
      auxCfg = Some(5),
      msbFirst = Some(false),
      constCfg = Some(0xc3),
      crcPoly = Some(0xa001),
      crcCtrl = Some(0x07),
      notes = "const_cfg is the PID (0xC3 = DATA0). T0 = 31, T1 = 32 at 50 MHz: every bit lasts T0 + 2 = T1 + 1 cycles (33, 1% fast), and the SE0 of the EOP is 2 x (T1 + 1)."
    ),
    "photonic_dt_primary" -> EngineSetup(
      tsCapture = true,
      notes = "Run on E0 with photonic_dt_secondary on E1. T0 sets the coincidence window (cycles), T1 sets the outA strobe width (T1 + 1 cycles); fires outA and Ev0 for every pair with |dT| <= T0."
    ),
    "photonic_dt_secondary" -> EngineSetup(
      tsCapture = true,
      notes = "Run on E1 with photonic_dt_primary on E0."
    )
  )

  def apply(id: String): EngineSetup =
    byId.getOrElse(id, sys.error(s"No EngineSetup for catalog protocol '$id'"))
}
