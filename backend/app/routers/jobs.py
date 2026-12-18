# backend/app/routers/jobs.py
from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Depends, Header
from pydantic import BaseModel, Field
from typing import Optional, Literal
from datetime import datetime, timezone
from ..database import jobs_col, models_col
from ..git import push_to_git
from .manifests import build_job_manifest, build_completed_manifest, write_manifest
import uuid
from uuid import UUID
import os
import logging
import secrets
from ..config import (S3_BUCKET_NAME, JOB_MAX_RUNTIME_LIMIT_MINUTES,
                      HPC_MAX_NODES, HPC_SUBMIT_ENABLED)
from ..hpc import submit_job

router = APIRouter()


# job status
JobStatus = Literal["PROVISIONING", "QUEUED", "RUNNING",
                    "COMPLETED", "FAILED", "FINALIZING", "ARCHIVED"] 

ReportableStatus = Literal["QUEUED", "RUNNING", "COMPLETED", 
                           "FAILED", "FINALIZING", "ARCHIVED"]
EventSource = Literal["jenkins-sim", "slurm", "jenkins-finalize", "watchdog", "backend"]

ALLOWED_PREVIOUS: dict[str, list[str]] = {
    "QUEUED":     ["PROVISIONING"],
    "RUNNING":    ["QUEUED"],
    "COMPLETED":  ["RUNNING"],
    "FAILED":     ["PROVISIONING", "QUEUED", "RUNNING"],
    "FINALIZING": ["COMPLETED", "FAILED"],
    "ARCHIVED":   ["FINALIZING"],
}


class JobEvent(BaseModel):
    status: ReportableStatus
    source: EventSource
    occurred_at: datetime | None = None        
    message: str | None = Field(None, max_length=2000)
    slurm_job_id: str | None = None
    exit_code: int | None = None
    result_on_s3: bool | None = None



# ── Request schema ─────────────────────────────────────────────────
class JobRequest(BaseModel):
    project:        str
    model_id:       UUID
    revision_id:    int
    loadcase:       str
    job_name:       str
    solver:         str   = "LS-DYNA MPP R12"
    instance:       str   = "c5n.18xlarge"
    nodes:          int
    max_runtime_minutes: int = Field(gt=0, le=JOB_MAX_RUNTIME_LIMIT_MINUTES)
    # copied by backend from the READY model revision; immutable
    package_sha256: str
    package_s3_uri: str
    # set by backend 
    commit_msg:     Optional[str] = None
    commit_at:      datetime | None = None
    commit_by:      Optional[str] = None            
    git_pushed:     bool | None = None
    git_commit_id:  str | None = None
    git_error:      str | None = None


class Job(BaseModel):
    job_id: UUID
    job_request: JobRequest
    started_by:     str
    # set by backend
    status: JobStatus = "PROVISIONING"
    started_at:     datetime | None = None
    stopped_at:     datetime | None = None
    results_s3_uri:    str | None = None
    result_on_s3: bool | None = None
    cost_est:       float | None = None
    cost_actual:    float | None = None
    updated_at: datetime | None = None
    # set by job events from Slurm or Jenkins
    slurm_job_id: str | None = None
    running_at: datetime | None = None
    outcome: Literal["SUCCESS", "FAILURE"] | None = None
    exit_code: int | None = None
    completed_commit_id: str | None = None
    events: list[dict] = []

# ── Helper ─────────────────────────────────────────────────────────
def _clean(doc):
    doc["id"] = str(doc.pop("_id"))
    return doc


async def require_ready_revision(model_id: UUID, revision_id: int) -> dict:
    """Return the model's current revision if it is READY; otherwise raise exception.

    A model's status is the status of its current (latest) revision. A job may
    only reference that revision, and only once it has passed checking.
    """
    doc = await models_col().find_one({"_id": str(model_id)}, {"revisions": 1})
    if doc is None:
        raise HTTPException(404, "Model not found")
    revisions = doc.get("revisions") or []
    if not revisions:
        raise HTTPException(409, "Model has no revisions")

    current = revisions[-1]
    if current["revision_id"] != revision_id:
        raise HTTPException(
            409,
            f"Revision {revision_id} is not the model's current revision "
            f"({current['revision_id']})",
        )
    if current.get("check_status") != "READY":
        raise HTTPException(
            409,
            f"Model is {current.get('check_status')}; a simulation can only "
            "start from a READY model",
        )
    return current


def require_service_token(authorization: str | None = Header(None)) -> None:
    """Jenkins and the cluster send 'Authorization: Bearer <SERVICE_TOKEN>'."""
    expected = os.getenv("SERVICE_TOKEN")
    if not expected:
        # Fail closed: never accept events when no token is configured
        raise HTTPException(503, "Service token not configured")
    if not authorization or not secrets.compare_digest(authorization, f"Bearer {expected}"):
        raise HTTPException(401, "Invalid service token")


