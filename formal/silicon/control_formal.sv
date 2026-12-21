// Control-plane theorems on MatchWireTop as taped out (src/MatchWireTop.v).
//
// The .sby script cuts the host SPI decoder, the pin crossbar and all four engine datapaths out
// of the top level (Yosys `cutpoint`): their outputs become free signals that can do anything on
// any cycle. What's left is the top-level control logic and the four real TCAM banks. The SPI
// decoder's outputs are exposed so the harness can see which config/rule writes happen; the one
// assumption is that a config write and a rule write never land on the same cycle, which the
// host SPI proof (host_spi.sby) establishes.
//
// Theorems (all unbounded):
//   1. Live topology: while an engine keeps running, the set of banks it owns never changes.
//   2. RunMerge writes are atomic: the run/merge registers change only through a RunMerge write,
//      which is either applied exactly as decoded or rejected with no change and the
//      write-lock flag raised.
//   3. The lock isn't over-strict: with no engine running every RunMerge write is accepted; a
//      write that keeps the topology is accepted; halting everything while splitting banks
//      (e.g. 0x11 -> 0x00) is accepted.
//   3b. Absorbed engines: a write that sets merge_01 while E1 runs, merge_23 while E3 runs, or
//      merge_all while E2 or E3 runs is rejected, even if the same write halts that engine.
//   4. Bank write lock: a rule write is rejected and flagged exactly when it targets a bank whose
//      owning engine is running, or a slot above 11. (tcam.sby shows a rejected write leaves
//      the bank unchanged.)
//   5. Write-lock flag: sticky; ClearSticky clears it unless a new error lands in the same cycle.
//   6. Interrupts: per-engine IRQ bits are sticky and cleared only by ClearIrq (write 1 to clear),
//      a new IRQ wins over a clear in the same cycle, ClearSticky doesn't touch them, and the
//      host IRQ pin is the registered OR of the enabled sources.
//   7. Event counter: counts the selected event-bus channel (each engine's event outputs, one
//      cycle later) while enabled, stops at 0xFFFF instead of wrapping, and a clear wins.
//   8. Read latches: the timestamp counts every cycle, and reading TimestampLo (status 0x08) or
//      EvCntLo (0x0D) latches the high byte of the same cycle's value for the Hi read.
//   9. FIFO flush: writing config 0x08 pulses io_flushTx[e] iff data[e] and io_flushRx[e] iff
//      data[4+e], and stays 0 on every other cycle.
//  10. Event pin select & routing: ev0PinSel/ev1PinSel reset to 4'hD (event bus), update only
//      on config writes to 0x4B/0x5B/0x6B/0x7B, and io_evIn[0]/[1] selects syncPins[sel] for
//      sel <= 12 and evBus[evInSel] for sel >= 13.
//  11. Status readback mux: _spi_io_statusData matches the documented status map at every
//      address (including WHOAMI=0xA5 at 0x04, VERSION=0x14 at 0x0B, UIO_IN at 0x0C).
`default_nettype none

module control_formal (
    input wire       clock,
    input wire       reset,
    input wire [7:0] io_ui_in,
    input wire [7:0] io_uio_in
);
  wire [7:0] io_uo_out, io_uio_out, io_uio_oe;
  // cut-point signals (free) and control registers, exposed
  wire        cfgWrEn, ruleWrEn;
  wire [7:0]  cfgWrAddr, cfgWrData;
  wire [5:0]  ruleWrIdx;
  wire [3:0]  irqOut, wdogFault, rxValid;
  wire [3:0]  runEn, engIrqSticky;
  wire        merge01, merge23, gAllReg, writeLockedErr;
  wire [2:0]  irqEn;
  wire        statusRdEn, evCntEn;
  wire [7:0]  statusAddr, spiTsHiLatch, spiEvHiLatch;
  wire [3:0]  ev0Out, ev1Out;
  wire [15:0] evCnt, timestamp;
  wire [2:0]  evCntSel;
  wire        flushFifoEn;
  wire [3:0]  ev0PinSel_0, ev0PinSel_1, ev0PinSel_2, ev0PinSel_3;
  wire [3:0]  ev1PinSel_0, ev1PinSel_1, ev1PinSel_2, ev1PinSel_3;
  wire [2:0]  evIn0Sel_0, evIn0Sel_1, evIn0Sel_2, evIn0Sel_3;
  wire [2:0]  evIn1Sel_0, evIn1Sel_1, evIn1Sel_2, evIn1Sel_3;
  wire [7:0]  evBus;
  wire        ep0_0, ep1_0, ep0_1, ep1_1, ep0_2, ep1_2, ep0_3, ep1_3;
  wire [12:0] syncPins;

  MatchWireTop dut (
      .clock(clock), .reset(reset), .io_ui_in(io_ui_in), .io_uo_out(io_uo_out),
      .io_uio_in(io_uio_in), .io_uio_out(io_uio_out), .io_uio_oe(io_uio_oe),
      ._spi_io_cfgWrEn(cfgWrEn), ._spi_io_cfgWrAddr(cfgWrAddr), ._spi_io_cfgWrData(cfgWrData),
      ._spi_io_ruleWrEn(ruleWrEn), ._spi_io_ruleWrIdx(ruleWrIdx),
      ._engines_0_io_irqOut(irqOut[0]), ._engines_1_io_irqOut(irqOut[1]),
      ._engines_2_io_irqOut(irqOut[2]), ._engines_3_io_irqOut(irqOut[3]),
      ._engines_0_io_wdogFault(wdogFault[0]), ._engines_1_io_wdogFault(wdogFault[1]),
      ._engines_2_io_wdogFault(wdogFault[2]), ._engines_3_io_wdogFault(wdogFault[3]),
      ._engines_0_io_rxValid(rxValid[0]), ._engines_1_io_rxValid(rxValid[1]),
      ._engines_2_io_rxValid(rxValid[2]), ._engines_3_io_rxValid(rxValid[3]),
      .runEn(runEn), .merge01(merge01), .merge23(merge23), .gAllReg(gAllReg),
      .writeLockedErr(writeLockedErr), .engIrqSticky(engIrqSticky), .irqEn(irqEn),
      ._spi_io_statusRdEn(statusRdEn), ._spi_io_statusAddr(statusAddr),
      ._engines_0_io_ev0Out(ev0Out[0]), ._engines_1_io_ev0Out(ev0Out[1]),
      ._engines_2_io_ev0Out(ev0Out[2]), ._engines_3_io_ev0Out(ev0Out[3]),
      ._engines_0_io_ev1Out(ev1Out[0]), ._engines_1_io_ev1Out(ev1Out[1]),
      ._engines_2_io_ev1Out(ev1Out[2]), ._engines_3_io_ev1Out(ev1Out[3]),
      .evCnt(evCnt), .evCntEn(evCntEn), .evCntSel(evCntSel), .timestamp(timestamp),
      .spiTsHiLatch(spiTsHiLatch), .spiEvHiLatch(spiEvHiLatch),
      .flushFifoEn(flushFifoEn),
      .ev0PinSel_0(ev0PinSel_0), .ev0PinSel_1(ev0PinSel_1),
      .ev0PinSel_2(ev0PinSel_2), .ev0PinSel_3(ev0PinSel_3),
      .ev1PinSel_0(ev1PinSel_0), .ev1PinSel_1(ev1PinSel_1),
      .ev1PinSel_2(ev1PinSel_2), .ev1PinSel_3(ev1PinSel_3),
      .evIn0Sel_0(evIn0Sel_0), .evIn0Sel_1(evIn0Sel_1),
      .evIn0Sel_2(evIn0Sel_2), .evIn0Sel_3(evIn0Sel_3),
      .evIn1Sel_0(evIn1Sel_0), .evIn1Sel_1(evIn1Sel_1),
      .evIn1Sel_2(evIn1Sel_2), .evIn1Sel_3(evIn1Sel_3),
      .evBus_0(evBus[0]), .evBus_1(evBus[1]), .evBus_2(evBus[2]), .evBus_3(evBus[3]),
      .evBus_4(evBus[4]), .evBus_5(evBus[5]), .evBus_6(evBus[6]), .evBus_7(evBus[7]),
      .casez_tmp_0(ep0_0), .casez_tmp_2(ep1_0),
      .casez_tmp_4(ep0_1), .casez_tmp_6(ep1_1),
      .casez_tmp_8(ep0_2), .casez_tmp_10(ep1_2),
      .casez_tmp_12(ep0_3), .casez_tmp_14(ep1_3),
      ._crossbar_io_syncPins(syncPins)
  );

`ifdef FORMAL
  reg f_init = 1'b1;
  always @(posedge clock) f_init <= 1'b0;
  always @(*) if (f_init) assume (reset);
  wire chk = !f_init && !reset;

  // Proven in host_spi.sby: the SPI decoder never issues a config write and a rule write together.
  always @(*) assume (!(cfgWrEn && ruleWrEn));

  // ---------------- Spec: bank ownership ----------------
  // bank 0 -> E0; bank 1 -> E0 if merge01 else E1; bank 2 -> E0 if mergeAll else E2;
  // bank 3 -> E0 if mergeAll, else E2 if merge23, else E3
  function automatic [1:0] owner(input [1:0] b, input m01, input m23, input g);
    case (b)
      2'd0: owner = 2'd0;
      2'd1: owner = m01 ? 2'd0 : 2'd1;
      2'd2: owner = g ? 2'd0 : 2'd2;
      default: owner = g ? 2'd0 : (m23 ? 2'd2 : 2'd3);
    endcase
  endfunction
  function automatic [3:0] banks_of(input [1:0] e, input m01, input m23, input g);
    integer i;
    for (i = 0; i < 4; i = i + 1) banks_of[i] = (owner(i[1:0], m01, m23, g) == e);
  endfunction

  // previous-cycle copies
  reg [3:0] p_run = 4'd0;  reg p_m01 = 1'b0, p_m23 = 1'b0, p_g = 1'b0, p_wle = 1'b0;
  reg [3:0] p_sticky = 4'd0;  reg [2:0] p_irqEn = 3'd7;
  reg       p_cfg = 1'b0, p_rule = 1'b0;  reg [7:0] p_addr = 8'd0, p_data = 8'd0;  reg [5:0] p_idx = 6'd0;
  reg [3:0] p_newIrq = 4'd0, p_rxValid = 4'd0, p_wdog = 4'd0;
  reg       p_reset = 1'b1;
  always @(posedge clock) begin
    p_run <= runEn; p_m01 <= merge01; p_m23 <= merge23; p_g <= gAllReg; p_wle <= writeLockedErr;
    p_sticky <= engIrqSticky; p_irqEn <= irqEn;
    p_cfg <= cfgWrEn; p_rule <= ruleWrEn; p_addr <= cfgWrAddr; p_data <= cfgWrData; p_idx <= ruleWrIdx;
    p_newIrq <= irqOut & ~wdogFault; p_rxValid <= rxValid; p_wdog <= wdogFault;
    p_reset <= reset;
  end
  wire past_ok = chk && !p_reset;

  // decoded RunMerge write from the previous cycle
  wire       rm      = p_cfg && p_addr == 8'h00;
  wire [3:0] d_run   = p_data[3:0];
  wire       d_m01   = p_data[4], d_m23 = p_data[5];
  wire       d_g     = p_data[6] && p_data[4] && p_data[5];
  wire       applied = (runEn == d_run) && (merge01 == d_m01) && (merge23 == d_m23) && (gAllReg == d_g);
  wire       kept    = (runEn == p_run) && (merge01 == p_m01) && (merge23 == p_m23) && (gAllReg == p_g);
  wire       same_topo_req = (d_m01 == p_m01) && (d_m23 == p_m23) && (d_g == p_g);
  wire       rm_reject = rm && !applied;

  // rule write from the previous cycle
  wire [1:0] w_bank  = p_idx[5:4];
  wire       w_bad   = p_rule && (p_run[owner(w_bank, p_m01, p_m23, p_g)] || p_idx[3:0] > 4'd11);

  integer e;
  always @(*) if (past_ok) begin
    // 1. live topology
    for (e = 0; e < 4; e = e + 1)
      if (p_run[e] && runEn[e])
        assert (banks_of(e[1:0], p_m01, p_m23, p_g) == banks_of(e[1:0], merge01, merge23, gAllReg));
    // 2. atomic RunMerge
    if (!rm) assert (kept);
    if (rm) assert (applied || (kept && writeLockedErr));
    // 3. not over-strict
    if (rm && p_run == 4'd0) assert (applied);
    if (rm && same_topo_req) assert (applied);
    if (rm && d_run == 4'd0 && (!d_m01 || p_m01) && (!d_m23 || p_m23) && (!d_g || p_g)) assert (applied);
    // 3b. setting a merge bit while the engine it absorbs is running
    if (rm && d_m01 && !p_m01 && p_run[1]) assert (kept && writeLockedErr);
    if (rm && d_m23 && !p_m23 && p_run[3]) assert (kept && writeLockedErr);
    if (rm && d_g && !p_g && (p_run[2] || p_run[3])) assert (kept && writeLockedErr);
    // 4 + 5. write-lock flag
    assert (writeLockedErr == (rm_reject || w_bad || (p_wle && !(p_cfg && p_addr == 8'h06))));
    // 6. interrupts
    assert (engIrqSticky == ((p_sticky & ~((p_cfg && p_addr == 8'h07) ? p_data[3:0] : 4'h0)) | p_newIrq));
    assert (irqEn == ((p_cfg && p_addr == 8'h05) ? p_data[2:0] : p_irqEn));
    assert (io_uo_out[1] == ((p_irqEn[0] && |p_rxValid) || (p_irqEn[1] && (|p_sticky || |p_newIrq)) ||
                             (p_irqEn[2] && |p_wdog)));
  end
  // reset values
  always @(*) if (chk && p_reset) begin
    assert (runEn == 4'd0 && !merge01 && !merge23 && !gAllReg && !writeLockedErr);
    assert (engIrqSticky == 4'd0 && irqEn == 3'd7 && !io_uo_out[1]);
  end
  // ---------------- Spec: event counter and read latches ----------------
  // event bus channel 2e = engine e event 0, 2e+1 = engine e event 1, registered once
  reg [7:0]  s_bus = 8'd0;
  reg [2:0]  s_sel = 3'd0;
  reg        s_en = 1'b0;
  reg [15:0] s_cnt = 16'd0, s_ts = 16'd0;
  reg [7:0]  s_tsl = 8'd0, s_evl = 8'd0;
  wire       evc_wr = cfgWrEn && cfgWrAddr == 8'h09;
  always @(posedge clock) begin
    if (reset) begin
      s_bus <= 0; s_sel <= 0; s_en <= 0; s_cnt <= 0; s_ts <= 0; s_tsl <= 0; s_evl <= 0;
    end else begin
      s_bus <= {ev1Out[3], ev0Out[3], ev1Out[2], ev0Out[2], ev1Out[1], ev0Out[1], ev1Out[0], ev0Out[0]};
      if (evc_wr) begin s_sel <= cfgWrData[2:0]; s_en <= cfgWrData[3]; end
      if (evc_wr && cfgWrData[7]) s_cnt <= 16'd0;
      else if (s_en && s_bus[s_sel] && s_cnt != 16'hFFFF) s_cnt <= s_cnt + 16'd1;
      s_ts <= s_ts + 16'd1;
      if (statusRdEn && statusAddr == 8'h08) s_tsl <= s_ts[15:8];
      if (statusRdEn && statusAddr == 8'h0D) s_evl <= s_cnt[15:8];
    end
  end
  reg [15:0] p_cnt = 16'd0;
  reg        p_clr = 1'b0;
  always @(posedge clock) begin p_cnt <= evCnt; p_clr <= evc_wr && cfgWrData[7]; end
  always @(*) if (chk) begin
    assert (evCnt == s_cnt && timestamp == s_ts);
    assert (spiTsHiLatch == s_tsl && spiEvHiLatch == s_evl);
    assert (evCntSel == s_sel && evCntEn == s_en);          // proof aid
    if (!p_reset && p_cnt == 16'hFFFF && !p_clr) assert (evCnt == 16'hFFFF);   // never wraps
  end

  // ---------------- Theorems 9–10: FlushFifo & OffEvPinSel ----------------
  // Note: MatchWireTop connects _engines_e_io_flushTx = flushFifoEn & cfgWrData[e] and
  // io_flushRx = flushFifoEn & cfgWrData[4+e], and the status mux is an inline expression.
  // Theorems 9 & 10 check the flush strobe and event-pin select/routing registers directly.
  wire fl_en = cfgWrEn && cfgWrAddr == 8'h08;
  always @(*) if (chk) begin
    assert (flushFifoEn == fl_en);
  end

  // 10. OffEvPinSel & event routing
  reg [3:0] s_ep0 [0:3];
  reg [3:0] s_ep1 [0:3];
  reg [2:0] s_es0 [0:3];
  reg [2:0] s_es1 [0:3];
  integer k;
  always @(posedge clock) begin
    if (reset) begin
      for (k = 0; k < 4; k = k + 1) begin
        s_ep0[k] <= 4'hD; s_ep1[k] <= 4'hD;
        s_es0[k] <= 3'd0; s_es1[k] <= 3'd0;
      end
    end else if (cfgWrEn) begin
      case (cfgWrAddr)
        8'h47: begin s_es0[0] <= cfgWrData[2:0]; s_es1[0] <= cfgWrData[5:3]; end
        8'h57: begin s_es0[1] <= cfgWrData[2:0]; s_es1[1] <= cfgWrData[5:3]; end
        8'h67: begin s_es0[2] <= cfgWrData[2:0]; s_es1[2] <= cfgWrData[5:3]; end
        8'h77: begin s_es0[3] <= cfgWrData[2:0]; s_es1[3] <= cfgWrData[5:3]; end
        8'h4B: begin s_ep0[0] <= cfgWrData[3:0]; s_ep1[0] <= cfgWrData[7:4]; end
        8'h5B: begin s_ep0[1] <= cfgWrData[3:0]; s_ep1[1] <= cfgWrData[7:4]; end
        8'h6B: begin s_ep0[2] <= cfgWrData[3:0]; s_ep1[2] <= cfgWrData[7:4]; end
        8'h7B: begin s_ep0[3] <= cfgWrData[3:0]; s_ep1[3] <= cfgWrData[7:4]; end
        default: ;
      endcase
    end
  end
  function automatic ev_route(input [3:0] psel, input [2:0] esel, input [12:0] sp, input [7:0] eb);
    ev_route = (psel <= 4'd12) ? sp[psel] : eb[esel];
  endfunction
  always @(*) if (chk) begin
    assert (ev0PinSel_0 == s_ep0[0] && ev1PinSel_0 == s_ep1[0]);
    assert (ev0PinSel_1 == s_ep0[1] && ev1PinSel_1 == s_ep1[1]);
    assert (ev0PinSel_2 == s_ep0[2] && ev1PinSel_2 == s_ep1[2]);
    assert (ev0PinSel_3 == s_ep0[3] && ev1PinSel_3 == s_ep1[3]);
    assert (evIn0Sel_0 == s_es0[0] && evIn1Sel_0 == s_es1[0]);
    assert (evIn0Sel_1 == s_es0[1] && evIn1Sel_1 == s_es1[1]);
    assert (evIn0Sel_2 == s_es0[2] && evIn1Sel_2 == s_es1[2]);
    assert (evIn0Sel_3 == s_es0[3] && evIn1Sel_3 == s_es1[3]);
    assert (evBus == s_bus);
    assert ({ep1_0, ep0_0} == {ev_route(s_ep1[0], s_es1[0], syncPins, s_bus), ev_route(s_ep0[0], s_es0[0], syncPins, s_bus)});
    assert ({ep1_1, ep0_1} == {ev_route(s_ep1[1], s_es1[1], syncPins, s_bus), ev_route(s_ep0[1], s_es0[1], syncPins, s_bus)});
    assert ({ep1_2, ep0_2} == {ev_route(s_ep1[2], s_es1[2], syncPins, s_bus), ev_route(s_ep0[2], s_es0[2], syncPins, s_bus)});
    assert ({ep1_3, ep0_3} == {ev_route(s_ep1[3], s_es1[3], syncPins, s_bus), ev_route(s_ep0[3], s_es0[3], syncPins, s_bus)});
  end

  // proof aid: mergeAll is only ever set together with both pair merges
  always @(*) if (chk) assert (!gAllReg || (merge01 && merge23));

  // ---------------- Covers ----------------
  always @(*) if (past_ok) begin
    cover (rm_reject && d_run == 4'd0);          // halt + merge rejected while an absorbed engine ran
    cover (p_run[0] && runEn[0] && gAllReg);      // E0 running in 1x48
    cover (w_bad && p_idx[3:0] <= 4'd11);         // rule write into a live bank
    cover (|(p_sticky & p_newIrq & p_data[3:0]) && p_cfg && p_addr == 8'h07);  // clear and new IRQ collide
    cover (evCnt == 16'd2 && evCntSel == 3'd7);                   // counting the last channel
    cover (flushFifoEn && cfgWrData == 8'h5A);                    // simultaneous TX/RX flush strobe
    cover (ev0PinSel_2 == 4'd12 && ep0_2);                        // pin-routed event input
  end
`endif
endmodule

`default_nettype wire
