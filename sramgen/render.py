"""Draw a layout or simulated waveforms as a picture."""
import json
from pathlib import Path

import matplotlib
import numpy as np

from .verify.common import make_dir, require_file, run_tool


matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402


def render(gds: Path, png: Path, tech, workdir: Path, width: int = 1600, height: int = 1600) -> Path:
    workdir, png = make_dir(workdir), Path(png).resolve()
    png.unlink(missing_ok=True)
    script = workdir / "render.py"
    script.write_text(f"""import pya
view = pya.LayoutView()
view.load_layout({json.dumps(str(require_file(gds)))}, True)
view.load_layer_props({json.dumps(str(tech.pdk_path(tech.klayout_layers)))})
view.max_hier()
view.zoom_fit()
view.save_image({json.dumps(str(png))}, {width}, {height})
""")
    run_tool(["klayout", "-b", "-r", str(script)], workdir)
    return require_file(png)


def plot_waves(table: Path, rows: int, cols: int, png: Path) -> Path:
    """Plot the waveforms of an array simulation: all wordlines, then the two bitlines of each column."""
    data = np.loadtxt(require_file(table))
    time, waves = data[:, 0] * 1e9, data[:, 1:].T
    figure, axes = plt.subplots(1 + cols, 1, sharex=True, figsize=(16, 2 + 1.5 * cols), layout="constrained")
    for row in range(rows):
        axes[0].plot(time, waves[row], label=f"wl_{row}")
    for col in range(cols):
        for i, side in enumerate(("bl", "br")):
            axes[1 + col].plot(time, waves[rows + 2 * col + i], label=f"{side}_{col}")
    for axis in axes:
        axis.set_ylabel("V")
        axis.legend(loc="upper left", bbox_to_anchor=(1, 1), fontsize=8)
    axes[-1].set_xlabel("time in ns")
    figure.savefig(png, dpi=100)
    plt.close(figure)
    return require_file(png)


def transistors(spice: Path, name: str) -> list:
    """(kind, drain, gate, source, width, length, number in parallel) of each transistor directly in subcircuit `name`."""
    found, inside = {}, False
    for line in Path(spice).read_text().replace("\n+", " ").splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].lower() == ".subckt":
            inside = words[1] == name
        elif words[0].lower() == ".ends":
            inside = False
        elif inside and "fet" in words[5]:
            size = dict(word.split("=") for word in words[6:])
            device = ("p" if "pfet" in words[5] else "n", *words[1:4], float(size["w"]), float(size["l"]))
            found[device] = found.get(device, 0) + 1
    if not found:
        raise ValueError(f"{spice}: no transistors in {name}")
    return [(*device, number) for device, number in found.items()]
