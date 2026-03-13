"""
cloudwatch_dashboard.py
========================
Programmatically creates a CloudWatch dashboard with widgets for:
  - EC2 CPU Utilization (per instance + fleet average)
  - EC2 Memory Utilization (via CloudWatch Agent custom metrics)
  - Network In/Out
  - Disk Read/Write
  - Instance count summary (alarm widget)

Usage:
  python cloudwatch_dashboard.py                          # auto-discovers all EC2 instances
  python cloudwatch_dashboard.py --instances i-abc i-def  # specific instances
  python cloudwatch_dashboard.py --env prod               # tag-filtered instances
  python cloudwatch_dashboard.py --dry-run                # print JSON, don't create
"""

import argparse
import boto3
import json
import sys
from datetime import datetime
from typing import Optional


# ─── CONFIGURATION ────────────────────────────────────────────────────────────

REGION         = "us-east-1"
DASHBOARD_NAME = "CloudSentinel-EC2-Overview"

# CloudWatch Agent pushes memory metrics under this namespace
# (standard EC2 metrics don't include memory — agent is required)
CW_AGENT_NAMESPACE = "CWAgent"
EC2_NAMESPACE      = "AWS/EC2"

# Dashboard layout constants (CloudWatch grid is 24 units wide)
GRID_WIDTH  = 24
WIDGET_H    = 6   # height in grid units


# ─── STEP 1: DISCOVER EC2 INSTANCES ───────────────────────────────────────────

def get_instances(
    ec2_client,
    instance_ids: Optional[list[str]] = None,
    env_tag: Optional[str] = None,
) -> list[dict]:
    """
    Returns a list of running EC2 instances with their ID, name, and type.
    Filters by specific IDs or Environment tag if provided.

    What you're learning:
    - Paginators handle accounts with >1000 instances automatically
    - Tag filtering happens server-side (faster than filtering in Python)
    - .get() with a default avoids KeyError on missing tags
    """
    filters = [{"Name": "instance-state-name", "Values": ["running"]}]

    if env_tag:
        filters.append({"Name": "tag:Environment", "Values": [env_tag]})

    kwargs = {"Filters": filters}
    if instance_ids:
        kwargs["InstanceIds"] = instance_ids

    paginator = ec2_client.get_paginator("describe_instances")
    instances = []

    for page in paginator.paginate(**kwargs):
        for reservation in page["Reservations"]:
            for inst in reservation["Instances"]:
                tags  = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
                name  = tags.get("Name", inst["InstanceId"])
                instances.append({
                    "id":   inst["InstanceId"],
                    "name": name,
                    "type": inst["InstanceType"],
                    "az":   inst["Placement"]["AvailabilityZone"],
                    "tags": tags,
                })

    return instances


# ─── STEP 2: WIDGET BUILDER FUNCTIONS ─────────────────────────────────────────
# Each function returns a CloudWatch dashboard widget dict.
# Widgets are positioned on a 24-unit-wide grid using x, y, width, height.

def make_text_widget(title: str, markdown: str, x: int, y: int, w: int, h: int = 2) -> dict:
    """A markdown text widget — used for section headers."""
    return {
        "type": "text",
        "x": x, "y": y, "width": w, "height": h,
        "properties": {"markdown": markdown},
    }


def make_cpu_widget(instances: list[dict], x: int, y: int, w: int) -> dict:
    """
    Line chart showing CPU utilization for each instance + fleet average.

    Metric format: [Namespace, MetricName, DimensionName, DimensionValue, {options}]
    The last dict controls rendering: label, color, stat, period.
    """
    # One metric per instance
    metrics = []
    for inst in instances:
        metrics.append([
            EC2_NAMESPACE,
            "CPUUtilization",
            "InstanceId", inst["id"],
            {
                "label": f"{inst['name']} ({inst['id']})",
                "stat":  "Average",
            }
        ])

    # Fleet average as a bold line (expression-based metric math)
    if len(instances) > 1:
        metrics.append([
            {
                "expression": f"AVG([{','.join(f'm{i}' for i in range(len(instances)))}])",
                "label":      "Fleet Average",
                "color":      "#ff7f0e",  # orange — stands out
                "id":         "fleet_avg",
            }
        ])
        # Give each instance metric an id for the expression to reference
        for i, m in enumerate(metrics[:-1]):
            m[-1]["id"] = f"m{i}"
            m[-1]["visible"] = True

    return {
        "type": "metric",
        "x": x, "y": y, "width": w, "height": WIDGET_H,
        "properties": {
            "title":   "CPU Utilization (%)",
            "view":    "timeSeries",
            "stacked": False,
            "metrics": metrics,
            "period":  300,
            "yAxis":   {"left": {"min": 0, "max": 100}},
            "annotations": {
                "horizontal": [
                    {
                        "label": "High CPU threshold",
                        "value": 85,
                        "color": "#d62728",  # red threshold line
                    }
                ]
            },
        },
    }


