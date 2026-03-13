"""
push_memory_metrics.py
=======================
Run this ON your EC2 instance to push memory metrics to CloudWatch.
This is the lightweight alternative to installing the full CloudWatch Agent.

The dashboard's memory widget reads from the CWAgent namespace —
this script pushes to that same namespace so the widget shows data.

Usage (on your EC2 instance):
  pip install boto3 psutil
  python push_memory_metrics.py                   # push once
  python push_memory_metrics.py --loop 60         # push every 60 seconds
  python push_memory_metrics.py --instance-id i-abc123  # explicit instance ID
"""

import argparse
import boto3
import json
import time
import os
import platform

try:
    import psutil
except ImportError:
    print("ERROR: psutil not installed. Run: pip install psutil")
    raise

REGION    = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
NAMESPACE = "CWAgent"   # same namespace the dashboard reads from


def get_instance_id() -> str:
    """
    Fetches the instance ID from EC2 instance metadata service (IMDS).
    Only works when running ON an EC2 instance.

    What you're learning:
    - EC2 instances have a special metadata URL (169.254.169.254)
    - IMDSv2 requires a token first (more secure than IMDSv1)
    - Falls back to a manual value if not on EC2
    """
    import urllib.request

    try:
        # IMDSv2: get a token first
        token_req = urllib.request.Request(
            "http://169.254.169.254/latest/api/token",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "21600"},
            method="PUT",
        )
        token = urllib.request.urlopen(token_req, timeout=2).read().decode()

        # Use token to get instance ID
        id_req = urllib.request.Request(
            "http://169.254.169.254/latest/meta-data/instance-id",
            headers={"X-aws-ec2-metadata-token": token},
        )
        return urllib.request.urlopen(id_req, timeout=2).read().decode()

    except Exception:
        # Not on EC2 — return a placeholder for local testing
        return os.environ.get("INSTANCE_ID", "i-local-test")


def collect_metrics(instance_id: str) -> list[dict]:
    """
    Collects system metrics using psutil and formats them for CloudWatch.

    Returns a list of MetricData dicts ready for put_metric_data().
    """
    mem  = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage("/")
    cpu  = psutil.cpu_percent(interval=1)

    # Shared dimensions — every metric tagged with instance ID
    dims = [{"Name": "InstanceId", "Value": instance_id}]

    return [
        # Memory — matches what the dashboard widget expects
        {
            "MetricName": "mem_used_percent",
            "Dimensions": dims,
            "Value":      mem.percent,
            "Unit":       "Percent",
        },
        {
            "MetricName": "mem_used",
            "Dimensions": dims,
            "Value":      mem.used / (1024 ** 2),  # bytes → MB
            "Unit":       "Megabytes",
        },
        {
            "MetricName": "mem_available",
            "Dimensions": dims,
            "Value":      mem.available / (1024 ** 2),
            "Unit":       "Megabytes",
        },
        # Swap
        {
            "MetricName": "swap_used_percent",
            "Dimensions": dims,
            "Value":      swap.percent,
            "Unit":       "Percent",
        },
        # Disk
        {
            "MetricName": "disk_used_percent",
            "Dimensions": dims + [{"Name": "path", "Value": "/"}],
            "Value":      disk.percent,
            "Unit":       "Percent",
        },
        # CPU (redundant with AWS/EC2 but useful for cross-checking)
        {
            "MetricName": "cpu_usage_active",
            "Dimensions": dims,
            "Value":      cpu,
            "Unit":       "Percent",
        },
    ]


def push_metrics(cw_client, instance_id: str) -> None:
    """Push one batch of metrics to CloudWatch."""
    metrics = collect_metrics(instance_id)

    # CloudWatch accepts max 1000 metrics per put_metric_data call
    # Batch into groups of 20 (well within limits)
    batch_size = 20
    for i in range(0, len(metrics), batch_size):
        batch = metrics[i:i + batch_size]
        cw_client.put_metric_data(Namespace=NAMESPACE, MetricData=batch)

    mem = psutil.virtual_memory()
    print(
        f"[{time.strftime('%H:%M:%S')}] "
        f"Pushed {len(metrics)} metrics — "
        f"CPU: {psutil.cpu_percent()}%  "
        f"MEM: {mem.percent}%  "
        f"({mem.used // 1024 // 1024}MB / {mem.total // 1024 // 1024}MB)"
    )


def main():
    p = argparse.ArgumentParser(description="Push memory metrics to CloudWatch")
    p.add_argument("--instance-id", help="EC2 instance ID (auto-detected if on EC2)")
    p.add_argument("--loop",        type=int, help="Push every N seconds (omit for single push)")
    p.add_argument("--region",      default=REGION)
    args = p.parse_args()

    instance_id = args.instance_id or get_instance_id()
    cw = boto3.client("cloudwatch", region_name=args.region)

    print(f"Instance : {instance_id}")
    print(f"Region   : {args.region}")
    print(f"Namespace: {NAMESPACE}")
    print()

    if args.loop:
        print(f"Pushing metrics every {args.loop}s. Ctrl+C to stop.\n")
        while True:
            push_metrics(cw, instance_id)
            time.sleep(args.loop)
    else:
        push_metrics(cw, instance_id)
        print("Done. Metrics will appear in CloudWatch within ~1 minute.")


if __name__ == "__main__":
    main()