async def save_job_to_mongo(job: Job):
    col = jobs_col()
    doc = {
    "_id": str(job.job_id),
    "job_request": {
        "project":        job.job_request.project,
        "model_id":       str(job.job_request.model_id),
        "revision_id":    job.job_request.revision_id,
        "loadcase":       job.job_request.loadcase,
        "job_name":       job.job_request.job_name,
        "solver":         job.job_request.solver,
        "instance":       job.job_request.instance,
        "nodes":          job.job_request.nodes,
        "max_runtime_minutes": job.job_request.max_runtime_minutes,
        "package_sha256": job.job_request.package_sha256,
        "package_s3_uri": job.job_request.package_s3_uri,
        "commit_msg":     job.job_request.commit_msg,
        "commit_at":      job.job_request.commit_at,
        "commit_by":      job.job_request.commit_by,
        "git_pushed":     job.job_request.git_pushed,
        "git_commit_id":  job.job_request.git_commit_id,
        "git_error":      job.job_request.git_error
    },
    "status": job.status,
    "started_by": job.started_by,
    "started_at": job.started_at,
    "stopped_at": job.stopped_at,
    "results_s3_uri": job.results_s3_uri,
    "result_on_s3": job.result_on_s3,
    "cost_est": job.cost_est,
    "cost_actual": job.cost_actual
    }
    await col.insert_one(doc)


async def submit_to_cluster(job: Job) -> None:
    """Runs after Start Sim has returned: hand the job to the cluster and record QUEUED or FAILED."""
    r = job.job_request
    try:
        out = await submit_job(job.job_id, r.package_s3_uri, r.package_sha256,
                               r.nodes, r.max_runtime_minutes)
        event = JobEvent(status="QUEUED", source="backend",
                         slurm_job_id=out if out.isdigit() else None,
                         message=f"submit.sh: {out}")
    except Exception as e:                       # SubmitError or anything unexpected
        logging.exception("HPC submit failed for %s", job.job_id)
        event = JobEvent(status="FAILED", source="backend", message=str(e)[:2000])

    # Same validated transition as events from Slurm/Jenkins
    try:
        await post_job_event(job.job_id, event)
    except HTTPException as e:
        logging.error("Could not record %s for job %s: %s", event.status, job.job_id, e.detail)


async def ensure_completed_manifest(job_id: UUID) -> None:
    """Commit jobs/<job_id>/completed.yaml once. The commit triggers Jenkinsfile.finalize.
    Idempotent: if the commit already exists, do nothing. If the push fails, return 502 so the sender retries."""
    col = jobs_col()
    doc = await col.find_one({"_id": str(job_id)})
    if doc is None:
        raise HTTPException(404, "Job not found")
    if doc.get("completed_commit_id"):
        return  # already committed by an earlier report

    try:
        path = await write_manifest(
            build_completed_manifest(doc), "completed.yaml", "job",
            model_id=doc["job_request"]["model_id"],
            revision_id=doc["job_request"]["revision_id"],
            job_id=str(job_id),
        )
        git_result = await push_to_git(
            path,
            f"Job {job_id} {doc.get('outcome')}",
            doc["job_request"].get("commit_by") or "app-backend",
        )
    except (ValueError, RuntimeError, OSError) as e:
        git_result = {"success": False, "commit_id": None, "error": str(e)}


    if not git_result["success"]:
        logging.error("completed.yaml push failed for %s: %s", job_id, git_result["error"])
        raise HTTPException(502, f"completed.yaml push failed: {git_result['error']}")


    # Only set if still empty ("None" also matches a missing field)
    await col.update_one(
        {"_id": str(job_id), "completed_commit_id": None},
        {"$set": {"completed_commit_id": git_result["commit_id"]}},
    )

# ── Endpoints ──────────────────────────────────────────────────────

@router.get("")
async def get_jobs():
    """Return all jobs, newest first."""
    col  = jobs_col()
    docs = await col.find().sort("started_at", -1).to_list(200)
    return [_clean(d) for d in docs]


