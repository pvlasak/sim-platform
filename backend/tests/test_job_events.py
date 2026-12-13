# backend/tests/test_job_events.py
# POST /jobs/{job_id}/events: status transitions RUNNING, FAILED, COMPLETED.
import asyncio
import uuid

import pytest

from app.config import S3_BUCKET_NAME
from app.routers import jobs as jobs_router

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture
def job_git(monkeypatch):
    """Fake manifest writing / git push in the jobs router; records pushes."""
    pushes = []

    async def fake_write_manifest(data, file_name, git_repo_key, **kwargs):
        return f"fake/{file_name}"

    async def fake_push_to_git(path, msg, author):
        pushes.append({"path": path, "msg": msg, "author": author})
        return {"success": True, "commit_id": "abc1234", "error": None}

    monkeypatch.setattr(jobs_router, "write_manifest", fake_write_manifest)
    monkeypatch.setattr(jobs_router, "push_to_git", fake_push_to_git)
    return pushes


@pytest.fixture
def client(api_client, job_git):
    return api_client


def _insert_job(mongo_db, status):
    job_id = str(uuid.uuid4())
    asyncio.run(mongo_db["jobs"].insert_one({
        "_id": job_id,
        "status": status,
        "job_request": {"model_id": str(uuid.uuid4()), "revision_id": 1,
                        "commit_by": "tester"},
    }))
    return job_id


def _get(mongo_db, job_id):
    return asyncio.run(mongo_db["jobs"].find_one({"_id": job_id}))


def _post(client, job_id, body, headers=AUTH):
    return client.post(f"/jobs/{job_id}/events", json=body, headers=headers)


def test_running_event(client, mongo_db, job_git):
    job_id = _insert_job(mongo_db, "QUEUED")
    r = _post(client, job_id, {"status": "RUNNING", "source": "slurm",
                               "slurm_job_id": "12345"})
    assert r.status_code == 200
    assert r.json() == {"job_id": job_id, "status": "RUNNING", "duplicate": False}

    doc = _get(mongo_db, job_id)
    assert doc["status"] == "RUNNING"
    assert doc["slurm_job_id"] == "12345"
    assert doc["running_at"] is not None
    assert doc["updated_at"] is not None
    assert len(doc["events"]) == 1 and doc["events"][0]["status"] == "RUNNING"
    assert job_git == []  # RUNNING does not trigger finalization


def test_completed_event(client, mongo_db, job_git):
    job_id = _insert_job(mongo_db, "RUNNING")
    r = _post(client, job_id, {"status": "COMPLETED", "source": "slurm",
                               "exit_code": 0})
    assert r.status_code == 200
    assert r.json()["duplicate"] is False

    doc = _get(mongo_db, job_id)
    assert doc["status"] == "COMPLETED"
    assert doc["outcome"] == "SUCCESS"
    assert doc["exit_code"] == 0
    assert doc["stopped_at"] is not None
    assert doc["results_s3_uri"] == f"s3://{S3_BUCKET_NAME}/results/{job_id}/"
    assert doc["completed_commit_id"] == "abc1234"
    assert len(job_git) == 1


def test_failed_event(client, mongo_db, job_git):
    job_id = _insert_job(mongo_db, "RUNNING")
    r = _post(client, job_id, {"status": "FAILED", "source": "slurm",
                               "exit_code": 1, "message": "solver crashed",
                               "results_s3_uri": "s3://custom/results/"})
    assert r.status_code == 200

    doc = _get(mongo_db, job_id)
    assert doc["status"] == "FAILED"
    assert doc["outcome"] == "FAILURE"
    assert doc["exit_code"] == 1
    assert doc["results_s3_uri"] == "s3://custom/results/"
    assert doc["stopped_at"] is not None
    assert doc["events"][0]["message"] == "solver crashed"
    assert doc["completed_commit_id"] == "abc1234"
    assert len(job_git) == 1


def test_failed_allowed_from_provisioning(client, mongo_db):
    job_id = _insert_job(mongo_db, "PROVISIONING")
    assert _post(client, job_id, {"status": "FAILED", "source": "watchdog"}).status_code == 200
    assert _get(mongo_db, job_id)["status"] == "FAILED"


def test_full_lifecycle(client, mongo_db):
    job_id = _insert_job(mongo_db, "QUEUED")
    for status in ("RUNNING", "COMPLETED"):
        assert _post(client, job_id, {"status": status, "source": "slurm"}).status_code == 200
    doc = _get(mongo_db, job_id)
    assert doc["status"] == "COMPLETED"
    assert [e["status"] for e in doc["events"]] == ["RUNNING", "COMPLETED"]


def test_duplicate_event_is_accepted_without_change(client, mongo_db, job_git):
    job_id = _insert_job(mongo_db, "QUEUED")
    body = {"status": "RUNNING", "source": "slurm"}
    assert _post(client, job_id, body).status_code == 200
    r = _post(client, job_id, body)
    assert r.status_code == 200
    assert r.json()["duplicate"] is True
    assert len(_get(mongo_db, job_id)["events"]) == 1


def test_duplicate_completed_does_not_push_twice(client, mongo_db, job_git):
    job_id = _insert_job(mongo_db, "RUNNING")
    body = {"status": "COMPLETED", "source": "slurm", "exit_code": 0}
    assert _post(client, job_id, body).status_code == 200
    assert _post(client, job_id, body).json()["duplicate"] is True
    assert len(job_git) == 1


@pytest.mark.parametrize("current,new", [
    ("PROVISIONING", "RUNNING"),
    ("PROVISIONING", "COMPLETED"),
    ("QUEUED", "COMPLETED"),
    ("COMPLETED", "FAILED"),
])
def test_invalid_transition_returns_409(client, mongo_db, current, new):
    job_id = _insert_job(mongo_db, current)
    r = _post(client, job_id, {"status": new, "source": "slurm"})
    assert r.status_code == 409
    doc = _get(mongo_db, job_id)
    assert doc["status"] == current
    assert "events" not in doc


def test_unknown_job_returns_404(client, mongo_db):
    r = _post(client, str(uuid.uuid4()), {"status": "RUNNING", "source": "slurm"})
    assert r.status_code == 404


def test_missing_or_wrong_token_returns_401(client, mongo_db):
    job_id = _insert_job(mongo_db, "QUEUED")
    body = {"status": "RUNNING", "source": "slurm"}
    assert _post(client, job_id, body, headers={}).status_code == 401
    assert _post(client, job_id, body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert _get(mongo_db, job_id)["status"] == "QUEUED"


def test_invalid_payload_returns_422(client, mongo_db):
    job_id = _insert_job(mongo_db, "QUEUED")
    assert _post(client, job_id, {"status": "BOGUS", "source": "slurm"}).status_code == 422
    assert _post(client, job_id, {"status": "RUNNING", "source": "nobody"}).status_code == 422
