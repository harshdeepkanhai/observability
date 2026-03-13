# CloudWatch Dashboard — EC2 CPU & Memory

Programmatically builds and maintains a CloudWatch dashboard showing
EC2 CPU, memory, network, and disk metrics for your entire fleet.

## Files

```
cloudwatch_dashboard/
├── cloudwatch_dashboard.py   # main builder — discovers instances, creates dashboard
├── push_memory_metrics.py    # run ON your EC2 to push memory data
├── update_dashboard.py       # refresher — call on a schedule to keep dashboard current
└── README.md
```

## Quickstart

```bash
pip install boto3 psutil

# See what the dashboard JSON looks like without touching AWS
python cloudwatch_dashboard.py --dry-run

# Create the dashboard for all running instances
python cloudwatch_dashboard.py

# Create for specific instances only
python cloudwatch_dashboard.py --instances i-abc123 i-def456

# Filter by Environment tag
python cloudwatch_dashboard.py --env production

# Include SNS alerts wired to alarms
python cloudwatch_dashboard.py --sns-arn arn:aws:sns:us-east-1:123:my-topic
```

## Memory Metrics Setup

Standard EC2 metrics (AWS/EC2 namespace) do NOT include memory.
Run this on each EC2 instance to push memory data:

```bash
# On your EC2 instance
pip install boto3 psutil

# Push once
python push_memory_metrics.py

# Push every 60 seconds (run as a background service)
python push_memory_metrics.py --loop 60
```

## IAM Permissions Required

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "ec2:DescribeInstances",
        "cloudwatch:PutDashboard",
        "cloudwatch:GetDashboard",
        "cloudwatch:PutMetricData",
        "cloudwatch:PutMetricAlarm",
        "cloudwatch:DescribeAlarms"
      ],
      "Resource": "*"
    }
  ]
}
```

## Dashboard Widgets

| Widget | Metric | Source |
|--------|--------|--------|
| CPU strip | CPUUtilization | AWS/EC2 (built-in) |
| CPU line chart | CPUUtilization + fleet avg | AWS/EC2 (built-in) |
| Memory line chart | mem_used_percent | CWAgent (requires push_memory_metrics.py) |
| Network | NetworkIn / NetworkOut | AWS/EC2 (built-in) |
| Disk | DiskReadOps / DiskWriteOps | AWS/EC2 (built-in) |
| Alarm summary | CPU > 85% alarms | CloudWatch Alarms |
| Instance table | Inventory markdown | Static text |

## Keep Dashboard Current (cron)

```bash
# Refresh every 30 minutes to pick up new/terminated instances
*/30 * * * * cd /opt/cloudsentinel && python update_dashboard.py >> /var/log/dashboard-update.log 2>&1
```