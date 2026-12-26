import subprocess
from pathlib import Path


class ToolError(RuntimeError):
    """A tool did not run to completion. Never treat this as a clean result."""


def run_tool(args: list, workdir: Path, stdin: str = "", timeout: int = 900) -> str:
    try:
        proc = subprocess.run(args, cwd=workdir, input=stdin, capture_output=True,
                              text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"{args[0]}: {exc}") from exc
    output = proc.stdout + proc.stderr
    if proc.returncode != 0:
        raise ToolError(f"{args[0]} exited {proc.returncode}:\n{output[-2000:]}")
    return output


def run_magic(script: str, tech, workdir: Path) -> str:
    """Run a Magic Tcl script. Magic exits 0 even after errors, so require a marker."""
    body = script + "\nputs SRAMGEN_DONE\nquit -noprompt\n"
    (workdir / "run.tcl").write_text(body)
    out = run_tool(["magic", "-dnull", "-noconsole", "-rcfile",
                    str(tech.pdk_path(tech.magicrc)), "run.tcl"], workdir)
    if "SRAMGEN_DONE" not in out.splitlines():
        raise ToolError(f"magic did not finish:\n{out[-2000:]}")
    return out


def load_gds_script(gds: Path, top: str) -> str:
    return f"""gds read {{{gds}}}
if {{[cellname list exists {top}] eq "0"}} {{ puts "no cell {top}"; quit -noprompt }}
load {top}
select top cell"""


def make_dir(path: Path) -> Path:
    path = Path(path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def require_file(path: Path) -> Path:
    path = Path(path).resolve()
    if not path.is_file() or path.stat().st_size == 0:
        raise ToolError(f"missing or empty file: {path}")
    return path
