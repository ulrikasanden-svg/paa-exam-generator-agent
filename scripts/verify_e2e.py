"""End-to-end verification script for the deployed Vertex AI Agent Engine and Cloud Run UI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
PROJECT_ID = os.environ["GOOGLE_CLOUD_PROJECT"]
REGION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
SERVICE_NAME = os.environ.get("CLOUD_RUN_SERVICE_NAME", "paa-exam-web-ui")


def _identity_token() -> str:
    return subprocess.check_output(
        ["gcloud", "auth", "print-identity-token"], text=True
    ).strip()


def _service_url() -> str:
    return subprocess.check_output(
        [
            "gcloud",
            "run",
            "services",
            "describe",
            SERVICE_NAME,
            f"--project={PROJECT_ID}",
            f"--region={REGION}",
            "--format=value(status.url)",
        ],
        text=True,
    ).strip()


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    token: str,
    traceparent: str | None = None,
    timeout: int = 240,
) -> tuple[int, dict]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    if traceparent:
        headers["traceparent"] = traceparent
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8")
        try:
            return err.code, json.loads(body)
        except json.JSONDecodeError:
            return err.code, {"raw": body}


def main() -> None:
    url = _service_url()
    token = _identity_token()
    print(f"==> Target Cloud Run service: {url}")

    # 1. Health check
    status, health = _http_json(f"{url}/healthz", token=token, timeout=30)
    assert status == 200, f"/healthz failed: {status} {health}"
    print(f"==> /healthz OK: {json.dumps(health)}")
    assert health.get("agent_engine_configured") is True, "Agent Engine not configured!"

    # 2. Generate live 20-question exam via async job polling + Vertex AI Agent Engine
    trace_id = f"{int(time.time()):08x}" + "a1b2c3d4e5f60718293a4b5c"
    traceparent = f"00-{trace_id}-1122334455667788-01"
    print(f"==> Starting live 20-question exam generation job (trace_id={trace_id})...")
    t0 = time.perf_counter()
    status, job = _http_json(
        f"{url}/api/exams/jobs",
        method="POST",
        payload={"topic_focus": ""},
        token=token,
        traceparent=traceparent,
        timeout=30,
    )
    assert status == 202, f"POST /api/exams/jobs failed ({status}): {job}"
    job_id = job["job_id"]
    gen = job
    while gen.get("status") == "running":
        time.sleep(3)
        status, gen = _http_json(
            f"{url}/api/exams/jobs/{job_id}",
            method="GET",
            token=token,
            traceparent=traceparent,
            timeout=30,
        )
        assert status == 200, f"GET /api/exams/jobs/{job_id} failed ({status}): {gen}"
    elapsed = round(time.perf_counter() - t0, 1)
    assert gen.get("status") == "completed", f"Exam job failed: {gen}"
    exam = gen["exam"]
    exam_id = exam["exam_id"]
    questions = exam["questions"]
    assert len(questions) == 20, f"Expected 20 questions, got {len(questions)}"
    for q in questions:
        assert len(q["choices"]) == 4, f"Question {q['question_id']} does not have 4 choices"
        assert "correct_choice" not in q, "Answer key leaked in public exam!"
    print(f"==> Exam {exam_id} generated in {elapsed}s: 20 questions, 4 choices each, answer keys stripped.")

    # 3. Verify partial submission (19 answers) is rejected with 400
    partial = {q["question_id"]: "A" for q in questions[:19]}
    status, bad = _http_json(
        f"{url}/api/exams/{exam_id}/submit",
        method="POST",
        payload={"answers": partial, "duration_seconds": 30},
        token=token,
        traceparent=traceparent,
        timeout=30,
    )
    assert status == 400, f"Expected 400 on 19/20 submit, got {status}: {bad}"
    print("==> Verified server-side 20/20 gate: 19/20 submission rejected with HTTP 400.")

    # 4. Submit all 20 answers and verify graded result
    full = {q["question_id"]: "A" for q in questions}
    status, sub = _http_json(
        f"{url}/api/exams/{exam_id}/submit",
        method="POST",
        payload={"answers": full, "duration_seconds": 90},
        token=token,
        traceparent=traceparent,
        timeout=30,
    )
    assert status == 200, f"Expected 200 on 20/20 submit, got {status}: {sub}"
    result = sub["result"]
    print(
        f"==> Graded submission OK: {result['correct_count']}/{result['total_questions']} "
        f"({result['score_percent']}%), attempt_id={result['attempt_id']}"
    )
    print(f"==> Trace Explorer link: https://console.cloud.google.com/traces/list?project={PROJECT_ID}&tid={gen.get('trace_id', trace_id)}")


if __name__ == "__main__":
    main()