def make_memory_widget(instances: list[dict], x: int, y: int, w: int) -> dict:
    """
    Memory utilization from CloudWatch Agent (custom namespace).

    NOTE: Memory metrics only appear if the CloudWatch Agent is installed
    on the instance. The metric name differs by OS:
      - Linux:   mem_used_percent
      - Windows: Memory % Committed Bytes In Use
    """
    metrics = []
    for inst in instances:
        # Linux CloudWatch Agent metric
        metrics.append([
            CW_AGENT_NAMESPACE,
            "mem_used_percent",
            "InstanceId", inst["id"],
            {
                "label": f"{inst['name']} ({inst['id']})",
                "stat":  "Average",
            }
        ])

    return {
        "type": "metric",
        "x": x, "y": y, "width": w, "height": WIDGET_H,
        "properties": {
            "title":   "Memory Utilization (%) — requires CloudWatch Agent",
            "view":    "timeSeries",
            "stacked": False,
            "metrics": metrics,
            "period":  300,
            "yAxis":   {"left": {"min": 0, "max": 100}},
            "annotations": {
                "horizontal": [
                    {"label": "High memory threshold", "value": 80, "color": "#d62728"}
                ]
            },
        },
    }


def make_network_widget(instances: list[dict], x: int, y: int, w: int) -> dict:
    """Network In + Network Out as a stacked area chart."""
    metrics = []
    for inst in instances:
        for direction in ("NetworkIn", "NetworkOut"):
            metrics.append([
                EC2_NAMESPACE, direction,
                "InstanceId", inst["id"],
                {"label": f"{inst['name']} {direction}", "stat": "Sum"},
            ])

    return {
        "type": "metric",
        "x": x, "y": y, "width": w, "height": WIDGET_H,
        "properties": {
            "title":   "Network In / Out (bytes)",
            "view":    "timeSeries",
            "stacked": True,
            "metrics": metrics,
            "period":  300,
        },
    }


def make_disk_widget(instances: list[dict], x: int, y: int, w: int) -> dict:
    """Disk Read + Write Ops."""
    metrics = []
    for inst in instances:
        for op in ("DiskReadOps", "DiskWriteOps"):
            metrics.append([
                EC2_NAMESPACE, op,
                "InstanceId", inst["id"],
                {"label": f"{inst['name']} {op}", "stat": "Sum"},
            ])

    return {
        "type": "metric",
        "x": x, "y": y, "width": w, "height": WIDGET_H,
        "properties": {
            "title":   "Disk Read / Write Operations",
            "view":    "timeSeries",
            "stacked": False,
            "metrics": metrics,
            "period":  300,
        },
    }


