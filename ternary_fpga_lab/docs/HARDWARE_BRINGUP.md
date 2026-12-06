# Hardware Bring-Up: TERC-16 v2.0 on iCEBreaker (iCE40UP5K-SG48)

Step-by-step for the first physical board test. **Nothing in this checklist
was executed on a real board in the development sandbox** — it is the planned
procedure, and every "expected" value below comes from the RTL simulation
(`sim/test_spi_link.py`, 27/27 checks) and the nextpnr timing report.

> Corrections vs. the previous stage report: the reference SG48 board is the
> **iCEBreaker** (12 MHz oscillator). The **Fomu is an UWG30 (WLCSP) USB
> board, not SG48**, has no PMOD header, and this `.pcf`/`.bin` does **not**
> apply to it. Frequencies from nextpnr are estimates, not measurements.

## 0. Safety / electrical

- All SPI signals are **3.3 V LVCMOS**. Never connect 5 V logic.
- Host and board **must share GND**. Power the iCEBreaker from its USB port;
  do **not** connect the PMOD VCC pin (pin 6) to the Pi's 3.3 V rail.
- User SPI here is unrelated to the board's configuration-flash SPI pins —
  never wire the host SPI to flash pins.
- Pressing the iCEBreaker user button **resets the design** (`rst_n`) during
  these tests. Don't touch it mid-transaction.

## 1. Build or take the bitstream

Prebuilt (IceBreaker pins only): `results/terc16_icebreaker.bin` (104,090 B).
Rebuild: `bash ternary_fpga_lab/hw/build_and_test.sh`
(Yosys → nextpnr `--freq 12` with `constraints/icebreaker.pcf` → icepack).

Expected synthesis outcome (nextpnr estimate, constraint 12 MHz):
1,227 / 5,280 LC (23%), 2 / 30 BRAM, 8 / 39 IO, estimated Fmax ≈ 17.3 MHz.
Full log: `results/pnr_icebreaker_spi.log`.

For any other SG48 board: start from
`constraints/generic_sg48_template.pcf`, fill pins **from that board's
schematic**, rebuild. Do not flash a bitstream with guessed pins.

## 2. Program the board

```bash
iceprog ternary_fpga_lab/results/terc16_icebreaker.bin
```

Expected idle state after configuration: green user LED = `FIXED_POINT`
(active-low on iCEBreaker, so lit), red user LED = `ANY_CONTRADICTION` (off).
If both are off, suspect clock/reset pinning before suspecting SPI.

## 3. Wire Raspberry Pi SPI0 ↔ iCEBreaker PMOD1A

PMOD1A top row (check the "pin 1" silkscreen marker on your board revision;
FPGA package pins from IceStorm `icebreaker.pcf`: PMOD1A.1–4 = pins 4, 2, 47, 45):

| iCEBreaker PMOD1A | FPGA pin | Signal | Raspberry Pi |
|---|---:|---|---|
| Pin 1 | 4 | `spi_cs_n` | CE0 / GPIO8, header pin 24 |
| Pin 2 | 2 | `spi_mosi` | MOSI / GPIO10, header pin 19 |
| Pin 3 | 47 | `spi_miso` | MISO / GPIO9, header pin 21 |
| Pin 4 | 45 | `spi_sck` | SCLK / GPIO11, header pin 23 |
| Pin 5 | — | GND | any GND pin (e.g. header pin 20) |
| Pin 6 | — | VCC | **leave unconnected** |

## 4. Host setup and first transactions

```bash
# enable SPI (dtparam=spi=on in /boot/config.txt, reboot), then:
ls /dev/spidev0.0
pip install spidev
python3 ternary_fpga_lab/sim/pi_spi_example.py --device /dev/spidev0.0 --speed 1000000
```

Expected console evidence of a healthy link, in order:

1. `ID0,ID1,VERSION` = `0x54, 0x43, 0x20` ("TC", v2.0)
2. `SCRATCH` write/read-back 0xA5 matches
3. Missing-premise scenario: target node reads Unknown (`0`)
4. After asserting the premise: target node `+1`, non-zero `hw_clk_cycles`
5. `ERR_FLAGS == 0` throughout; red LED still off

Start at **1 MHz SCK** (limit is sysclk/12 = 1 MHz at 12 MHz — there is no
margin to exceed it with this oversampled slave; see SPI_PROTOCOL.md §1).

## 5. Troubleshooting

| Symptom | Likely cause | Check |
|---|---|---|
| ID reads `0xFF` | MISO floating: CS not reaching FPGA, wrong PMOD orientation, board unprogrammed | PMOD pin-1 marker, CDONE, iceprog log |
| ID reads `0x00` | MISO shorted/low or MOSI/MISO swapped | wiring table above, continuity |
| ID shifted/garbled (`0x54`→`0xAA` etc.) | SCK too fast, wrong SPI mode, no common ground | mode 0, 1 MHz, GND wire |
| BUSY never clears | Board clock missing/stopped or reset held (button, wrong `rst_n` pin) | green LED, PCF clock pin, `--freq` vs actual oscillator |
| `ERR_FRAMING` set | Host aborts mid-byte (some USB-SPI bridges split frames) | keep one CS frame per `xfer2`, avoid per-byte CS toggling |
| `ERR_BUSY_WRITE` set | Host issued a command before polling BUSY=0 | follow SPI_PROTOCOL.md §4 |
| Red LED on after clean run | A stored rule/fact set really derives ⊥, or rules from a previous session remain | `CLEAR_ALL`, reload rules, read `CONTRA_LO/HI` to find the node |

## 6. What a successful board test would prove (and not prove)

Proved: pin constraints, SPI link layer, register protocol, and core
semantics work on physical iCE40UP5K silicon at the tested SCK/sysclk rates.
Not proved by bring-up alone: the estimated 17.3 MHz Fmax (needs a timing
sweep on board), behaviour across voltage/temperature, and any claim about
LLM-agent quality (that requires the separate, independent benchmark audit).
