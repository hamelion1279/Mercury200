// ============================================================================
// C API Bridge to Cycle-Accurate CXXRTL Synthesized FPGA Core (TERC-16-BRAM)
// Compiled from ternary_fpga_lab/rtl/terc16_bram_core.v via Yosys CXXRTL
// ============================================================================
#include <cstdint>
#include <fstream>
#include <cxxrtl/cxxrtl.h>
#include <cxxrtl/cxxrtl_vcd.h>
#include "terc16_bram_sim.cc"

extern "C" {

struct BramCoreHandle {
    terc_bram_rtl::p_terc16__bram__core top;
    cxxrtl::debug_items items;
    cxxrtl::vcd_writer vcd;
    bool vcd_enabled = false;
    uint64_t sim_time = 0;

    void tick() {
        top.p_clk.set<uint32_t>(0);
        top.step();
        if (vcd_enabled) vcd.sample(sim_time++);
        top.p_clk.set<uint32_t>(1);
        top.step();
        if (vcd_enabled) vcd.sample(sim_time++);
    }
};

BramCoreHandle* bram_create(const char* vcd_path) {
    auto* h = new BramCoreHandle();
    if (vcd_path && vcd_path[0] != '\0') {
        h->top.debug_info(&h->items, nullptr, "terc16_bram_core ");
        h->vcd.timescale(1, "ns");
        h->vcd.add_without_memories(h->items);
        h->vcd_enabled = true;
    }
    h->top.p_rst.set<uint32_t>(1);
    h->top.p_cmd.set<uint32_t>(0);
    h->tick();
    h->top.p_rst.set<uint32_t>(0);
    int guard = 0;
    while (h->top.p_busy.get<uint32_t>() && guard++ < 200) {
        h->tick();
    }
    return h;
}

void bram_save_vcd(BramCoreHandle* h, const char* vcd_path) {
    if (h && h->vcd_enabled && vcd_path) {
        std::ofstream ofs(vcd_path);
        ofs << h->vcd.buffer;
    }
}

void bram_destroy(BramCoreHandle* h) { delete h; }

void bram_clear_all(BramCoreHandle* h) {
    h->top.p_cmd.set<uint32_t>(1);
    h->tick();
    h->top.p_cmd.set<uint32_t>(0);
    int guard = 0;
    while (h->top.p_busy.get<uint32_t>() && guard++ < 200) h->tick();
}

void bram_clear_facts(BramCoreHandle* h) {
    h->top.p_cmd.set<uint32_t>(5);
    h->tick();
    h->top.p_cmd.set<uint32_t>(0);
    h->tick();
}

void bram_load_rule(BramCoreHandle* h, uint32_t rule_idx, uint32_t rule_word) {
    h->top.p_cmd.set<uint32_t>(3);
    h->top.p_rule__idx.set<uint32_t>(rule_idx & 0x3F);
    h->top.p_rule__word.set<uint32_t>(rule_word & 0x3FFFF);
    h->tick();
    h->top.p_cmd.set<uint32_t>(0);
}

void bram_assert_evidence(BramCoreHandle* h, uint32_t node_idx, uint32_t obs_val) {
    h->top.p_cmd.set<uint32_t>(2);
    h->top.p_node__idx.set<uint32_t>(node_idx & 0xF);
    h->top.p_obs__val.set<uint32_t>(obs_val & 0x3);
    h->tick();
    h->top.p_cmd.set<uint32_t>(0);
}

uint32_t bram_run_to_fixpoint(BramCoreHandle* h) {
    h->top.p_cmd.set<uint32_t>(4);
    h->tick();
    h->top.p_cmd.set<uint32_t>(0);
    uint32_t ticks = 0;
    while (h->top.p_busy.get<uint32_t>() && ticks < 4096) {
        h->tick();
        ticks++;
    }
    return h->top.p_hw__clk__cycles.get<uint32_t>();
}

uint32_t bram_get_flat_states(BramCoreHandle* h) { return h->top.p_flat__states.get<uint32_t>(); }
uint32_t bram_get_contradiction_mask(BramCoreHandle* h) { return h->top.p_contradiction__mask.get<uint32_t>(); }
uint32_t bram_get_unknown_mask(BramCoreHandle* h) { return h->top.p_unknown__mask.get<uint32_t>(); }
uint32_t bram_get_any_contradiction(BramCoreHandle* h) { return h->top.p_any__contradiction.get<uint32_t>(); }
uint32_t bram_get_sweep_passes(BramCoreHandle* h) { return h->top.p_sweep__passes.get<uint32_t>(); }

} // extern "C"
