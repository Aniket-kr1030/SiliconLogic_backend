"""FastAPI application exposing endpoints for code execution.

This application provides a simple REST interface to submit code for execution,
query job status, fetch output logs and download generated artifacts. It uses
``JobManager`` to schedule execution and applies safe defaults for resource
usage. The API is intentionally stateless; all job data resides in the
``JobManager`` in memory. For production deployments you may swap the
``JobManager`` with a database backed implementation.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Path
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from job_manager import JobManager
from runtime_specs import LANGS

app = FastAPI(title="Code Execution API")

# --- CORS middleware ---
# Configure allowed origins via env: ALLOW_ORIGINS="http://localhost:3000,https://example.com"
_origins_env = os.environ.get("ALLOW_ORIGINS", "")
_origins = [o.strip() for o in _origins_env.split(",") if o.strip()]
# If not provided, default to allowing any origin (safe for local dev; tighten for prod).
if not _origins:
    _origins = ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=False,                 # set True only if you use cookies/auth
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],                     # or a specific list like ["content-type", "authorization"]
    expose_headers=[],                       # add names if you need to read custom headers from JS
    max_age=600,                             # cache preflight responses (seconds)
)

# --- end CORS ---

job_manager = JobManager(max_concurrency=int(os.environ.get("MAX_CONCURRENCY", 2)))


class CodeFile(BaseModel):
    name: str = Field(..., description="Relative filename for the file. Must not contain ../ or be absolute.")
    content: str = Field(..., description="File contents.")


class RunRequest(BaseModel):
    language: str = Field(..., description="Name of the language (e.g. verilog, systemverilog).")
    files: List[CodeFile] = Field(..., description="List of files to write to the workspace.")
    top_module: Optional[str] = Field(None, description="Optional top module name for HDL languages.")
    entry: Optional[str] = Field(None, description="Optional entry point filename (unused for Verilog/SystemVerilog).")
    timeout_sec: Optional[int] = Field(None, description="Optional timeout in seconds for the execution.")


class SubmitResponse(BaseModel):
    run_id: str
    status: str


class JobDetails(BaseModel):
    id: str
    language: str
    status: str
    submitted_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    exit_code: Optional[int]
    stdout: Optional[str]
    stderr: Optional[str]
    artifacts: List[dict]


@app.get("/languages")
def list_languages() -> List[str]:
    """Return a list of supported languages."""
    return list(LANGS.keys())


@app.post("/runs", response_model=SubmitResponse)
async def submit_run(req: RunRequest):
    """Submit code for execution.

    Returns a run identifier immediately. The job will be executed in the
    background and can be queried via ``GET /runs/{run_id}``.
    """
    lang = req.language.lower()
    if lang not in LANGS:
        raise HTTPException(status_code=400, detail=f"Unsupported language: {req.language}")
    job = job_manager.submit_job(
        language=lang,
        files=[{"name": f.name, "content": f.content} for f in req.files],
        top_module=req.top_module,
        entry=req.entry,
        timeout=req.timeout_sec,
    )
    return SubmitResponse(run_id=job.id, status=job.status)


@app.get("/runs/{run_id}", response_model=JobDetails)
async def get_run(run_id: str = Path(..., description="Identifier returned by POST /runs")):
    job = job_manager.get_job(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run ID not found")
    return JobDetails(**job.__dict__)


@app.get("/runs/{run_id}/stdout")
async def get_stdout(run_id: str):
    job = job_manager.get_job(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run ID not found")
    return {"stdout": job.stdout}


@app.get("/runs/{run_id}/stderr")
async def get_stderr(run_id: str):
    job = job_manager.get_job(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run ID not found")
    return {"stderr": job.stderr}


@app.get("/runs/{run_id}/artifacts")
async def get_artifact_list(run_id: str):
    job = job_manager.get_job(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run ID not found")
    return {"artifacts": job.artifacts}


@app.get("/artifacts/{run_id}/{path:path}")
async def get_artifact(run_id: str, path: str):
    job = job_manager.get_job(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run ID not found")
    base = os.path.join(os.environ.get("ARTIFACT_ROOT", "/tmp/code_runner_artifacts"), run_id)
    fpath = os.path.join(base, path)
    if not os.path.isfile(fpath):
        raise HTTPException(status_code=404, detail="Artifact not found")
    return FileResponse(fpath)