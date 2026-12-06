# TERC-16 SPI Protocol v2.0 — Specification

Register-mapped SPI interface to the TERC-16 epistemic core
(`rtl/terc16_bram_core.v` + `rtl/terc16_spi.v`, board top `rtl/terc16_ice40_top.v`).

> **Terminology (read first).** The core implements **Belnap's four-valued
> logic**, not strictly Kleene's three-valued logic: two evidence rails per
> proposition encode `00 = Unknown (Neither)`, `01 = True (+1)`,
> `10 = False (−1)`, `11 = Both (⊥, contradiction)`. Everything labelled
> "ternary" in file names is historical.
> All host-side verification in this repository runs on a **Yosys CXXRTL
> cycle-accurate RTL simulation**, not on physical FPGA silicon. Frequencies
> quoted from `nextpnr-ice40` are timing-model estimates under the stated
> constraint, not board measurements.

---

## 1. Physical / link layer

| Parameter | Value |
|---|---|
| SPI mode | Mode 0 (CPOL=0, CPHA=0) |
| Bit order | MSB first |
| Word size | 8 bits |
| Chip select | `spi_cs_n`, active low, one transaction = one CS-low frame |
| MISO when deselected | High-Z (board top tri-states `spi_miso` outside CS) |
| Voltage | Board I/O voltage only (3.3 V LVCMOS on iCEBreaker). Never drive 5 V. |
| Max SCK | **f_SCK ≤ f_CLK / 12** (e.g. ≤ 1 MHz at 12 MHz sysclk; the reference Python host defaults to 1 MHz) |
| SCK high / low time | ≥ 6 sysclk cycles each |
| CS setup (CS↓ → first SCK↑) | ≥ 8 sysclk cycles |
| CS hold / inter-frame idle | ≥ 8 sysclk cycles |

Why the SCK limit: the slave oversamples SCK/CS/MOSI with 2-flop synchronisers
in the system-clock domain and detects edges there. Faster SCK violates the
synchroniser assumptions and can drop or duplicate bits. If you need faster
SPI, replace the sampling slave with an SCK-domain shift register plus a
proper CDC handshake — do not just raise SCK.

## 2. Transaction format

```
CS_n  ‾‾\______________________________________________/‾‾
MOSI      [ Hdr: R/W | ADDR6..0 ] [ Data byte 0 ] [ Data byte 1 ] ...
MISO      [ STATUS snapshot     ] [ Data / STATUS ] [ Data / STATUS ] ...
```

* **Byte 0 (header):** bit7 = R/W (1 = read, 0 = write), bits 6..0 = start address.
* **MISO during byte 0** is always the **STATUS** byte (snapshot at CS assertion).
  Use it as a zero-cost busy/error poll.
* **Data bytes** auto-increment the address after every byte (wraps at 0x7F).
  Bursts are the intended way to read the 4 state bytes (`0x10..0x13`) or to
  load a rule (`0x29..0x2C`, see §5).
* During **write** data bytes, MISO returns STATUS again (live value at byte start).
  During **read** data bytes, MISO returns the register value.
* Raising CS in the middle of a byte aborts the partial byte (nothing is
  written) and sets `ERR_FRAMING`. Complete bytes before CS↑ are committed.

## 3. Register map

| Addr | Name | Acc | Description |
|---:|---|---|---|
| 0x00 | `ID0` | RO | Magic `'T'` = 0x54 |
| 0x01 | `ID1` | RO | Magic `'C'` = 0x43 |
| 0x02 | `VERSION` | RO | 0x20 = protocol v2.0 |
| 0x03 | `STATUS` | RO | bit0 `BUSY`, bit1 `FIXED_POINT`, bit2 `ANY_CONTRADICTION`, bit4 `HAS_ERROR` (= any ERR_FLAGS bit), others 0 |
| 0x04 | `CONTROL` | WO | Command codes below; reads return 0x00 |
| 0x05 | `QUERY_IDX` | RW | Node index 0..15 selected for `QUERY_STATE` |
| 0x06 | `QUERY_STATE` | RO | bits 1..0 = Belnap trit of node `QUERY_IDX` |
| 0x07 | `CYCLES_LO` | RO | Core inference clock counter bits 7..0 |
| 0x08 | `CYCLES_HI` | RO | bits 3..0 = counter bits 11..8 |
| 0x09 | `SWEEPS` | RO | bits 5..0 = BRAM rule-sweep passes of last run |
| 0x0A | `CONTRA_LO` | RO | `contradiction_mask[7:0]` (bit i = node i is ⊥) |
| 0x0B | `CONTRA_HI` | RO | `contradiction_mask[15:8]` |
| 0x0C | `UNKNOWN_LO` | RO | `unknown_mask[7:0]` (bit i = node i is Unknown) |
| 0x0D | `UNKNOWN_HI` | RO | `unknown_mask[15:8]` |
| 0x0E | `ERR_FLAGS` | RW1C | Sticky errors; write 1-bits to clear. Bits below. |
| 0x0F | `SCRATCH` | RW | Plain byte storage; use for first SPI loopback test |
| 0x10–0x13 | `STATES0..3` | RO | Packed trits: byte k holds nodes 4k..4k+3, node j at bits 2·(j mod 4)+1..2·(j mod 4) |
| 0x20 | `ASSERT` | WO | bits 3..0 node, bits 5..4 trit (`01`=+1, `10`=−1), bits 7..6 must be 0. Write asserts evidence (logical OR of rails). |
| 0x28 | `RULE_IDX` | RW | Rule slot 0..31 for the staged rule word |
| 0x29 | `RULE_W0` | RW | `rule_word[7:0]` (staged) |
| 0x2A | `RULE_W1` | RW | `rule_word[15:8]` (staged) |
| 0x2B | `RULE_W2` | RW | bits 1..0 = `rule_word[17:16]` (staged) |
| 0x2C | `RULE_CTRL` | WO | Write 0x01 = commit staged word into BRAM slot `RULE_IDX`. 0x00 = no-op. |

