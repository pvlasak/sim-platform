# backend/tests/test_create_job.py
import asyncio
import uuid

from app.routers import jobs as jobs_router
from app.config import S3_BUCKET_NAME


def test_ready_model_creates_job(api_client, mongo_db, monkeypatch):
    # Replace git: no real write/push of job.yaml
    async def fake_write_manifest(data, file_name, git_repo_key, **kwargs):
        return f"fake/{file_name}"

    async def fake_push_to_git(path, msg, author):
        return {"success": True, "commit_id": "abc1234", "error": None}

    monkeypatch.setattr(jobs_router, "write_manifest", fake_write_manifest)
    monkeypatch.setattr(jobs_router, "push_to_git", fake_push_to_git)

    # A model whose only revision (rev 1) has passed checking
    model_id = str(uuid.uuid4())
    asyncio.run(mongo_db["models"].insert_one({
        "_id": model_id,
        "revisions": [{
            "revision_id": 1,
            "check_status": "READY",
            "package_sha256": "a" * 64,
            "package_s3_uri": f"s3://{S3_BUCKET_NAME}/models/{model_id}/revisions/1/model.zip",
        }],
    }))

    # Start a job from it, as the frontend does
    r = api_client.post("/jobs", data={
        "project_name": "p", "model_id": model_id, "revision_id": "1",
        "loadcase": "lc1", "job_name": "j", "solver": "LS-DYNA MPP R12",
        "instance": "c5n.18xlarge", "nodes": "1", "max_runtime_minutes": "120",
        "started_by": "tester",
    })

    # The job was created and saved to MongoDB
    assert r.status_code == 200
    assert r.json()["status"] == "PROVISIONING"
    job = asyncio.run(mongo_db["jobs"].find_one({"_id": r.json()["id"]}))
    assert job is not None
    assert job["job_request"]["model_id"] == model_id
    assert job["job_request"]["max_runtime_minutes"] == 120
    assert job["results_s3_uri"] == f"s3://{S3_BUCKET_NAME}/results/{r.json()['id']}/"