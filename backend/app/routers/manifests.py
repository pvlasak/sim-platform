# backend/app/routers/manifests.py
"""GitLab manifests that trigger the automation pipelines.

    check.yaml      -> checker pipeline       models/<model_id>/revisions/<revision_id>/check.yaml
    job.yaml        -> Jenkinsfile.sim        jobs/<job_id>/job.yaml
    completed.yaml  -> Jenkinsfile.finalize   jobs/<job_id>/completed.yaml

Manifests trigger work; they are not status records. MongoDB holds the lifecycle state.
The builders below define the contract with the pipelines: change fields here only
together with the pipeline that reads them.
"""
import os
from typing import Literal
import yaml

from ..git import GIT_REPO_PATH, ensure_cloned


ManifestKey = Literal["check", "job"]

CHECK_MANIFEST = "check.yaml"
JOB_MANIFEST = "job.yaml"
COMPLETED_MANIFEST = "completed.yaml"


# ── Builders: manifest content ─────────────────────────────────────
def build_check_manifest(run) -> dict:
    """check.yaml: which immutable revision the checker must check, and under which run ID."""
    return {
        "checker_run_id": str(run.checker_run_id),
        "model_id": str(run.model_id),
        "revision_id": run.revision_id,
        "package_sha256": run.package_sha256,
        "package_s3_uri": run.package_s3_uri,
    }


def build_job_manifest(job) -> dict:
    """job.yaml: the job, the exact model revision it uses, and its simulation configuration."""
    r = job.job_request
    return {
        "job_id": str(job.job_id),
        "project": r.project,
        "model_id": str(r.model_id),
        "revision_id": r.revision_id,
        "package_sha256": r.package_sha256,
        "package_s3_uri": r.package_s3_uri,
        "results_s3_uri": job.results_s3_uri,
        "loadcase": r.loadcase,
        "job_name": r.job_name,
        "solver": r.solver,
        "instance": r.instance,
        "nodes": r.nodes,
        "max_runtime_minutes": r.max_runtime_minutes,
        "started_by": job.started_by
    }


def build_completed_manifest(job_doc: dict) -> dict:
    """completed.yaml: the simulation has ended; finalize must verify results and destroy the cluster."""
    return {
        "job_id": job_doc["_id"],
        "model_id": job_doc["job_request"]["model_id"],
        "revision_id": job_doc["job_request"]["revision_id"],
        "outcome": job_doc.get("outcome"),            # SUCCESS | FAILURE
        "exit_code": job_doc.get("exit_code"),
        "results_s3_uri": job_doc.get("results_s3_uri"),
    }


# ── Location in the repo ───────────────────────────────────────────
def manifest_dir(
    git_repo_key: ManifestKey,
    model_id: str,
    revision_id: int,
    job_id: str | None = None,
    checker_run_id: str | None = None,
) -> str:
    """Relative directory of a manifest inside the repo. Raises ValueError on invalid input."""
    if git_repo_key == "check":
        if not checker_run_id:
            raise ValueError("checker_run_id is required for a check manifest")
        return f"models/{model_id}/revisions/{revision_id}"
    if git_repo_key == "job":
        if not job_id:
            raise ValueError("job_id is required for a job manifest")
        return f"jobs/{job_id}"
    raise ValueError(f"Invalid manifest key: {git_repo_key!r}. Expected 'check' or 'job'.")


# ── Writing ────────────────────────────────────────────────────────
async def write_manifest(
    data: dict,
    file_name: str,
    git_repo_key: ManifestKey,
    model_id: str,
    revision_id: int,
    job_id: str | None = None,
    checker_run_id: str | None = None,
) -> str:
    """Write `data` as YAML into the local repo clone.

    Returns the path relative to the repo root, ready for push_to_git().
    Raises ValueError (invalid input) or RuntimeError (repo not available).
    """
    await ensure_cloned()
    relative_dir = manifest_dir(git_repo_key, str(model_id), revision_id,
                                str(job_id) if job_id else None,
                                str(checker_run_id) if checker_run_id else None)
    relative_path = os.path.join(relative_dir, os.path.basename(file_name))
    target_path = os.path.join(GIT_REPO_PATH, relative_path)

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    with open(target_path, "w") as f:
        yaml.safe_dump(data, f, sort_keys=False)
    return relative_path