Unmapped / read-only addresses: reads return 0x00, writes are ignored (no error).

### CONTROL command codes (0x04)

| Code | Name | Effect in core |
|---:|---|---|
| 0x01 | `CLEAR_ALL` | Clear all states **and** erase all 32 rules (takes ~32 cycles, BUSY=1) |
| 0x02 | `CLEAR_FACTS` | Clear states/counters, keep rules |
| 0x03 | `RUN` | Run forward + contrapositive closure to fixpoint (BUSY=1 until done) |
| 0x04 | `SOFT_RESET` | Reset core (states + rules cleared). Always accepted, even while BUSY |
| other | — | Ignored, sets `ERR_BAD_CMD` |

### ERR_FLAGS bits (0x0E, sticky, write-1-to-clear)

| Bit | Name | Meaning |
|---:|---|---|
| 0 | `ERR_BAD_CMD` | Invalid `CONTROL` or `RULE_CTRL` value |
| 1 | `ERR_BAD_RULE` | Rule commit with `RULE_IDX` > 31, or valid rule whose destination effect is not `01`/`10` |
| 2 | `ERR_BAD_FACT` | `ASSERT` with trit not in {`01`,`10`} or reserved bits 7..6 set. Note: ⊥ (0b11) cannot be asserted directly — assert +1 and −1 evidence separately if you really mean it |
| 3 | `ERR_BUSY_WRITE` | `CONTROL`/`ASSERT`/`RULE_CTRL` attempted while `BUSY=1`; the command was **ignored** |
| 4 | `ERR_FRAMING` | CS rose mid-byte; partial byte discarded |

## 4. Busy / completion discipline (mandatory)

1. Before `CLEAR_ALL`, `CLEAR_FACTS`, `RUN`, `ASSERT`, or rule commit:
   poll `STATUS` (or read ERR/STATUS registers) until `BUSY=0`.
2. Issue exactly one command write, then poll `BUSY=0` again before reading
   results. Reading `STATES`/masks while BUSY returns a mid-inference,
   non-atomic snapshot — allowed for debugging, meaningless as a result.
3. At power-on/reset the core clears its rule RAM for 32 cycles (BUSY=1).
   Wait for BUSY=0 before the first command.
4. `SOFT_RESET` is the only escape hatch if the host ever wedges waiting:
   it is accepted while BUSY.

## 5. Rule word format (18 bits, staged in 0x29–0x2B)

| Bits | Field | Meaning |
|---:|---|---|
| 17 | `valid` | 1 = rule active. Commit with valid=0 erases the slot (effect unchecked). |
| 16..13 | `src1` | First premise node 0..15 |
| 12 | `src1_pol` | 0 = premise requires +1 (True rail), 1 = requires −1 (False rail) |
| 11 | `use_src2` | 1 = binary conjunction with second premise |
| 10..7 | `src2` | Second premise node |
| 6 | `src2_pol` | Polarity of second premise, as `src1_pol` |
| 5..2 | `dst` | Conclusion node |
| 1..0 | `effect` | Conclusion trit: `01` = +1, `10` = −1 (others rejected for valid rules) |

Semantics per rule (evaluated once per BRAM sweep, sweeps repeat to fixpoint):
forward Modus Ponens (all required premise rails present ⇒ OR `effect` rails
into `dst`) and contrapositive Modus Tollens (opposite rail present on `dst` ⇒
derive negated premise; for conjunctions, each premise is negated in turn
when the other premise holds). Evidence only ever accumulates (rails are
OR-ed), so a node can go Unknown → True/False → Both (⊥), never back, until
`CLEAR_FACTS`/`CLEAR_ALL`.

Host commit sequence (or one burst `write(0x28, [idx, w0, w1, w2, 0x01])`
relying on auto-increment — the final byte lands on `RULE_CTRL` and commits):

```
write RULE_IDX = slot
write RULE_W0, RULE_W1, RULE_W2
write RULE_CTRL = 0x01
read  ERR_FLAGS == 0        # commit accepted
```

## 6. Host sequences (reference)

**Deduce:** `CLEAR_ALL` → wait → load rules → `ASSERT` each fact → `RUN` →
wait → burst-read `STATES0..3`, `CONTRA_*`, `UNKNOWN_*`, `CYCLES_*`, `SWEEPS`.

**Targeted query:** write `QUERY_IDX`, read `QUERY_STATE`.

**From masks to agent control (interface readiness only):** the hardware
exposes `BUSY/FIXED_POINT/ANY_CONTRADICTION` plus per-node Unknown/⊥ masks;
turning these into agent signals (`CONTINUE`, `ASK_FOR_DATA`,
`REJECT_INFERENCE`, `ISOLATE_CONFLICT`, `RECHECK_SOURCE`) is host software
policy — it is *not* implemented in this RTL and is the next project stage.

## 7. Compatibility

Protocol v2.0 **replaces** the v1 top-level frame format (a 32-bit shift
register clocked by the system clock with no SCK — not actually SPI).
v1 frames do not work against v2 firmware and vice versa. Check
`ID0/ID1/VERSION` = `54 43 20` before doing anything else.

Machine-readable copy of this map: `docs/register_map.json`.
Reference host driver: `sim/spi_host.py` (`Terc16SpiDevice`).
