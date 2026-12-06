#!/usr/bin/env bash
# ============================================================================
# TERC-16 v2.0: synthesis + PnR + bitstream + CXXRTL pin-level SPI test
# Target reference board: iCEBreaker (Lattice iCE40UP5K-SG48, 12 MHz clock)
# NOTE: CXXRTL below is cycle-accurate RTL simulation, not physical hardware.
# ============================================================================
set -euo pipefail
cd "$(dirname "$0")/../.."

VENV="${VENV:-/tmp/exp_venv}"
FREQ_MHZ="${FREQ_MHZ:-12}"
PCF="${PCF:-ternary_fpga_lab/constraints/icebreaker.pcf}"
mkdir -p build_hw ternary_fpga_lab/results

echo "[1/4] Synthesis (Yosys synth_ice40, top=terc16_ice40_top)..."
"$VENV/bin/yowasp-yosys" -q -p "
    read_verilog ternary_fpga_lab/rtl/terc16_bram_core.v ternary_fpga_lab/rtl/terc16_spi.v ternary_fpga_lab/rtl/terc16_ice40_top.v
    synth_ice40 -top terc16_ice40_top -json build_hw/terc16_spi_ice40.json
"

echo "[2/4] Place-and-route (nextpnr-ice40, constraint ${FREQ_MHZ} MHz, PCF=${PCF})..."
"$VENV/bin/yowasp-nextpnr-ice40" --up5k --package sg48 \
    --json build_hw/terc16_spi_ice40.json --pcf "$PCF" \
    --asc build_hw/terc16_spi_ice40.asc --freq "$FREQ_MHZ" \
    2>&1 | tee ternary_fpga_lab/results/pnr_icebreaker_spi.log
"$VENV/bin/yowasp-icepack" build_hw/terc16_spi_ice40.asc \
    ternary_fpga_lab/results/terc16_icebreaker.bin
echo "      Bitstream: ternary_fpga_lab/results/terc16_icebreaker.bin"

echo "[3/4] CXXRTL pin-level model of terc16_spi_regs..."
"$VENV/bin/yowasp-yosys" -q -p "
    read_verilog ternary_fpga_lab/rtl/terc16_bram_core.v ternary_fpga_lab/rtl/terc16_spi.v
    hierarchy -top terc16_spi_regs
    proc; opt; memory; opt; flatten; opt
    write_cxxrtl -namespace terc_spi_rtl -header build_hw/terc16_spi_sim.cc
"
CXXRTL_INC=$("$VENV/bin/python3" -c "import yowasp_yosys, pathlib; print(pathlib.Path(yowasp_yosys.__file__).parent / 'share/include/backends/cxxrtl/runtime')")
g++ -O1 -shared -fPIC -std=c++17 -I"$CXXRTL_INC" -Ibuild_hw \
    ternary_fpga_lab/sim/terc16_spi_bridge.cpp -o build_hw/libterc16_spi.so

echo "[4/4] Pin-level SPI test (CXXRTL simulation)..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_spi_link.py
echo "Done."
