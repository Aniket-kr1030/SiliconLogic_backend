# Code Runner Backend (FastAPI)

A minimal REST API to compile/simulate code in sandboxed Docker containers.  
Supports Verilog & SystemVerilog out of the box via language containers, returns logs and artifacts.

## Features
- `POST /runs` to submit jobs (non-blocking, returns `run_id`)
- `GET /runs/{id}` to check status (`queued|running|completed|failed`)
- `GET /runs/{id}/stdout`, `GET /runs/{id}/stderr`
- `GET /runs/{id}/artifacts` to list files; `GET /artifacts/{id}/{path}` to download
- Built-in **CORS** support (configurable with env)

---

## Quickstart (Docker Compose)

Prereqs: Docker Desktop (macOS/Windows) or Docker Engine (Linux).

```bash
# From repository root
docker compose up -d --build

# Tail logs
docker compose logs -f api
```

API will be available at: `http://localhost:8080`

List supported languages:
```bash
curl -s http://localhost:8080/languages
```

Submit a simple SystemVerilog job:
```bash
CODE=$(cat <<'SV'
module tb;
  logic clk = 0;
  initial repeat (4) begin #5 clk = ~clk; end
  initial begin $display("Hello"); $finish; end
endmodule
SV
)
RUN_ID=$(curl -s -X POST "http://localhost:8080/runs" \
  -H "Content-Type: application/json" \
  -d "$(jq -n --arg code "$CODE" '{
        language: "systemverilog",
        files: [ { name: "tb.sv", content: $code } ],
        top_module: "tb",
        timeout_sec: 15
      }')" | jq -r .run_id)
curl -s "http://localhost:8080/runs/$RUN_ID" | jq
curl -s "http://localhost:8080/runs/$RUN_ID/stdout" | jq -r .stdout
curl -s "http://localhost:8080/runs/$RUN_ID/stderr" | jq -r .stderr
curl -s "http://localhost:8080/runs/$RUN_ID/artifacts" | jq
```

---

## Running Locally (without compose)

Prereqs:
- Python 3.11+ (or 3.12)
- Docker Engine reachable via `/var/run/docker.sock`

```bash
# Create venv & install deps
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# Start API (hot reload)
uvicorn app:app --host 0.0.0.0 --port 8080 --reload
```

---

## Configuration

Environment variables:

| Variable            | Default                      | Description |
|---------------------|------------------------------|-------------|
| `ARTIFACT_ROOT`     | `/tmp/code_runner_artifacts` | Where artifacts are stored (mounted in compose). |
| `MAX_CONCURRENCY`   | `2`                          | Max concurrent jobs. |
| `ALLOW_ORIGINS`     | `*`                          | Comma-separated origins allowed for CORS (e.g. `http://localhost:3000,https://example.com`). |

Example (dev allowing Next.js on port 3000):
```bash
export ALLOW_ORIGINS=http://localhost:3000
```

> If you need cookies/credentials in the browser, set `allow_credentials=True` (see `app.py`) and use explicit origins (no `*`).

---

## API Summary

- `GET /languages` → `["verilog","systemverilog"]`
- `POST /runs`
  ```json
  {
    "language": "systemverilog",
    "files": [{ "name": "tb.sv", "content": "..." }],
    "top_module": "tb",
    "timeout_sec": 15
  }
  ```
  Response:
  ```json
  { "run_id": "<uuid>", "status": "queued" }
  ```

- `GET /runs/{run_id}` → job details (status, timestamps, exit_code, stdout/stderr snippets)
- `GET /runs/{run_id}/stdout` → `{ "stdout": "..." }`
- `GET /runs/{run_id}/stderr` → `{ "stderr": "..." }`
- `GET /runs/{run_id}/artifacts` → `{ "artifacts": [ { "filename": "...", "url": "/artifacts/<id>/..." } ] }`
- `GET /artifacts/{run_id}/{path}` → file download

---

## Troubleshooting

- **CORS error in browser (port 3000 → 8080):**  
  Set `ALLOW_ORIGINS=http://localhost:3000` and restart the API.  
  Verify with:
  ```bash
  curl -i -X OPTIONS http://localhost:8080/runs \
    -H "Origin: http://localhost:3000" \
    -H "Access-Control-Request-Method: POST" \
    -H "Access-Control-Request-Headers: content-type"
  ```
  You should see `Access-Control-Allow-Origin` in the response.

- **“docker: permission denied / cannot connect to docker daemon”:**  
  Ensure Docker Desktop is running and the API container has `/var/run/docker.sock` mounted (see `docker-compose.yml`).

- **Language images missing:**  
  `docker compose up -d --build` builds `lang-verilog` and `lang-systemverilog`. Check with:
  ```bash
  docker images | egrep 'lang-(verilog|systemverilog)'
  ```

---

## License
MIT (or your project’s license).  
