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