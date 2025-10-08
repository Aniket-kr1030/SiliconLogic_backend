"""Utilities for running code inside isolated Docker containers.

The ``docker_runner`` module provides a helper function to execute a set of
commands inside a container using the Docker CLI. It mounts an arbitrary
workspace directory into the container, applies resource limits (CPU, memory,
network isolation) and returns stdout, stderr and exit code. The caller is
responsible for creating the workspace (e.g. writing files) and cleaning it up
afterwards.

This implementation uses the Docker CLI via ``subprocess.run``. Although
invoking the CLI repeatedly incurs some overhead, it keeps the code simple and
avoids the need for a Python Docker SDK dependency. For production
deployments, consider using the docker SDK or a job queue (e.g. Celery) with
pre‑warmed containers to reduce cold‑start latency.

References:
  - Linux control groups (cgroups) can be used to set fine‑grained resource
    limits. See the discussion on cgroups in the code execution engine design
    article: cgroups allow limiting CPU, memory, and other resources so one
    request cannot monopolize the system【329056922662814†L191-L200】.
  - ulimit may be used as a simpler alternative to cgroups to restrict the
    number of processes and CPU time【329056922662814†L266-L279】.
  - Executing each request in its own Docker container (Docker‑out‑of‑Docker)
    provides full isolation, but without global resource control the host can
    become overloaded【329056922662814†L289-L357】. Running the service inside
    a privileged container that spawns sibling containers (Docker‑in‑Docker) can
    help apply resource limits at the outer layer【329056922662814†L362-L371】.

This helper sets basic CPU and memory limits via ``--cpus`` and
``--memory``. You may adjust these defaults in ``RUN_LIMITS``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Dict, Iterable, List, Tuple


RUN_LIMITS = {
    "mem_mb": 512,        # memory limit per container (in MB)
    "cpus": "0.5",       # CPU cores per container (string for Docker CLI)
    "timeout_sec_max": 30 # maximum allowed timeout to prevent hanging
}


def clamp_timeout(user_timeout: int | None) -> int:
    """Clamp the user‑provided timeout to a safe range.

    :param user_timeout: Optional timeout requested by the client.
    :return: A timeout value between 1 and ``RUN_LIMITS['timeout_sec_max']``.
    """
    if user_timeout is None:
        return min(10, RUN_LIMITS["timeout_sec_max"])
    return max(1, min(user_timeout, RUN_LIMITS["timeout_sec_max"]))


def run_commands_in_container(
    image: str,
    workdir: Path,
    commands: List[List[str]],
    timeout_sec: int,
    mem_mb: int | None = None,
    cpus: str | None = None,
) -> Dict[str, object]:
    """
    Run a sequence of commands in a Docker container with resource limits, copying files in/out, no bind mounts.
    Implements a container lifecycle:
      1. Create container (docker create), start it, copy in workdir, run commands, copy out, remove container.
    """
    import shlex
    mem_mb = mem_mb or RUN_LIMITS["mem_mb"]
    cpus = cpus or RUN_LIMITS["cpus"]
    timeout_sec = clamp_timeout(timeout_sec)

    stdout_all = ""
    stderr_all = ""
    exit_code = 0
    cid = None

    def _run_subprocess(args, **kwargs):
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                **kwargs,
            )
            return proc
        except subprocess.TimeoutExpired as ex:
            # Use 124 as a conventional timeout code and preserve any partial output.
            return subprocess.CompletedProcess(
                args=args,
                returncode=124,
                stdout=ex.stdout or "",
                stderr=(ex.stderr or "") + "\n[TimeoutExpired]",
            )
        except Exception as e:
            return subprocess.CompletedProcess(
                args=args,
                returncode=1,
                stdout="",
                stderr=f"[RunnerError] {e}",
            )

    try:
        # Step 1: docker create container
        create_cmd = [
            "docker", "create",
            "--network", "none",
            "--memory", f"{mem_mb}m",
            "--cpus", str(cpus),
            "-w", "/workspace",
            image,
            "sleep", "infinity"
        ]
        proc = _run_subprocess(create_cmd)
        if proc.returncode != 0:
            stderr_all += proc.stderr
            exit_code = proc.returncode
            return {"stdout": stdout_all, "stderr": stderr_all, "exit_code": exit_code}
        cid = proc.stdout.strip()
        # Step 2: docker start
        proc = _run_subprocess(["docker", "start", cid])
        if proc.returncode != 0:
            stderr_all += proc.stderr
            exit_code = proc.returncode
            return {"stdout": stdout_all, "stderr": stderr_all, "exit_code": exit_code}
        # Step 3: ensure /workspace exists
        proc = _run_subprocess(["docker", "exec", cid, "mkdir", "-p", "/workspace"])
        if proc.returncode != 0:
            stderr_all += proc.stderr
            exit_code = proc.returncode
            return {"stdout": stdout_all, "stderr": stderr_all, "exit_code": exit_code}
        # Step 4: docker cp workdir/. <cid>:/workspace
        proc = _run_subprocess(["docker", "cp", f"{workdir}/.", f"{cid}:/workspace"])
        if proc.returncode != 0:
            stderr_all += proc.stderr
            exit_code = proc.returncode
            return {"stdout": stdout_all, "stderr": stderr_all, "exit_code": exit_code}
        # Step 5: run each command with docker exec
        for cmd in commands:
            exec_cmd = ["docker", "exec", "-w", "/workspace", cid] + cmd
            proc = _run_subprocess(exec_cmd)
            stdout_all += proc.stdout
            stderr_all += proc.stderr
            exit_code = proc.returncode
            if exit_code != 0:
                break
        # Step 6: docker cp <cid>:/workspace/. {workdir}
        proc = _run_subprocess(["docker", "cp", f"{cid}:/workspace/.", str(workdir)])
        if proc.returncode != 0:
            stderr_all += proc.stderr
            # Don't override exit_code if already failed
            if exit_code == 0:
                exit_code = proc.returncode
    except Exception as e:
        stderr_all += f"[RunnerError] {e}"
        exit_code = 1
    finally:
        if cid:
            try:
                subprocess.run(["docker", "rm", "-f", cid], capture_output=True)
            except Exception:
                pass
    return {
        "stdout": stdout_all,
        "stderr": stderr_all,
        "exit_code": exit_code,
    }