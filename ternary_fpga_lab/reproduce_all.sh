#!/usr/bin/env bash
set -euo pipefail

# Full reproduction: (1) SPI v2.0 FPGA build + pin-level RTL test,
# (2) core CXXRTL model, (3) Transformer benchmark, (4) trajectory study.
# NOTE: every "hardware" execution here is Yosys CXXRTL RTL simulation
# unless you flash results/terc16_icebreaker.bin to a real iCEBreaker.
VENV="${VENV:-/tmp/exp_venv}"
if [ ! -d "$VENV" ]; then
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --upgrade pip
    "$VENV/bin/pip" install yowasp-yosys yowasp-nextpnr-ice40 numpy torch matplotlib
fi
export VENV

mkdir -p build_hw

echo "[1/8] FPGA SPI v2.0: synthesis + PnR + bitstream + CXXRTL pin-level tests..."
bash ternary_fpga_lab/hw/build_and_test.sh

echo "[2/8] Core-only CXXRTL model for the Python benchmark driver..."
"$VENV/bin/yowasp-yosys" -q -p "
    read_verilog ternary_fpga_lab/rtl/terc16_bram_core.v
    hierarchy -top terc16_bram_core
    proc; opt; memory; opt; flatten; opt
    write_cxxrtl -namespace terc_bram_rtl -header build_hw/terc16_bram_sim.cc
"
CXXRTL_INC=$("$VENV/bin/python3" -c "import yowasp_yosys, pathlib; print(pathlib.Path(yowasp_yosys.__file__).parent / 'share/include/backends/cxxrtl/runtime')")
g++ -O1 -shared -fPIC -std=c++17 -I"$CXXRTL_INC" -Ibuild_hw \
    ternary_fpga_lab/sim/terc16_bridge.cpp -o build_hw/libterc16_bram.so

echo "[3/8] 400-task Neural Transformer vs Belnap FPGA benchmark (CXXRTL)... "
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_benchmark.py

echo "[4/8] 100-episode closed-loop trajectory experiment + plots..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_trajectory_and_plots.py

echo "[5/8] TERC controller tests (policy + tracker vs RTL + Qwen3 structure)..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_terc_controller.py

echo "[6/8] TERC depth-router experiment (mini Transformer; Qwen3 weights unavailable here)..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_terc_router_experiment.py

echo "[7/8] Same-text / changing-state paired experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_state_change_experiment.py

echo "[8/16] Evidence ingestion tests + experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_evidence_ingestion.py
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_evidence_ingestion.py

echo "[9/16] Extractor-invariance experiment (4 extractors x 4 phrasing styles)..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_extractor_invariance.py

echo "[10/16] TriChannel consistency tests + experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_trichannel.py
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_trichannel_experiment.py

echo "[11/16] Provenance graph tests + degraded-independence experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_provenance.py
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_provenance_experiment.py

echo "[12/16] Physical common-cause experiment (shared power supply failure)..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_physical_common_cause.py

echo "[13/16] Common-cause fault matrix F1-F7 (typed provenance)..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_common_cause_matrix.py

echo "[14/16] Provenance audit tests + reconciliation experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_provenance_audit.py
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_provenance_audit.py

echo "[15/16] Decision revalidation tests + experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_revalidation.py
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_decision_revalidation.py

echo "[16/16] Decision replay tests (P1-P6) + experiment..."
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/sim/test_decision_replay.py
PYTHONPATH=. "$VENV/bin/python3" -u ternary_fpga_lab/experiments/run_decision_replay.py