@router.post("")
async def create_job(
        background_tasks: BackgroundTasks,
        project_name: str= Form(...),
        model_id:     UUID= Form(...),
        revision_id:  int= Form(...),
        loadcase:     str= Form(...),
        job_name:     str= Form(...),
        solver:       str= Form(...),
        instance:     str= Form(...),        
        nodes:        int= Form(..., gt=0, le=HPC_MAX_NODES),
        max_runtime_minutes: int = Form(..., gt=0, le=JOB_MAX_RUNTIME_LIMIT_MINUTES),
        started_by:   str= Form(...),       
    ):
    """
    Save a new simulation job to MongoDB.
    Job manifest is pushed to Gitlab and infrastructure provisioing is triggered by Jenkins.
    """
    
    # Checks if the model and revision exist and are READY for simulation
    revision = await require_ready_revision(model_id, revision_id)

    job_id  = uuid.uuid4()

    # Create JobRequest object
    job_request = JobRequest(
            project=project_name,
            model_id=model_id,
            revision_id=revision_id,
            loadcase=loadcase,
            job_name=job_name,
            solver=solver,
            instance=instance,
            nodes=nodes,
            max_runtime_minutes=max_runtime_minutes,
            package_sha256=revision["package_sha256"],
            package_s3_uri=revision["package_s3_uri"],
            commit_msg=None,
            commit_at=None,
            commit_by=started_by,
            git_pushed = None,
            git_commit_id = None,
            git_error = None
        )
    job = Job(
        job_id=job_id,
        job_request=job_request,
        started_by=started_by,
        status="PROVISIONING",
        started_at=datetime.now(timezone.utc),
        results_s3_uri=f"s3://{S3_BUCKET_NAME}/results/{job_id}/",
        stopped_at=None,
        cost_est=None,
        cost_actual=None,
    )

    await save_job_to_mongo(job)
    col = jobs_col()

    # 2. Write job.yaml and push it
    try:
        path = await write_manifest(
            build_job_manifest(job), "job.yaml", "job",
            model_id=str(job_request.model_id),
            revision_id=job_request.revision_id,
            job_id=str(job.job_id),
        )
        git_result = await push_to_git(path, f"Start job {job.job_id}", started_by)
    except (ValueError, RuntimeError, OSError) as e:
        git_result = {"success": False, "commit_id": None, "error": str(e)}


    # 3. Push failed: mark the job FAILED and tell the user
    if not git_result["success"]:
        logging.error("GitLab manifest push failed: %s", git_result["error"])
        await col.update_one(
            {"_id": str(job.job_id), "status": "PROVISIONING"},
            {"$set": {"status": "FAILED", "outcome": "FAILURE",
                      "job_request.git_pushed": False,
                      "job_request.git_error": git_result["error"],
                      "updated_at": datetime.now(timezone.utc)}},
        )
        raise HTTPException(502, f"GitLab manifest push failed: {git_result['error']}")

    # 4. Push succeeded: record the commit
    job_request.git_pushed = True
    job_request.git_commit_id = git_result["commit_id"]
    await col.update_one(
        {"_id": str(job.job_id)},
        {"$set": {"job_request.git_pushed": True,
                  "job_request.git_commit_id": git_result["commit_id"]}},
    )

    if HPC_SUBMIT_ENABLED:
        background_tasks.add_task(submit_to_cluster, job)  
    
    # 5. Create response for frontend.
    response = job.model_dump(mode="json")
    response["id"] = response.pop("job_id")
    return response


@router.get("/{job_id}")
async def get_job(job_id: str):
    col = jobs_col()
    doc = await col.find_one({"_id": job_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Job not found")
    return _clean(doc)


@router.post("/{job_id}/events", dependencies=[Depends(require_service_token)])
async def post_job_event(job_id: UUID, event: JobEvent):
    col = jobs_col()
    now = datetime.now(timezone.utc)

    fields: dict = {"status": event.status, "updated_at": now}
    if event.slurm_job_id:
        fields["slurm_job_id"] = event.slurm_job_id
    if event.status == "RUNNING":
        fields["running_at"] = event.occurred_at or now
    if event.status in ("COMPLETED","FAILED"):
        fields["outcome"] = "SUCCESS" if event.status == "COMPLETED" else "FAILURE"
        fields["stopped_at"] = event.occurred_at or now
        if event.exit_code is not None:
            fields["exit_code"] = event.exit_code
    if event.status == "ARCHIVED" and event.result_on_s3 is not None:
        fields["result_on_s3"] = event.result_on_s3

    record = {**event.model_dump(mode="json"), "received_at": now.isoformat()}

    # Atomic, validated transition: only succeeds if the current status is an allowed predecessor
    result = await col.update_one(
        {"_id": str(job_id), "status": {"$in": ALLOWED_PREVIOUS[event.status]}},
        {"$set": fields, "$push": {"events": record}},
    )

    duplicate = False
    if result.modified_count == 0:
        doc = await col.find_one({"_id": str(job_id)}, {"status": 1, "events.status": 1})
        if doc is None:
            raise HTTPException(404, "Job not found")
        already_seen = event.status in {e["status"] for e in doc.get("events", [])}
        if not already_seen:
            raise HTTPException(409, f"Invalid transition {doc['status']} -> {event.status}")
        duplicate = True   # a retry of an event we already applied: accept, change nothing

    # COMPLETED/FAILED trigger finalization. Also on duplicates, so a failed commit is retried.
    if event.status in ("COMPLETED", "FAILED"):
        await ensure_completed_manifest(job_id)

    return {"job_id": str(job_id), "status": event.status, "duplicate": duplicate}
