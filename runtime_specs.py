"""Definitions of supported languages and how to compile and run them.

This module defines a simple registry of languages that the execution service can
support. Each language entry specifies which container image to use and
provides a function that yields a list of commands to compile and execute
submitted code. Each command in the list will be invoked sequentially inside
the container. See `docker_runner.py` for details on how these commands are
executed.

Adding a new language requires two steps:

1. Build a minimal Docker image containing the required toolchain and save it
   under ``docker-images/<language>.Dockerfile``. See the existing Verilog
   and SystemVerilog images for examples. Build your image and tag it in
   advance (e.g. ``lang-python:latest``).
2. Create a command factory function that accepts a list of file paths and
   optional language‑specific parameters (e.g. ``top_module``). The function
   must return a list of shell command lists. Each sublist will be passed to
   ``bash -lc`` inside the container. See the examples below.

The ``LANGS`` dictionary below exposes each language definition. The keys are
lowercase language names and the values include the Docker image tag, a
callable that builds the command sequence, and a list of default artifact
filenames to collect after execution.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

def verilog_commands(files: List[str], top_module: Optional[str], entry: Optional[str]) -> List[List[str]]:
    """Return command sequence to compile and run Verilog code using Icarus Verilog.

    :param files: A list of relative file paths inside the container. All files
        will be compiled together.
    :param top_module: Name of the top module (passed via ``-s``). Optional.
    :param entry: Unused for Verilog; present for compatibility.
    :return: A list of commands. Each command is itself a list suitable for
        ``subprocess`` invocation.
    """
    compile_cmd = [
        "bash",
        "-lc",
        f"iverilog -g2012 -o sim.vvp " + (f"-s {top_module} " if top_module else "") + " ".join(files),
    ]
    run_cmd = ["bash", "-lc", "vvp sim.vvp"]
    return [compile_cmd, run_cmd]


def systemverilog_commands(files: List[str], top_module: Optional[str], entry: Optional[str]) -> List[List[str]]:
    """
    Compile & run SystemVerilog with Verilator.
    Uses an absolute-path filelist so Verilator never mis-parses tokens as module names.
    """
    # Sanitize top_module: users sometimes pass a filename like "top.sv" or a path.
    sanitized_top = top_module
    if top_module and ("/" in top_module or "." in top_module):
        # Extract basename then strip the final extension
        base = top_module.split("/")[-1]
        sanitized_top = base.rsplit(".", 1)[0]
    top_flag = f"--top-module {sanitized_top} " if sanitized_top else ""

    # Normalize file paths to basenames; some callers pass /workspace/ prefixes
    norm_files = [Path(f).name for f in files]

    # 1) Generate filelist with provided relative paths, print filelist, and show first lines of each file
    make_filelist = [
        "bash", "-lc",
        # print ws info for debugging, then write filelist using provided filenames (space-separated)
        "set -e; pwd; ls -la; "
        "printf '%s\\n' " + " ".join(norm_files) + " > filelist.f; "
        "echo '--- filelist.f'; nl -ba filelist.f; "
        "for f in $(cat filelist.f); do echo \"--- head: $f\"; head -n 3 \"$f\" || true; done; "
        f"echo '--- top module: {sanitized_top or '(auto)'}'"
    ]

    # 2) Compile & link (force SV, include current dir, output into obj_dir)
    cmd_compile_and_link = [
        "bash", "-lc",
        (
            "set -e; "
            "verilator -sv "
            f"{top_flag}--binary --timing --trace "
            "-Wall "
            "--error-limit 0 "
            "-Wno-EOFNEWLINE -Wno-BLKSEQ -Wno-TIMESCALEMOD -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL "
            "--Mdir obj_dir -I. "
            "-f filelist.f "
            "-o sim_bin"
        ),
    ]

    # 3) Run from obj_dir; show diagnostics if missing
    cmd_run = [
        "bash", "-lc",
        (
            "set -e; "
            "if [ ! -d obj_dir ]; then echo 'obj_dir missing' >&2; exit 127; fi; "
            "ls -la obj_dir || true; "
            "if [ ! -f obj_dir/sim_bin ]; then echo 'sim_bin not found in obj_dir'; ls -la obj_dir; exit 127; fi; "
            "chmod +x obj_dir/sim_bin || true; "
            "cd obj_dir && exec ./sim_bin"
        ),
    ]

    return [make_filelist, cmd_compile_and_link, cmd_run]

# Registry of languages. Each entry contains:
# - image: Docker image name.
# - commands: callable accepting file list, top_module, entry -> list of commands.
# - default_artifacts: list of common artifact filenames to collect if they exist.

LANGS: Dict[str, Dict[str, object]] = {
    "verilog": {
        "image": "lang-verilog:latest",
        "commands": verilog_commands,
        "default_artifacts": ["dump.vcd"],
    },
    "systemverilog": {
        "image": "lang-systemverilog:latest",
        "commands": systemverilog_commands,
        "default_artifacts": ["dump.vcd"],
    },
    # Additional languages can be registered here. See README for details.
}

__all__ = ["LANGS", "verilog_commands", "systemverilog_commands"]