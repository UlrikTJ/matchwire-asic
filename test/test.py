# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer


@cocotb.test()
async def test_project(dut):
    dut._log.info("Start MatchWire bring-up smoke test")

    # Set the clock period to 20 ns (50 MHz)
    clock = Clock(dut.clk, 20, unit="ns")
    cocotb.start_soon(clock.start())

    # Reset
    dut._log.info("Reset")
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)
    await Timer(1, unit="ns")

    assert dut.uo_out.value == 0
    assert dut.uio_out.value == 0
    assert dut.uio_oe.value == 0

    dut._log.info("Test 2-FF input synchronizer + registered output latency (3 cycles)")

    dut.ui_in.value = 20
    dut.uio_in.value = 30
    await ClockCycles(dut.clk, 3)
    await Timer(1, unit="ns")
    assert dut.uo_out.value == 50
    assert dut.uio_oe.value == 0

    dut.ui_in.value = 100
    dut.uio_in.value = 55
    await ClockCycles(dut.clk, 3)
    await Timer(1, unit="ns")
    assert dut.uo_out.value == 155
    assert dut.uio_oe.value == 0
