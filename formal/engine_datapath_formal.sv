`default_nettype none

module engine_datapath_formal (
    input wire        clock,
    input wire        reset,
    input wire        io_runEn,
    input wire        io_hit,
    input wire [27:0] io_action,
    input wire        io_inA,
    input wire        io_inARise,
    input wire        io_inAFall,
    input wire        io_inB,
    input wire        io_inBRise,
    input wire        io_inBFall,
    input wire [1:0]  io_evIn,
    input wire [15:0] io_t0,
    input wire [15:0] io_t1,
    input wire [3:0]  io_nCfg,
    input wire [3:0]  io_auxCfg,
    input wire [7:0]  io_constCfg,
    input wire        io_msbFirst,
    input wire [15:0] io_crcPoly,
    input wire        io_crcInitOnes,
    input wire        io_crcXorout,
    input wire        io_crcReflect,
    input wire        io_crc32Mode,
    input wire [15:0] io_wdogLimit,
    input wire        io_clearSticky,
    input wire        io_tsCaptureMode,
    input wire        io_srEqMode,
    input wire        io_srEq7Bit,
    input wire        io_nrziRxMode,
    input wire        io_phaseKeyMode,
    input wire [15:0] io_timestamp,
    input wire        io_hostTxPush,
    input wire [7:0]  io_hostTxData,
    input wire        io_hostRxPop,
    input wire        io_flushTx,
    input wire        io_flushRx
);

  wire [19:0] io_liveKey;
  wire        io_outA_v, io_outA_oe;
  wire        io_outB_v, io_outB_oe;
  wire        io_outC_v, io_outC_oe;
  wire        io_ev0Out, io_ev1Out, io_irqOut;
  wire [7:0]  io_hostRxData;
  wire        io_txReady, io_rxValid, io_fifoErr, io_wdogFault;
  wire [4:0]  io_stateOut;

  wire [15:0] dbg_timer;
  wire [3:0]  dbg_bitcnt;
  wire [3:0]  dbg_aux;
  wire        dbg_timerZeroReg;
  wire        dbg_cntZeroReg;
  wire        dbg_auxZeroReg;
  wire [15:0] dbg_wdogCnt;
  wire [7:0]  dbg_sr;

  EngineDatapathProbe dut (
      .clock           (clock),
      .reset           (reset),
      .io_runEn        (io_runEn),
      .io_hit          (io_hit),
      .io_action       (io_action),
      .io_liveKey      (io_liveKey),
      .io_inA          (io_inA),
      .io_inARise      (io_inARise),
      .io_inAFall      (io_inAFall),
      .io_inB          (io_inB),
      .io_inBRise      (io_inBRise),
      .io_inBFall      (io_inBFall),
      .io_evIn         (io_evIn),
      .io_outA_v       (io_outA_v),
      .io_outA_oe      (io_outA_oe),
      .io_outB_v       (io_outB_v),
      .io_outB_oe      (io_outB_oe),
      .io_outC_v       (io_outC_v),
      .io_outC_oe      (io_outC_oe),
      .io_ev0Out       (io_ev0Out),
      .io_ev1Out       (io_ev1Out),
      .io_irqOut       (io_irqOut),
      .io_t0           (io_t0),
      .io_t1           (io_t1),
      .io_nCfg         (io_nCfg),
      .io_auxCfg       (io_auxCfg),
      .io_constCfg     (io_constCfg),
      .io_msbFirst     (io_msbFirst),
      .io_crcPoly      (io_crcPoly),
      .io_crcInitOnes  (io_crcInitOnes),
      .io_crcXorout    (io_crcXorout),
      .io_crcReflect   (io_crcReflect),
      .io_crc32Mode    (io_crc32Mode),
      .io_wdogLimit    (io_wdogLimit),
      .io_clearSticky  (io_clearSticky),
      .io_tsCaptureMode(io_tsCaptureMode),
      .io_srEqMode     (io_srEqMode),
      .io_srEq7Bit     (io_srEq7Bit),
      .io_nrziRxMode   (io_nrziRxMode),
      .io_phaseKeyMode (io_phaseKeyMode),
      .io_timestamp    (io_timestamp),
      .io_hostTxPush   (io_hostTxPush),
      .io_hostTxData   (io_hostTxData),
      .io_hostRxPop    (io_hostRxPop),
      .io_flushTx      (io_flushTx),
      .io_flushRx      (io_flushRx),
      .io_hostRxData   (io_hostRxData),
      .io_txReady      (io_txReady),
      .io_rxValid      (io_rxValid),
      .io_fifoErr      (io_fifoErr),
      .io_wdogFault    (io_wdogFault),
      .io_stateOut     (io_stateOut),
      .dbg_timer       (dbg_timer),
      .dbg_bitcnt      (dbg_bitcnt),
      .dbg_aux         (dbg_aux),
      .dbg_timerZeroReg(dbg_timerZeroReg),
      .dbg_cntZeroReg  (dbg_cntZeroReg),
      .dbg_auxZeroReg  (dbg_auxZeroReg),
      .dbg_wdogCnt     (dbg_wdogCnt),
      .dbg_sr          (dbg_sr)
  );

`ifdef FORMAL
  reg f_past_valid = 1'b0;
  always @(posedge clock) f_past_valid <= 1'b1;

  wire f_wdog_trip = io_runEn && !io_wdogFault && (io_wdogLimit != 16'd0) &&
                     (io_stateOut != 5'd0) && (dbg_wdogCnt >= io_wdogLimit);

  always @(*) begin
    if (!f_past_valid) assume (reset);

    // Unbounded pre-registered zero-flag inductive invariants + liveKey contract
    if (f_past_valid) begin
      assert (dbg_timerZeroReg == (dbg_timer == 16'd0));
      assert (dbg_cntZeroReg   == (dbg_bitcnt == 4'd0));
      assert (dbg_auxZeroReg   == (dbg_aux == 4'd0));
      assert (io_liveKey[11]   == (dbg_timer == 16'd0));
      assert (io_liveKey[12]   == (dbg_bitcnt == 4'd0));
      assert (io_liveKey[17]   == (dbg_aux == 4'd0));
      assert (io_liveKey[4:0]  == io_stateOut);
      assert (io_liveKey[10:5] == {io_inBFall, io_inBRise, io_inB, io_inAFall, io_inARise, io_inA});
      assert (io_liveKey[15]   == (io_msbFirst ? dbg_sr[7] : dbg_sr[0]));
      assert (io_liveKey[19:18] == io_evIn);
      if (io_srEqMode) begin
        assert (io_liveKey[14] == ((dbg_sr[7:1] == io_constCfg[7:1]) &&
                                   (io_srEq7Bit || (dbg_sr[0] == io_constCfg[0]))));
      end
      if (io_phaseKeyMode) begin
        assert (io_liveKey[16] == io_outC_v);
      end
    end
  end

  // Unbounded watchdog & halt safe-idle safety invariants
  always @(posedge clock) begin
    if (f_past_valid && !reset) begin
      if ($past(reset) || !$past(io_runEn) || $past(io_wdogFault) || $past(f_wdog_trip)) begin
        assert (io_stateOut == 5'd0);
        assert (!io_outA_oe && !io_outB_oe && !io_outC_oe);
        assert (!io_outA_v && !io_outB_v && !io_outC_v);
      end
      if (!$past(reset) && $past(f_wdog_trip)) begin
        assert (io_wdogFault);
        assert (io_irqOut);
      end
      if (!$past(reset) && $past(io_clearSticky) && !$past(f_wdog_trip)) begin
        assert (!io_wdogFault);
      end
      if (!$past(reset) && $past(io_flushTx)) begin
        assert (io_txReady && !io_liveKey[13]);
      end
      if (!$past(reset) && $past(io_flushRx)) begin
        assert (!io_rxValid);
      end
    end
  end

  // Reachability covers for zero-flag transitions, 7-bit address match, and watchdog trip
  always @(posedge clock) begin
    cover (f_past_valid && !reset && !$past(reset) &&
           ($past(dbg_timer) == 16'd1) && !$past(dbg_timerZeroReg) &&
           (dbg_timer == 16'd0) && dbg_timerZeroReg);
    cover (f_past_valid && !reset && !$past(reset) &&
           ($past(dbg_aux) == 4'hF) && (dbg_aux == 4'h0) && dbg_auxZeroReg);
    cover (f_past_valid && !reset && io_srEqMode && io_srEq7Bit &&
           (dbg_sr[0] != io_constCfg[0]) && io_liveKey[14]);
    cover (f_past_valid && !reset && io_phaseKeyMode && io_liveKey[16]);
    cover (f_past_valid && !reset && io_wdogFault && io_irqOut && (io_stateOut == 5'd0));
  end
`endif

endmodule

`default_nettype wire