def make_cpu_heatmap_widget(instances: list[dict], x: int, y: int, w: int) -> dict:
    """
    Single-stat widgets for each instance showing current CPU.
    Shows as a number — useful for at-a-glance fleet health.
    """
    # Each instance gets a small single-value widget
    # We'll place them in a row, splitting the width evenly
    per_widget_w = max(3, w // len(instances)) if instances else w

    widgets = []
    for i, inst in enumerate(instances):
        col_x = x + (i * per_widget_w)
        widgets.append({
            "type": "metric",
            "x": col_x, "y": y, "width": per_widget_w, "height": 3,
            "properties": {
                "title":   inst["name"],
                "view":    "singleValue",
                "metrics": [[
                    EC2_NAMESPACE, "CPUUtilization",
                    "InstanceId", inst["id"],
                    {"stat": "Average", "period": 300, "label": "CPU %"},
                ]],
                "setPeriodToTimeRange": False,
            },
        })

    return widgets   # returns a list, not a single widget


def make_alarm_widget(alarm_names: list[str], x: int, y: int, w: int) -> dict:
    """
    Alarm status widget — shows OK/ALARM/INSUFFICIENT_DATA at a glance.
    Great for the top of a dashboard as an executive summary.
    """
    return {
        "type": "alarm",
        "x": x, "y": y, "width": w, "height": 4,
        "properties": {
            "title":  "Active Alarms",
            "alarms": alarm_names,
        },
    }


def make_instance_table_widget(instances: list[dict], x: int, y: int, w: int) -> dict:
    """Text widget showing instance inventory as a markdown table."""
    rows = ["| Instance ID | Name | Type | AZ |", "|---|---|---|---|"]
    for inst in instances:
        rows.append(
            f"| `{inst['id']}` | {inst['name']} | {inst['type']} | {inst['az']} |"
        )

    return make_text_widget(
        title="Instance Inventory",
        markdown="\n".join([
            "## Instance Inventory",
            f"*{len(instances)} running instances · Updated: "
            f"{datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}*",
            "",
        ] + rows),
        x=x, y=y, w=w, h=len(instances) + 4,
    )


# ─── STEP 3: ASSEMBLE THE DASHBOARD ───────────────────────────────────────────

def build_dashboard(instances: list[dict], alarm_arns: list[str] = None) -> dict:
    """
    Lays out all widgets on the CloudWatch grid.

    Grid rules:
    - Total width = 24 units
    - x + width must not exceed 24
    - y is the row position — widgets stack vertically
    - CloudWatch auto-wraps if widgets overflow the row

    What you're learning:
    - Building a complex nested dict structure
    - Using a running `y` cursor to stack rows cleanly
    - Separating widget creation (functions above) from layout (here)
    """
    widgets = []
    y = 0  # current vertical position cursor

    # ── Row 0: Dashboard title ─────────────────────────────────────────────────
    widgets.append(make_text_widget(
        title="header",
        markdown=(
            f"# 🛡️ CloudSentinel — EC2 Fleet Overview\n"
            f"**Region:** {REGION} · "
            f"**Instances:** {len(instances)} · "
            f"**Generated:** {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}"
        ),
        x=0, y=y, w=GRID_WIDTH, h=2,
    ))
    y += 2

    # ── Row 1: Alarm summary (if alarms provided) ──────────────────────────────
    if alarm_arns:
        widgets.append(make_alarm_widget(alarm_arns, x=0, y=y, w=GRID_WIDTH))
        y += 4

    # ── Row 2: CPU single-value strip (one box per instance) ──────────────────
    widgets.append(make_text_widget(
        title="cpu-strip-header",
        markdown="### Current CPU per Instance",
        x=0, y=y, w=GRID_WIDTH, h=1,
    ))
    y += 1

    cpu_boxes = make_cpu_heatmap_widget(instances, x=0, y=y, w=GRID_WIDTH)
    widgets.extend(cpu_boxes)
    y += 3

    # ── Row 3: CPU line chart (left) + Memory line chart (right) ──────────────
    widgets.append(make_text_widget(
        title="metrics-header",
        markdown="### Time-Series Metrics",
        x=0, y=y, w=GRID_WIDTH, h=1,
    ))
    y += 1

    half = GRID_WIDTH // 2   # 12 units each
    widgets.append(make_cpu_widget(instances,    x=0,    y=y, w=half))
    widgets.append(make_memory_widget(instances, x=half, y=y, w=half))
    y += WIDGET_H

    # ── Row 4: Network (left) + Disk (right) ──────────────────────────────────
    widgets.append(make_network_widget(instances, x=0,    y=y, w=half))
    widgets.append(make_disk_widget(instances,    x=half, y=y, w=half))
    y += WIDGET_H

    # ── Row 5: Instance inventory table ───────────────────────────────────────
    table = make_instance_table_widget(instances, x=0, y=y, w=GRID_WIDTH)
    widgets.append(table)

    return {"widgets": widgets}


# ─── STEP 4: CREATE CLOUDWATCH ALARMS (optional but recommended) ──────────────

def create_cpu_alarms(cw_client, instances: list[dict], sns_topic_arn: str = None) -> list[str]:
    """
    Creates a CloudWatch Alarm for each instance's CPU.
    Returns list of alarm ARNs to feed into the alarm widget.

    What you're learning:
    - put_metric_alarm is idempotent — safe to call on existing alarms
    - AlarmActions connects an alarm to SNS for notifications
    - treat_missing_data="notBreaching" avoids false alarms on stopped instances
    """
    alarm_arns = []
    for inst in instances:
        alarm_name = f"CloudSentinel-CPU-High-{inst['id']}"

        kwargs = dict(
            AlarmName=alarm_name,
            AlarmDescription=f"CPU > 85% on {inst['name']} ({inst['id']})",
            MetricName="CPUUtilization",
            Namespace=EC2_NAMESPACE,
            Dimensions=[{"Name": "InstanceId", "Value": inst["id"]}],
            Period=300,
            EvaluationPeriods=2,         # must breach for 2 consecutive periods
            Threshold=85.0,
            ComparisonOperator="GreaterThanThreshold",
            Statistic="Average",
            TreatMissingData="notBreaching",
        )

        if sns_topic_arn:
            kwargs["AlarmActions"] = [sns_topic_arn]
            kwargs["OKActions"]    = [sns_topic_arn]

        cw_client.put_metric_alarm(**kwargs)

        # Fetch the alarm ARN (needed for the alarm widget)
        resp = cw_client.describe_alarms(AlarmNames=[alarm_name])
        if resp["MetricAlarms"]:
            alarm_arns.append(resp["MetricAlarms"][0]["AlarmArn"])

        print(f"  ✓ Alarm: {alarm_name}")

    return alarm_arns


# ─── STEP 5: PUBLISH THE DASHBOARD ────────────────────────────────────────────

def publish_dashboard(cw_client, name: str, body: dict) -> str:
    """
    Calls put_dashboard — creates or fully replaces the dashboard.
    Returns the console URL.
    """
    cw_client.put_dashboard(
        DashboardName=name,
        DashboardBody=json.dumps(body),
    )
    return (
        f"https://console.aws.amazon.com/cloudwatch/home"
        f"?region={REGION}#dashboards:name={name}"
    )


# ─── MAIN ─────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Build a CloudWatch EC2 dashboard")
    p.add_argument("--instances", nargs="+", help="Specific instance IDs")
    p.add_argument("--env",       help="Filter by Environment tag value")
    p.add_argument("--name",      default=DASHBOARD_NAME, help="Dashboard name")
    p.add_argument("--sns-arn",   help="SNS topic ARN for alarm notifications")
    p.add_argument("--dry-run",   action="store_true", help="Print JSON only, no AWS calls")
    p.add_argument("--region",    default=REGION, help="AWS region")
    return p.parse_args()


def main():
    args = parse_args()

    ec2 = boto3.client("ec2",        region_name=args.region)
    cw  = boto3.client("cloudwatch", region_name=args.region)

    # ── 1. Discover instances ──────────────────────────────────────────────────
    print(f"\n[1/4] Discovering EC2 instances in {args.region}...")
    instances = get_instances(ec2, args.instances, args.env)

    if not instances:
        print("No running instances found. Exiting.")
        print("Tip: launch a t2.micro and try again, or use --instances i-xxxx")
        sys.exit(0)

    print(f"  Found {len(instances)} instance(s):")
    for inst in instances:
        print(f"    {inst['id']}  {inst['name']:<30}  {inst['type']}")

    # ── 2. Create alarms ───────────────────────────────────────────────────────
    alarm_arns = []
    if not args.dry_run:
        print(f"\n[2/4] Creating CloudWatch CPU alarms...")
        alarm_arns = create_cpu_alarms(cw, instances, args.sns_arn)

    # ── 3. Build dashboard JSON ────────────────────────────────────────────────
    print(f"\n[3/4] Building dashboard layout...")
    dashboard_body = build_dashboard(instances, alarm_arns)
    print(f"  Widgets: {len(dashboard_body['widgets'])}")

    if args.dry_run:
        print("\n── DRY RUN: Dashboard JSON ──────────────────────────────────")
        print(json.dumps(dashboard_body, indent=2))
        return

    # ── 4. Publish ─────────────────────────────────────────────────────────────
    print(f"\n[4/4] Publishing dashboard: {args.name}...")
    url = publish_dashboard(cw, args.name, dashboard_body)

    print(f"\n✓ Dashboard created successfully!")
    print(f"  Name   : {args.name}")
    print(f"  URL    : {url}")
    print(f"  Widgets: {len(dashboard_body['widgets'])}")
    print()


if __name__ == "__main__":
    main()