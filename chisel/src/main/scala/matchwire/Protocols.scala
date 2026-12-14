package matchwire

object Protocols {
  import MatchWireDsl._
  import MatchWireSpec._

  /** UART TX (LSB-first, 8N1, zero jitter, back-to-back exact bit period T0+1). */
  def uartTxRules(): Seq[Rule] = {
    val IDLE  = 0
    val START = 1
    val DATA  = 2
    val STOP  = 3
    Seq(
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "uart_tx_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "uart_tx_idle_high"),
      Rule(Key(state = Some(START), timerZero = Some(1)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0),
           name = "uart_tx_bit0"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA, outA = OutOp.DriveSrBit, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "uart_tx_next_bit"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(STOP, outA = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "uart_tx_stop"),
      Rule(Key(state = Some(STOP), timerZero = Some(1), txValid = Some(1)),
           Act(START, outA = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.LoadTx, fifo = FifoOp.PopTx, cnt = CntOp.LoadNCfg),
           name = "uart_tx_back_to_back"),
      Rule(Key(state = Some(STOP), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1),
           name = "uart_tx_done")
    )
  }

  /** UART RX (LSB-first, 8N1, T1 = half-bit start centering + glitch filter, T0 = 1.0T). */
  def uartRxRules(): Seq[Rule] = {
    val IDLE       = 0
    val HALF_START = 1
    val DATA       = 2
    val STOP       = 3
    Seq(
      Rule(Key(state = Some(IDLE), inAFall = Some(1)),
           Act(HALF_START, timer = TimerOp.LoadT1, cnt = CntOp.LoadNCfg),
           name = "uart_rx_start_edge"),
      Rule(Key(state = Some(HALF_START), timerZero = Some(1), inA = Some(1)),
           Act(IDLE),
           name = "uart_rx_glitch_reject"),
      Rule(Key(state = Some(HALF_START), timerZero = Some(1), inA = Some(0)),
           Act(DATA, timer = TimerOp.LoadT0),
           name = "uart_rx_start_valid"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(0)),
           Act(DATA, timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "uart_rx_sample_bit"),
      Rule(Key(state = Some(DATA), timerZero = Some(1), cntZero = Some(1)),
           Act(STOP, timer = TimerOp.LoadT1, sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "uart_rx_push_byte"),
      Rule(Key(state = Some(STOP), timerZero = Some(1)),
           Act(IDLE),
           name = "uart_rx_stop_done")
    )
  }

  /** Full-duplex SPI Master (MSB-first, Mode 0 or Mode 3). outA=MOSI, outB=SCLK, outC=CS_N, inA=MISO. */
  def spiMasterRules(mode3: Boolean = false): Seq[Rule] = {
    val IDLE     = 0
    val SCLK_LO  = 1
    val SCLK_HI  = 2
    val CS_HOLD  = 3

    if (!mode3) {
      // Mode 0 (CPOL=0, CPHA=0): drive bit 7 on CS fall, sample MISO & update MOSI on falling edge
      Seq(
        Rule(Key(state = Some(IDLE), txValid = Some(1)),
             Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, outC = OutCOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = "spi0_start"),
        Rule(Key(state = Some(IDLE)),
             Act(IDLE, outB = OutOp.Drive0, outC = OutCOp.Drive1),
             name = "spi0_idle"),
        Rule(Key(state = Some(SCLK_LO), timerZero = Some(1)),
             Act(SCLK_HI, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
             name = "spi0_rise"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(0)),
             Act(SCLK_LO, outA = OutOp.DriveSrBit, outB = OutOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
             name = "spi0_fall_shift"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(1)),
             Act(CS_HOLD, outB = OutOp.Drive0, timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
             name = "spi0_last_push"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1)),
             Act(IDLE, outC = OutCOp.Drive1),
             name = "spi0_cs_release")
      )
    } else {
      // Mode 3 (CPOL=1, CPHA=1): drive MOSI on leading falling edge, sample MISO on trailing rising edge
      Seq(
        Rule(Key(state = Some(IDLE), txValid = Some(1)),
             Act(SCLK_LO, outB = OutOp.Drive1, outC = OutCOp.Drive0,
                 timer = TimerOp.LoadT0, cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
             name = "spi3_start"),
        Rule(Key(state = Some(IDLE)),
             Act(IDLE, outB = OutOp.Drive1, outC = OutCOp.Drive1),
             name = "spi3_idle"),
        Rule(Key(state = Some(SCLK_LO), timerZero = Some(1)),
             Act(SCLK_HI, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
             name = "spi3_fall_drive"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(0)),
             Act(SCLK_LO, outA = OutOp.Hold, outB = OutOp.Drive1,
                 timer = TimerOp.LoadT0, cnt = CntOp.Dec, sr = SrOp.Shift),
             name = "spi3_rise_shift"),
        Rule(Key(state = Some(SCLK_HI), timerZero = Some(1), cntZero = Some(1)),
             Act(CS_HOLD, outA = OutOp.Hold, outB = OutOp.Drive1,
                 timer = TimerOp.LoadT0, sr = SrOp.Shift, fifo = FifoOp.PushRx),
             name = "spi3_last_push"),
        Rule(Key(state = Some(CS_HOLD), timerZero = Some(1)),
             Act(IDLE, outC = OutCOp.Drive1),
             name = "spi3_cs_release")
      )
    }
  }

  /**
   * I2C Master 1-byte TX transaction (START -> 8 data bits -> ACK sample -> STOP).
   * Uses true open-drain (odMask on SDA=outA/inA, SCL=outB/inB) and supports slave clock stretching!
   * T0 = quarter/half low period, T1 >= 4 cycles (respects 2-FF sync self-readback window).
   * Pushes 1 byte to RX FIFO holding {7'b0, ack_bit} (0=ACK, 1=NACK).
   */
  def i2cMasterTxRules(): Seq[Rule] = {
    val IDLE         = 0
    val START_HOLD   = 1
    val BIT_LOW      = 2
    val BIT_SETUP    = 3
    val BIT_WAIT_SCL = 4
    val BIT_HIGH     = 5
    val ACK_LOW      = 6
    val ACK_SETUP    = 7
    val ACK_WAIT_SCL = 8
    val ACK_HIGH     = 9
    val STOP_1       = 10
    val STOP_2       = 11

    Seq(
      // Idle: release SDA=1, SCL=1; start when tx_valid=1
      Rule(Key(state = Some(IDLE), txValid = Some(1)),
           Act(START_HOLD, outA = OutOp.Drive0, outB = OutOp.Drive1, timer = TimerOp.LoadT0,
               cnt = CntOp.LoadNCfg, sr = SrOp.LoadTx, fifo = FifoOp.PopTx),
           name = "i2c_start"),
      Rule(Key(state = Some(IDLE)),
           Act(IDLE, outA = OutOp.Drive1, outB = OutOp.Drive1),
           name = "i2c_idle"),
      // START hold -> pull SCL low, drive first bit on SDA
      Rule(Key(state = Some(START_HOLD), timerZero = Some(1)),
           Act(BIT_LOW, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_scl_fall_start"),
      // Hold SCL low for T0, then release SCL (wait T1 >= 4 cycles before sampling SCL for stretch)
      Rule(Key(state = Some(BIT_LOW), timerZero = Some(1)),
           Act(BIT_SETUP, outB = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "i2c_bit_scl_rel"),
      Rule(Key(state = Some(BIT_SETUP), timerZero = Some(1)),
           Act(BIT_WAIT_SCL, timer = TimerOp.Pause),
           name = "i2c_bit_sync_wait"),
      // Clock stretching: pause here until external SCL (inB) reads 1
      Rule(Key(state = Some(BIT_WAIT_SCL), inB = Some(1)),
           Act(BIT_HIGH, timer = TimerOp.LoadT0),
           name = "i2c_bit_scl_high"),
      // After SCL high for T0: next bit or ACK phase
      Rule(Key(state = Some(BIT_HIGH), timerZero = Some(1), cntZero = Some(0)),
           Act(BIT_LOW, outA = OutOp.DriveSrBit, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               cnt = CntOp.Dec, sr = SrOp.Shift),
           name = "i2c_next_bit"),
      Rule(Key(state = Some(BIT_HIGH), timerZero = Some(1), cntZero = Some(1)),
           Act(ACK_LOW, outA = OutOp.Drive1, outB = OutOp.Drive0, timer = TimerOp.LoadT0),
           name = "i2c_ack_phase"),
      // ACK cycle: release SCL, wait T1, wait for stretch, sample SDA into sr + push RX
      Rule(Key(state = Some(ACK_LOW), timerZero = Some(1)),
           Act(ACK_SETUP, outB = OutOp.Drive1, timer = TimerOp.LoadT1),
           name = "i2c_ack_scl_rel"),
      Rule(Key(state = Some(ACK_SETUP), timerZero = Some(1)),
           Act(ACK_WAIT_SCL, timer = TimerOp.Pause),
           name = "i2c_ack_sync_wait"),
      Rule(Key(state = Some(ACK_WAIT_SCL), inB = Some(1)),
           Act(ACK_HIGH, timer = TimerOp.LoadT0),
           name = "i2c_ack_scl_high"),
      Rule(Key(state = Some(ACK_HIGH), timerZero = Some(1)),
           Act(STOP_1, outA = OutOp.Drive0, outB = OutOp.Drive0, timer = TimerOp.LoadT0,
               sr = SrOp.Shift, fifo = FifoOp.PushRx),
           name = "i2c_ack_sample_stop1"),
      // STOP: SCL rises first, then SDA rises
      Rule(Key(state = Some(STOP_1), timerZero = Some(1)),
           Act(STOP_2, outA = OutOp.Drive0, outB = OutOp.Drive1, timer = TimerOp.LoadT0),
           name = "i2c_stop_scl_high"),
      Rule(Key(state = Some(STOP_2), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive1, outB = OutOp.Drive1),
           name = "i2c_stop_done")
    )
  }

  /**
   * Photonic Coincidence Detector + 1-Cycle Feed-Forward Strobe.
   * Detects arrival of edges on inA and inB within window T0 (or simultaneous),
   * fires outA strobe for T1 cycles + Ev0 trigger + increments aux coincidence counter.
   */
  def photonicCoincidenceRules(): Seq[Rule] = {
    val IDLE   = 0
    val WAIT_B = 1
    val WAIT_A = 2
    val STROBE = 3
    Seq(
      // Simultaneous rising edges -> immediate strobe + EV0
      Rule(Key(state = Some(IDLE), inARise = Some(1), inBRise = Some(1)),
           Act(STROBE, outA = OutOp.Drive1, timer = TimerOp.LoadT1, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "photonic_simul"),
      // A arrives alone -> open window T0 waiting for B
      Rule(Key(state = Some(IDLE), inARise = Some(1)),
           Act(WAIT_B, timer = TimerOp.LoadT0),
           name = "photonic_a_first"),
      // B arrives alone -> open window T0 waiting for A
      Rule(Key(state = Some(IDLE), inBRise = Some(1)),
           Act(WAIT_A, timer = TimerOp.LoadT0),
           name = "photonic_b_first"),
      // B arrives inside A's window -> coincidence!
      Rule(Key(state = Some(WAIT_B), inBRise = Some(1)),
           Act(STROBE, outA = OutOp.Drive1, timer = TimerOp.LoadT1, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "photonic_coinc_ab"),
      // A arrives inside B's window -> coincidence!
      Rule(Key(state = Some(WAIT_A), inARise = Some(1)),
           Act(STROBE, outA = OutOp.Drive1, timer = TimerOp.LoadT1, aux = AuxOp.Inc, evOut = EvOutOp.FireEv0),
           name = "photonic_coinc_ba"),
      // Window timeout -> back to IDLE
      Rule(Key(state = Some(WAIT_B), timerZero = Some(1)),
           Act(IDLE),
           name = "photonic_timeout_b"),
      Rule(Key(state = Some(WAIT_A), timerZero = Some(1)),
           Act(IDLE),
           name = "photonic_timeout_a"),
      // End of strobe pulse
      Rule(Key(state = Some(STROBE), timerZero = Some(1)),
           Act(IDLE, outA = OutOp.Drive0),
           name = "photonic_strobe_end")
    )
  }
}
