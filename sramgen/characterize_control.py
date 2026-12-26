"""Accesses to three bitcells, from the clock to the data, with every circuit of the periphery at work.

Netlist: control block, decoders, replica column and one group of column circuits extracted with parasitic capacitance;
gates and drivers of two wordlines and the bitcells from their schematics; the rest of the macro as capacitors. No wire resistance.
"""
from .characterize_array import _pwl
from .circuits.column import column_circuit
from .circuits.row import row_circuit
from .verify import ToolError, run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports

# Row, column and the value stored at the start. Between the first two every bit of the row address changes, between the
# last two every bit of the column address.
CELLS = ((0, 0, 0), (63, 0, 1), (63, 3, 1))
# What happens, selected, writing, cell, data input. Each value read is the opposite of the one that crossed the data lines before.
ACCESSES = (("write", 1, 1, 0, 1), ("write", 1, 1, 1, 0), ("read", 1, 0, 0, 0), ("idle", 0, 0, 0, 0),
            ("read", 1, 0, 1, 1), ("read", 1, 0, 2, 0))
EXPECTED = [1, 0, 1]  # what the reads return


def _steps(net: str, changes: list, vdd: float) -> str:
    """A source that has each (time in ns, bit) of `changes` from that time on, and the first bit before."""
    points, last = [f"0 {vdd * changes[0][1]:g}"], changes[0][1]
    for at, bit in changes[1:]:
        points += [f"{at:g}n {vdd * last:g}", f"{at + 0.1:g}n {vdd * bit:g}"]
        last = bit
    return f"v{net} {net} 0 pwl({' '.join(points)})"


