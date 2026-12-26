"""Draw a layout as a picture."""
import json
from pathlib import Path

from .verify.common import make_dir, require_file, run_tool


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
