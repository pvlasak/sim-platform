#!/usr/bin/env python3
"""Print a cluster job event as JSON.

usage: make_event.py <status> <slurm_job_id> [message] [exit_code]
"""
import json
import sys

MAX_MESSAGE = 2000  # backend JobEvent.message max_length


def make_event(status: str, slurm_job_id: str,
               message: str = "", exit_code: str = "") -> dict:
    event = {"status": status, "source": "slurm", "slurm_job_id": slurm_job_id}
    if message:
        event["message"] = message[-MAX_MESSAGE:]
    if exit_code:
        event["exit_code"] = int(exit_code)
    return event


if __name__ == "__main__":
    print(json.dumps(make_event(*sys.argv[1:5])))