def access_timing(b, t, parts: list, loads: dict, period: float, high: float, flop_ns: float, workdir,
                  corner, temp, vdd) -> dict:
    """Run ACCESSES with the clock high for `high` of each `period`, in ns.

    `parts` holds (gds, name, {port: net}) of control block, decoders, replica column and column circuits. Their nets
    are clk, csb, web, row_a0 to row_a5, col_a0, col_a1, din_0, dout_0, and those between them. csb, web, address and data input change
    `flop_ns` after the clock, like the outputs of flip-flops. `loads` maps nets to fF.

    Times in ns, measured at half the supply unless said otherwise, each the worst of all accesses:
    off_before_on: precharge 90 % off until the wordline reaches 10 %. sense: clock to sense enable.
    replica_lag: earliest and latest rise of the replica wordline after the wordline. split: difference of the data lines in volts when the sense enable rises, positive if it is the right way round.
    on_after_off: wordline down to 10 % until the precharge is 10 % on. write: how long wordline and write enable overlap.
    stored: whether every cell holds the right bit after the writes.
    idle: highest voltage on a wordline or enable while nothing is selected. stray: the same for the wordline of the
    other row in every access. se_in_write: highest sense enable during a write. read: the bits at the output, each held
    from just before the clock falls until the next read starts.
    """
    workdir = make_dir(workdir)
    # The shunt from every node to ground is for wells of the replica array that only the deep n-well of the macro joins.
    # Without it they float, and then the cells do not start as they are told.
    lines = ["access", ".option rshunt=1e12", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f".temp {temp}", f"vdd vdd 0 {vdd}",
             f'.include "{b.sim_netlist(workdir)}"']
    columns = None
    for i, (gds, name, nets) in enumerate(parts):
        netlist = extract(gds, name, t, workdir / str(i), capacitance=True)
        ports = [nets.get(port, port[:3] if port[:4] in ("vdd_", "gnd_") else port) for port in subcircuit_ports(netlist, name)]
        lines += [f'.include "{netlist}"', f"x{name} {' '.join(ports)} {name}"]
        columns = name if "dout_0" in ports else columns
    column_circuit(t, 1, workdir)
    row_circuit(t, 4, workdir)
    lines += [f'.include "{workdir / part}.spice"' for part in ("row_nand", "row_drive")]
    lines += [f"cl{net} {net} 0 {load}f" for net, load in loads.items() if net != "wl"]
    bitlines = [f"{side}_{c}" for c in range(4) for side in ("bl", "br")]
    lines += [f"cb{net} {net} 0 {b.bitline_load_ff}f" for net in bitlines]

    start, rows = [], sorted({row for row, _, _ in CELLS})

    def cell(name, wordline, one, other, bit):
        nets = {"power": "vdd", "well_power": "vdd", "ground": "0", "well_ground": "0", "wordline": wordline,
                "bitline": one, "bitline_bar": other}
        lines.append(f"x{name} {' '.join(nets[b.roles[port]] for port in b.ports)} {b.name}")
        start.extend(f"v(x{name}.{node})={vdd * value}" for node, value in zip(b.storage, (bit, 1 - bit)))

    for row in rows:
        lines += [f"xnand{row} low_{row % 8} high_{row // 8} wlb{row} vdd 0 row_nand",
                  f"xdrive{row} wlb{row} wl{row} vdd 0 row_drive", f"cwl{row} wl{row} 0 {loads['wl']}f"]
    for i, (row, column, bit) in enumerate(CELLS):
        cell(f"cell{i}", f"wl{row}", f"bl_{column}", f"br_{column}", bit)

    begin = [period * (i + 0.5) for i in range(len(ACCESSES))]
    end = begin[-1] + period
    lines.append(f"vclk clk 0 {_pwl([(at, at + high) for at in begin], vdd)}")

    def drive(net, bit, before=0):
        """`bit` of every access, from `flop_ns` after its clock edge."""
        lines.append(_steps(net, [(0, before), *((at + flop_ns, bit(access)) for at, access in zip(begin, ACCESSES))], vdd))

    drive("csb", lambda access: 1 - access[1], 1)
    drive("web", lambda access: 1 - access[2], 1)
    drive("din_0", lambda access: access[4])
    for i in range(6):
        drive(f"row_a{i}", lambda access: CELLS[access[3]][0] >> i & 1)
    for i in range(2):
        drive(f"col_a{i}", lambda access: CELLS[access[3]][1] >> i & 1)

    half, low, top = vdd / 2, 0.1 * vdd, 0.9 * vdd
    results = {key: [] for key in ("off_before_on", "sense", "replica_lag", "split", "on_after_off", "write", "idle", "stray", "se_in_write",
                                   "read")}
    names = iter(range(1000))

    def meas(text) -> str:
        name = f"m{next(names)}"
        lines.append(f".meas tran {name} {text}")
        return name

    def when(net, level, edge, at) -> str:
        return meas(f"when v({net})={level:g} {edge}=1 td={at:g}n")

    def highest(net, at, z) -> str:
        return meas(f"max v({net}) from={at:g}n to={z:g}n")

    for at, (kind, _, _, chosen, _) in zip(begin, ACCESSES):
        row, fall, z = CELLS[chosen][0], at + high, at + period
        if kind == "idle":
            results["idle"] += [(highest(net, at + 0.1, z), 0) for net in (*(f"wl{r}" for r in rows), "se", "pre_b")]
            results["idle"].append((meas(f"min v(we_b) from={at + 0.1:g}n to={z:g}n"), vdd))
            continue
        results["off_before_on"].append((when(f"wl{row}", low, "rise", at), when("pre_b", top, "rise", at)))
        results["on_after_off"].append((when("pre_b", top, "fall", fall), when(f"wl{row}", low, "fall", fall)))
        results["stray"] += [(highest(f"wl{r}", at + 0.1, z), 0) for r in rows if r != row]
        if kind == "write":
            results["write"].append((when(f"wl{row}", top, "fall", fall), when("we_b", low, "fall", at)))
            results["se_in_write"].append((highest("se", at + 0.1, z), 0))
            continue
        bit = EXPECTED[len(results["read"])]
        results["sense"].append((when("se", half, "rise", at), at * 1e-9))
        results["replica_lag"].append((when("rwl", half, "rise", at), when(f"wl{row}", half, "rise", at)))
        one, other = (f"v(x{columns}.{net}_0)" for net in (("dbl", "dbr") if bit else ("dbr", "dbl")))
        results["split"].append((meas(f"find par('{one}-{other}') when v(se)={half:g} rise=1 td={at:g}n"), 0))
        until = min((z for z, access in zip(begin, ACCESSES) if access[0] == "read" and z > at), default=end)
        results["read"].append([meas(f"{kind} v(dout_0) from={fall - 0.1:g}n to={until:g}n") for kind in ("min", "max")])
    # The state of each cell just before the first access, and just before the first read
    states = [[(meas(f"find v(xcell{i}.{node}) at={at:g}n"), vdd * value) for node, value in zip(b.storage, (bit, 1 - bit))]
              for at, bits in ((begin[0] - 0.1, [bit for _, _, bit in CELLS]), (begin[2] - 0.1, EXPECTED))
              for i, bit in enumerate(bits)]
    lines += [".ic " + " ".join(start), f".tran 20p {end:g}n", ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir, [f"v({net})" for net in (
        "clk", "pre_b", *(f"wl{r}" for r in rows), "bl_0", "br_0", "rwl", "rbl", "se", "we_b", "dout_0")])

    lost = [i for i, state in enumerate(states[:len(CELLS)]) if any(abs(m[name] - level) > low for name, level in state)]
    if lost:
        raise ToolError(f"cells {lost} do not start in the state they were given")
    out = {"stored": all(abs(m[name] - level) < low for state in states[len(CELLS):] for name, level in state)}
    out |= {"read": [1 if m[least] > top else 0 if m[most] < low else None for least, most in results.pop("read")]}
    for key, pairs in results.items():
        values = [m[name] - (m[other] if isinstance(other, str) else other) for name, other in pairs]
        if key in ("idle", "stray", "se_in_write"):
            out[key] = max(abs(v) for v in values)
        elif key == "replica_lag":
            out[key] = [round(v * 1e9, 3) for v in (min(values), max(values))]
        else:
            out[key] = (max if key == "sense" else min)(values) * (1 if key == "split" else 1e9)
    return out
