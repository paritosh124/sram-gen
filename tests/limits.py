"""Numbers that one test assumes and another one proves."""

# fF of the 64 x 128 memory beyond the circuits in tests/test_logic.py. Wordline and predecoder lines are compared with the
# layout in test_array and test_core, the others are gate widths at 1.7 per um plus wires at 0.2 per um.
LOADS = {"pre_b": 900, "we_b": 330, "se": 680, "wl": 350, **{f"{line}_{i}": 110 for line in ("low", "high") for i in range(8)},
         **{f"sel_{c}{suffix}": 230 for c in range(4) for suffix in ("", "_b")}}
# Corner points, and the clock to output delay in ns that a flip-flop may have there: see test_flop
FLOP_NS = {("tt", 27, 1.8): 0.42, ("ss", 100, 1.62): 0.8, ("ss", -40, 1.62): 0.9, ("fs", 100, 1.62): 0.6,
           ("sf", -40, 1.62): 0.75, ("ff", -40, 1.98): 0.27, ("ff", 100, 1.98): 0.32}
SENSE_NEEDS_V = 0.05  # difference of the data lines that the worst of 32 amplifiers needs: see test_column
WEAKEST_CELL = 0.65  # read current of the weakest of 8,192 cells over the mean: see test_margins
CELL_SPREAD = 0.08  # standard deviation of the read current over the mean: see test_margins
