// ============================================================================
// C API Bridge: pin-level SPI testbench for `terc16_spi_regs` (CXXRTL model)
// ============================================================================
// IMPORTANT (terminology): this is a cycle-accurate RTL simulation generated
// by Yosys CXXRTL from the synthesised Verilog. It is NOT physical FPGA
// hardware and does not prove board-level timing; it verifies the SPI
// protocol, register map and core behaviour at the RTL pin level.
//
// SPI timing generated here (system-clock cycles): SCK half-period = 8 clk,
// CS setup = 16 clk, CS hold/idle = 16 clk  =>  f_SCK = f_CLK / 16, inside the
// documented limit f_SCK <= f_CLK / 12.
// ============================================================================
#include <cstdint>
#include <cstring>
#include <fstream>
#include <cxxrtl/cxxrtl.h>
#include <cxxrtl/cxxrtl_vcd.h>
#include "terc16_spi_sim.cc"

extern "C" {

struct SpiHandle {
    terc_spi_rtl::p_terc16__spi__regs top;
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
    void ticks(int n) { for (int i = 0; i < n; i++) tick(); }
};

SpiHandle* spi_create(const char* vcd_path) {
    auto* h = new SpiHandle();
    if (vcd_path && vcd_path[0] != '\0') {
        h->top.debug_info(&h->items, nullptr, "terc16_spi_regs ");
        h->vcd.timescale(1, "ns");
        h->vcd.add_without_memories(h->items);
        h->vcd_enabled = true;
    }
    h->top.p_spi__cs__n.set<uint32_t>(1);
    h->top.p_spi__sck.set<uint32_t>(0);
    h->top.p_spi__mosi.set<uint32_t>(0);
    h->top.p_rst.set<uint32_t>(1);
    h->ticks(8);
    h->top.p_rst.set<uint32_t>(0);
    h->ticks(4);
    return h;
}

void spi_save_vcd(SpiHandle* h, const char* vcd_path) {
    if (h && h->vcd_enabled && vcd_path) {
        std::ofstream ofs(vcd_path);
        ofs << h->vcd.buffer;
    }
}

void spi_destroy(SpiHandle* h) { delete h; }

void spi_idle(SpiHandle* h, uint32_t cycles) {
    h->top.p_spi__cs__n.set<uint32_t>(1);
    h->top.p_spi__sck.set<uint32_t>(0);
    h->ticks((int)cycles);
}

void spi_set_rst(SpiHandle* h, uint32_t level) {
    h->top.p_rst.set<uint32_t>(level ? 1 : 0);
    h->ticks(2);
}

// One full SPI transaction. tx/rx buffers have equal length; returns length.
uint32_t spi_xfer(SpiHandle* h, const uint8_t* tx, uint8_t* rx, uint32_t len) {
    h->top.p_spi__cs__n.set<uint32_t>(1);
    h->top.p_spi__sck.set<uint32_t>(0);
    h->ticks(16);
    h->top.p_spi__cs__n.set<uint32_t>(0);
    h->ticks(16); // CS setup: slave loads STATUS byte onto MISO
    for (uint32_t i = 0; i < len; i++) {
        uint8_t in = 0;
        for (int bit = 7; bit >= 0; bit--) {
            h->top.p_spi__mosi.set<uint32_t>((tx[i] >> bit) & 1u);
            h->top.p_spi__sck.set<uint32_t>(0);
            h->ticks(8); // SCK low phase; MISO bit is stable now (mode 0)
            in = (uint8_t)((in << 1) | (h->top.p_spi__miso.get<uint32_t>() & 1u));
            h->top.p_spi__sck.set<uint32_t>(1);
            h->ticks(8); // SCK high phase; slave samples MOSI / advances MISO
        }
        rx[i] = in;
    }
    h->top.p_spi__sck.set<uint32_t>(0);
    h->ticks(8);
    h->top.p_spi__cs__n.set<uint32_t>(1);
    h->ticks(16);
    return len;
}

// Send only nbits of a byte then raise CS: exercises ERR_FRAMING detection.
void spi_send_partial(SpiHandle* h, uint8_t byte, uint32_t nbits) {
    h->top.p_spi__cs__n.set<uint32_t>(1);
    h->top.p_spi__sck.set<uint32_t>(0);
    h->ticks(16);
    h->top.p_spi__cs__n.set<uint32_t>(0);
    h->ticks(16);
    for (int bit = 7; bit >= 0 && (uint32_t)(7 - bit) < nbits; bit--) {
        h->top.p_spi__mosi.set<uint32_t>((byte >> bit) & 1u);
        h->top.p_spi__sck.set<uint32_t>(0);
        h->ticks(8);
        h->top.p_spi__sck.set<uint32_t>(1);
        h->ticks(8);
    }
    h->top.p_spi__sck.set<uint32_t>(0);
    h->ticks(8);
    h->top.p_spi__cs__n.set<uint32_t>(1);
    h->ticks(16);
}

uint32_t spi_get_busy(SpiHandle* h)        { return h->top.p_busy__o.get<uint32_t>(); }
uint32_t spi_get_fixed_point(SpiHandle* h) { return h->top.p_fixed__point__o.get<uint32_t>(); }
uint32_t spi_get_any_contra(SpiHandle* h)  { return h->top.p_any__contra__o.get<uint32_t>(); }

} // extern "C"
