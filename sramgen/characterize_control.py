"""Timing of one access from the clock to the sense enable.

Netlist: control block and row predecoder extracted with parasitic capacitance; gate and driver of one wordline, precharge
and bitcells from their schematics; the rest of the macro as capacitors.
"""
from .characterize_array import _pwl
from .circuits.column import column_circuit
from .circuits.row import row_circuit
from .verify import run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports

CYCLES = (("read", 1, 0), ("idle", 0, 0), ("write", 1, 1), ("read_again", 1, 0))  # name, cs, we
FLOP_NS = 0.6  # after the clock edge the inputs of the control block still change, like flip-flop outputs at the slow corner


def access_timing(b, t, control: tuple, predecoder: tuple, address: tuple, line: str, loads: dict, replica_cells: int,
                  period: float, workdir, corner, temp, vdd) -> dict:
    """Run CYCLES with the clock high for half of each. `control` and `predecoder` are (gds, name); `address` holds the
    address pins of the predecoder, all low, and `line` is the output that then rises. `loads` maps nets to fF.

    Times in ns, measured at half the supply unless said otherwise:
    off_before_on: precharge 90 % off until the wordline reaches 10 %. sense: clock to sense enable.
    split: bitline difference in volts when the sense enable rises. on_after_off: wordline down to 10 % until the
    precharge is 10 % on. idle: highest wordline or enable in volts while not selected, and lowest `pre_b` misses.
    write: how long wordline and write enable overlap. se_in_write: highest sense enable during a write, in volts.
    """
    workdir = make_dir(workdir)
    lines = ["access", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f".temp {temp}", f"vdd vdd 0 {vdd}",
             f'.include "{b.sim_netlist(workdir)}"']
    for i, (gds, name) in enumerate((control, predecoder)):
        netlist = extract(gds, name, t, workdir / str(i), capacitance=True)
        lines += [f'.include "{netlist}"', f"x{name} {' '.join(subcircuit_ports(netlist, name))} {name}"]
    column_circuit(t, 1, workdir)
    row_circuit(t, 4, workdir)
    lines += [f'.include "{workdir / part}.spice"' for part in ("precharge", "row_nand", "row_drive")]
    lines += [f"xnand {line} vdd wlb vdd 0 row_nand", "xdrive wlb wl vdd 0 row_drive",
              "xprecharge pre_b bl br rbl rbr n4 n5 n6 n7 vdd precharge",
              *(f"v{pin} {pin} 0 0" for pin in address), *(f"cl{net} {net} 0 {load}f" for net, load in loads.items()),
              *(f"cb{net} {net} 0 {b.bitline_load_ff}f" for net in ("bl", "br", "rbl", "rbr", "n4", "n5", "n6", "n7"))]
    start = []
    for i in range(1 + replica_cells):
        nets = {"power": "vdd", "well_power": "vdd", "ground": "0", "well_ground": "0", "wordline": "wl",
                "bitline": "rbl" if i else "bl", "bitline_bar": "rbr" if i else "br"}
        lines.append(f"xcell{i} {' '.join(nets[b.roles[port]] for port in b.ports)} {b.name}")
        start += [f"v(xcell{i}.{b.storage[0]})=0", f"v(xcell{i}.{b.storage[1]})={vdd}"]
    begin = {name: period * (i + 0.5) for i, (name, _, _) in enumerate(CYCLES)}
    lines.append(f"vclk clk 0 {_pwl([(at, at + period / 2) for at in begin.values()], vdd)}")
    for net, position in (("cs", 1), ("we", 2)):
        on = [(begin[c[0]] + FLOP_NS, begin[c[0]] + FLOP_NS + period - 0.1) for c in CYCLES if c[position]]
        merged = []
        for a, z in on:
            if merged and a - merged[-1][1] < 0.2:
                merged[-1] = (merged[-1][0], z)
            else:
                merged.append((a, z))
        lines.append(f"v{net} {net} 0 {_pwl(merged, vdd)}")
    half, low, high = vdd / 2, 0.1 * vdd, 0.9 * vdd

    def when(name, net, level, edge, cycle, shift=0.0):
        at = begin[cycle] + shift
        lines.append(f".meas tran {name} when v({net})={level:g} {edge}=1 td={at:g}n")

    for cycle in ("read", "read_again"):
        when(f"pre_{cycle}", "pre_b", high, "rise", cycle)
        when(f"wl_{cycle}", "wl", low, "rise", cycle)
        when(f"se_{cycle}", "se", half, "rise", cycle)
        lines.append(f".meas tran split_{cycle} find par('v(br)-v(bl)') when v(se)={half:g} rise=1 td={begin[cycle]:g}n")
        when(f"wloff_{cycle}", "wl", low, "fall", cycle, period / 2)
        when(f"preon_{cycle}", "pre_b", high, "fall", cycle, period / 2)
    when("won", "we_b", low, "fall", "write")
    when("woff", "wl", high, "fall", "write", period / 2)
    a, z = begin["idle"] + 0.1, begin["idle"] + period
    for net in ("wl", "se"):
        lines.append(f".meas tran idle_{net} max v({net}) from={a:g}n to={z:g}n")
    lines.append(f".meas tran idle_we min v(we_b) from={a:g}n to={z:g}n")
    lines.append(f".meas tran write_se max v(se) from={begin['write']:g}n to={begin['write'] + period:g}n")
    lines += [".ic " + " ".join(start), f".tran 20p {(len(CYCLES) + 0.5) * period}n", ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir, [f"v({n})" for n in ("clk", "pre_b", "wl", "bl", "br", "rbl", "se", "we_b")])
    reads = ("read", "read_again")
    return {"off_before_on": min(m[f"wl_{c}"] - m[f"pre_{c}"] for c in reads) * 1e9,
            "sense": max(m[f"se_{c}"] - begin[c] * 1e-9 for c in reads) * 1e9,
            "split": min(m[f"split_{c}"] for c in reads),
            "on_after_off": min(m[f"preon_{c}"] - m[f"wloff_{c}"] for c in reads) * 1e9,
            "idle": max(m["idle_wl"], m["idle_se"], vdd - m["idle_we"]),
            "write": (m["woff"] - m["won"]) * 1e9, "se_in_write": m["write_se"]}
