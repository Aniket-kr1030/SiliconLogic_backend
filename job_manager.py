"""Asynchronous job manager for code execution.

The ``JobManager`` class orchestrates the execution of code submissions. It
maintains an in‑memory registry of jobs, schedules execution in a limited
concurrency pool and collects results. Each job is executed in an isolated
workspace and returns its output and artifacts. The manager exposes simple
methods to submit jobs and query their status.

This implementation uses Python's ``asyncio`` primitives. A semaphore limits
the number of concurrent job executions to avoid overloading the host and to
control the total resource consumption, which is important when spawning
separate containers per request【329056922662814†L345-L357】. Jobs are executed via
``docker_runner.run_commands_in_container`` inside ``asyncio.to_thread`` which
offloads the blocking subprocess calls to a thread pool.

Jobs are stored in memory for demonstration purposes. For a real production
system, consider persisting jobs in a database (e.g. PostgreSQL) and using a
distributed message queue (e.g. Celery with Redis) to handle execution.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from docker_runner import run_commands_in_container, RUN_LIMITS
from runtime_specs import LANGS


ARTIFACT_ROOT = os.environ.get("ARTIFACT_ROOT", "/tmp/code_runner_artifacts")
os.makedirs(ARTIFACT_ROOT, exist_ok=True)


@dataclass
class Job:
    id: str
    language: str
    status: str
    submitted_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    stdout: Optional[str] = None
    stderr: Optional[str] = None
    exit_code: Optional[int] = None
    artifacts: List[Dict[str, str]] = field(default_factory=list)

    # Additional fields to store job parameters for debugging or auditing.
    top_module: Optional[str] = None
    entry: Optional[str] = None
    files: List[Dict[str, str]] = field(default_factory=list)
    timeout: Optional[int] = None


class JobManager:
    """Manage code execution jobs and ensure limited concurrency."""

    def __init__(self, max_concurrency: int = 2):
        # Semaphore to limit number of concurrent running jobs.
        self._sem = asyncio.Semaphore(max_concurrency)
        self._jobs: Dict[str, Job] = {}
        self._loop = asyncio.get_event_loop()

    def submit_job(
        self,
        language: str,
        files: List[Dict[str, str]],
        top_module: Optional[str],
        entry: Optional[str],
        timeout: Optional[int],
    ) -> Job:
        """Create a Job and schedule its execution.

        :param language: Language key (must exist in ``LANGS``).
        :param files: List of dicts with ``name`` and ``content`` keys.
        :param top_module: Optional top module for HDL languages.
        :param entry: Optional entry file (unused for Verilog/SystemVerilog).
        :param timeout: User‑specified timeout in seconds.
        :return: The created Job object.
        """
        if language not in LANGS:
            raise ValueError(f"Unsupported language: {language}")

        job_id = uuid.uuid4().hex
        job = Job(
            id=job_id,
            language=language,
            status="queued",
            submitted_at=datetime.utcnow(),
            top_module=top_module,
            entry=entry,
            files=files,
            timeout=timeout,
        )
        self._jobs[job_id] = job
        # Schedule asynchronous execution
        asyncio.create_task(self._run_job(job))
        return job

    async def _run_job(self, job: Job) -> None:
        """Execute a job inside a limited concurrency context."""
        async with self._sem:
            job.status = "running"
            job.started_at = datetime.utcnow()
            # Create temporary working directory (inside API container only)
            tmpdir = Path(tempfile.mkdtemp(prefix=f"job-{job.id}-"))
            run_artifact_dir = Path(ARTIFACT_ROOT) / job.id
            run_artifact_dir.mkdir(parents=True, exist_ok=True)
            try:
                # Write files into workspace
                rel_paths: List[str] = []
                for f in job.files:
                    # Normalize path to prevent traversal
                    safe = Path(f["name"])
                    if safe.is_absolute() or ".." in safe.parts:
                        raise ValueError(f"Invalid filename: {f['name']}")
                    dest = tmpdir / safe
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(f["content"], encoding="utf-8")
                    rel_paths.append(str(dest.relative_to(tmpdir)))

                spec = LANGS[job.language]
                commands = spec["commands"](rel_paths, job.top_module, job.entry)
                image = spec["image"]
                # Run commands in container. Use to_thread to avoid blocking event loop.
                result = await asyncio.to_thread(
                    run_commands_in_container,
                    image,
                    str(tmpdir),
                    commands,
                    job.timeout or 10,
                    RUN_LIMITS["mem_mb"],
                    RUN_LIMITS["cpus"],
                )
                job.stdout = result["stdout"]
                job.stderr = result["stderr"]
                job.exit_code = result["exit_code"]

                # Collect artifacts: default names plus any .vcd, .log, .txt in workspace
                artifacts: List[Dict[str, str]] = []
                default_candidates = set(spec.get("default_artifacts", []))
                max_bytes = 25 * 1024 * 1024
                total = 0
                for root, _, filenames in os.walk(tmpdir):
                    for fname in filenames:
                        src = Path(root) / fname
                        rel = src.relative_to(tmpdir)
                        size = src.stat().st_size
                        if total + size > max_bytes:
                            continue
                        # Only keep relevant files
                        if fname in default_candidates or fname.endswith((".vcd", ".log", ".txt")):
                            dst = run_artifact_dir / rel
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src, dst)
                            total += size
                # Build artifact metadata (filenames and URLs)
                for root, _, filenames in os.walk(run_artifact_dir):
                    for fname in filenames:
                        full = Path(root) / fname
                        rel = full.relative_to(run_artifact_dir)
                        artifacts.append({
                            "filename": str(rel),
                            "url": f"/artifacts/{job.id}/{rel}"}
                        )
                job.artifacts = artifacts
                job.status = "completed" if job.exit_code == 0 else "failed"
            except Exception as e:
                job.stderr = (job.stderr or "") + f"\n[JobError] {e}"
                job.status = "failed"
            finally:
                job.completed_at = datetime.utcnow()
                # Clean workspace
                shutil.rmtree(tmpdir, ignore_errors=True)

    def get_job(self, job_id: str) -> Optional[Job]:
        """Retrieve a job by ID."""
        return self._jobs.get(job_id)

    def list_jobs(self) -> List[Job]:
        """Return all known jobs."""
        return list(self._jobs.values())