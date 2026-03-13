"""
update_dashboard.py
====================
Refreshes an existing CloudWatch dashboard — adds new instances,
removes terminated ones, updates the timestamp.

Schedule this via cron or EventBridge to keep the dashboard current:
  */30 * * * *  python /opt/cloudsentinel/update_dashboard.py

Or add it to your Lambda orchestrator as a periodic task.
"""

import boto3
import json
import sys
from datetime import datetime

# Import builders from the main module
sys.path.insert(0, ".")
from cloudwatch_dashboard import (
    get_instances,
    build_dashboard,
    publish_dashboard,
    DASHBOARD_NAME,
    REGION,
)


def get_existing_dashboard(cw_client, name: str) -> dict | None:
    """Fetch and parse an existing dashboard's JSON body."""
    try:
        resp = cw_client.get_dashboard(DashboardName=name)
        return json.loads(resp["DashboardBody"])
    except cw_client.exceptions.ResourceNotFound:
        return None


def diff_instances(old_widgets: list, current_instances: list[dict]) -> dict:
    """
    Compares current instances against what's in the dashboard.
    Returns a dict with 'added' and 'removed' instance IDs.
    """
    # Extract instance IDs currently in the dashboard
    dashboard_ids = set()
    for widget in old_widgets:
        props = widget.get("properties", {})
        for metric in props.get("metrics", []):
            if isinstance(metric, list) and len(metric) >= 4:
                if metric[0] == "AWS/EC2" and metric[2] == "InstanceId":
                    dashboard_ids.add(metric[3])

    current_ids = {inst["id"] for inst in current_instances}

    return {
        "added":   current_ids - dashboard_ids,
        "removed": dashboard_ids - current_ids,
    }


def main():
    ec2 = boto3.client("ec2",        region_name=REGION)
    cw  = boto3.client("cloudwatch", region_name=REGION)

    print(f"[1/4] Fetching current instances...")
    instances = get_instances(ec2)
    print(f"  Running instances: {len(instances)}")

    print(f"\n[2/4] Loading existing dashboard: {DASHBOARD_NAME}")
    existing = get_existing_dashboard(cw, DASHBOARD_NAME)

    if existing:
        changes = diff_instances(existing["widgets"], instances)
        if changes["added"]:
            print(f"  New instances to add   : {changes['added']}")
        if changes["removed"]:
            print(f"  Stale instances removed: {changes['removed']}")
        if not changes["added"] and not changes["removed"]:
            print("  No instance changes detected — refreshing timestamp only")
    else:
        print("  Dashboard not found — creating fresh")

    print(f"\n[3/4] Rebuilding dashboard...")
    body = build_dashboard(instances)
    print(f"  Widgets: {len(body['widgets'])}")

    print(f"\n[4/4] Publishing...")
    url = publish_dashboard(cw, DASHBOARD_NAME, body)
    print(f"\n✓ Dashboard updated: {url}")


if __name__ == "__main__":
    main()