# backend/app/config.py
"""All backend settings, read once from environment variables.

Values come from docker-compose (.env) locally and from ConfigMap/Secret on EKS.
Application code imports from here and never calls os.getenv itself.
"""
import os

# Storage. S3_ENDPOINT_URL is set only for S3-compatible services (MinIO);
# empty or unset means real AWS S3 (boto3 picks the regional endpoint).
S3_ENDPOINT_URL: str | None = os.getenv("S3_ENDPOINT_URL") or None
S3_BUCKET_NAME: str = os.getenv("S3_BUCKET_NAME", "sim-app-models")
AWS_REGION: str = os.getenv("AWS_REGION", "eu-central-1")
# Simulation jobs. The watchdog treats a job running longer than its max_runtime_minutes as overdue.
JOB_MAX_RUNTIME_LIMIT_MINUTES: int = int(os.getenv("JOB_MAX_RUNTIME_LIMIT_MINUTES", "1440"))
HPC_MAX_NODES: int = int(os.getenv("HPC_MAX_NODES", "1"))
HPC_CLUSTER_NAME: str = os.getenv("HPC_CLUSTER_NAME", "Cluster01")
HPC_SUBMIT_SCRIPT: str = os.getenv("HPC_SUBMIT_SCRIPT", "/shared/scripts/submit.sh")
HPC_SUBMIT_ENABLED: bool = os.getenv("HPC_SUBMIT_ENABLED", "true").lower() == "true"
