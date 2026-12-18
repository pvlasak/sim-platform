# backend/app/hpc.py
"""Submit simulation jobs to the HPC cluster through AWS SSM.

The backend runs one command on the head node:
    sudo -u ec2-user <HPC_SUBMIT_SCRIPT> <job_id> <package_s3_uri> <package_sha256> <nodes> <max_runtime_minutes>
submit.sh forwards these values to the Slurm queue with sbatch.
"""
import asyncio
from uuid import UUID

import boto3
from botocore.exceptions import BotoCoreError, ClientError, WaiterError

from .config import AWS_REGION, HPC_CLUSTER_NAME, HPC_SUBMIT_SCRIPT

class SubmitError(RuntimeError):
    """Submitting the job to the cluster failed."""


def _find_head_node(ec2) -> str:
    """Return the instance ID of the running head node of HPC_CLUSTER_NAME."""
    res = ec2.describe_instances(Filters=[
        {"Name": "tag:parallelcluster:cluster-name", "Values": [HPC_CLUSTER_NAME]},
        {"Name": "tag:parallelcluster:node-type", "Values": ["HeadNode"]},
        {"Name": "instance-state-name", "Values": ["running"]},
    ])
    for reservation in res["Reservations"]:
        for instance in reservation["Instances"]:
            return instance["InstanceId"]          # first (and only) head node
    raise SubmitError(f"No running head node for cluster {HPC_CLUSTER_NAME}")


def _submit_blocking(job_id: str, package_s3_uri: str, package_sha256: str,
                     nodes: int, max_runtime_minutes: int) -> str:
    """Run submit.sh on the head node and return its output (the Slurm job ID).
    Blocking: called through asyncio.to_thread()."""
    ec2 = boto3.client("ec2", region_name=AWS_REGION)
    ssm = boto3.client("ssm", region_name=AWS_REGION)

    try:
        head_id = _find_head_node(ec2)

        command = (f"sudo -u ec2-user {HPC_SUBMIT_SCRIPT} "
                   f"{job_id} {package_s3_uri} {package_sha256} {nodes} {max_runtime_minutes}")


       # Hand the command to SSM; it returns immediately with a command ID
        response = ssm.send_command(
            InstanceIds=[head_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": [command]},
        )
        command_id = response["Command"]["CommandId"]
        
        # Wait until submit.sh has finished: check every 2 s, give up after 60 s
        try:
            ssm.get_waiter("command_executed").wait(
                CommandId=command_id,
                InstanceId=head_id,
                WaiterConfig={"Delay": 2, "MaxAttempts": 30},
            )
        except WaiterError:
            pass  # failed or timed out; the invocation below says which

        inv = ssm.get_command_invocation(CommandId=command_id, InstanceId=head_id)

    except (BotoCoreError, ClientError) as e:
            raise SubmitError(f"AWS error while submitting: {e}") from e

    if inv["Status"] != "Success":
        error = inv.get("StandardErrorContent", "").strip()[:500]
        raise SubmitError(f"submit.sh {inv['Status']}: {error}")

    return inv["StandardOutputContent"].strip()   


async def submit_job(job_id: UUID, package_s3_uri: str, package_sha256: str,
                     nodes: int, max_runtime_minutes: int) -> str:
    """Submit a job to the cluster. Returns submit.sh output. Raises SubmitError.
    boto3 blocks, so it runs in a worker thread and the server stays responsive."""
    return await asyncio.to_thread(
        _submit_blocking, str(job_id), package_s3_uri, package_sha256,
        nodes, max_runtime_minutes,
    )