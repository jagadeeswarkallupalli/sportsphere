# SportSphere: Cloud-Based Sports Event Management and Ticketing Platform

## 1. Project Overview

**SportSphere** is a cloud-native sports event management, stadium seat-tier booking, gate check-in, and real-time notification platform built with **Python**, **Flask**, **Boto3**, **Amazon DynamoDB**, **Amazon SNS**, **Amazon EC2**, and **AWS IAM Roles**.

The platform supports two cleanly separated runtime modes:
- **AWS Cloud Mode:** Uses Boto3's default credential provider chain (EC2 IAM Instance Profile) to persist events, bookings, and notification logs in Amazon DynamoDB and dispatch live alerts via Amazon SNS.
- **Local Demo Mode:** Automatically activates when AWS credentials or DynamoDB tables are unavailable locally, persisting all records across restarts in `instance/demo_data.json` and simulating Amazon SNS deliveries with structured message logs.

---

## 2. Problem Statement

As sports events grow in scale and complexity, managing registrations, ticket sales, and event logistics manually becomes error-prone and inefficient. Traditional local setups struggle with peak match-day traffic, lack real-time spectator alerts, and introduce security and deployment bottlenecks. SportSphere automates seat-tier reservations, enforces optimistic concurrency checks to avoid overselling, secures AWS API access through least-privilege IAM instance profiles (zero hardcoded credentials), and broadcasts instant match-day updates via Amazon SNS.

---

## 3. Key Features

- **Matchday Discovery & Filtering:** Browse Football, Cricket, Basketball, Tennis, and Athletics fixtures filtered by sport, status (`On Sale`, `Selling Fast`, `Gates Open`, `Delayed`, `Sold Out`), or search keyword.
- **Interactive Stadium Zone & Tier Selector:** Clickable SVG stadium bowl (`VIP Hospitality Lounge`, `Club Pavilion`, `Lower Bowl Sideline`, `General Supporters Stand`) with live per-tier availability and dynamic 5% fee calculation.
- **Atomic Seat Reservation & E-Ticket Pass Generation:** Generates unique Booking IDs (`SSP-XXXXXX`), sequential seat labels (e.g., `LWS-104`), and deterministic Gate Pass QR codes (`GATE-...`).
- **Digital Pass Wallet & Cancellations (`/tickets`):** Look up passes by Booking ID, Pass Code, or Email; print/inspect passes; check in at stadium gates; or cancel bookings to automatically release seats back to live inventory.
- **Organizer Command Console (`/organizer`):** Full CRUD for sports events, live inline status updates, turnstile gate scanner check-in (`POST /api/bookings/<id>/checkin`), and custom SNS Matchday Advisories (`POST /api/notifications/broadcast`).
- **Cloud Telemetry & SNS Feed (`/cloud-architecture`):** Displays active runtime mode, IAM auth posture, DynamoDB table configuration, and a filterable live feed of all SNS notifications.

---

## 4. Technology Stack

- **Backend:** Python 3.12, Flask 3.1, Gunicorn
- **AWS SDK:** Boto3 / Botocore (default credential chain)
- **Frontend:** HTML5, Vanilla CSS3, Vanilla JavaScript
- **Cloud Database:** Amazon DynamoDB (with `instance/demo_data.json` persistent fallback in Local Demo Mode)
- **Notifications:** Amazon SNS (with local SNS simulator in Local Demo Mode)
- **Hosting & Security:** Amazon EC2 + AWS IAM Roles & Instance Profiles

---

## 5. Project Folder Structure

```text
/
├── app.py                        # Complete single-file Flask backend & AWS/Local persistence
├── requirements.txt              # Python dependencies (Flask, Boto3, Gunicorn)
├── .env.example                  # Non-secret environment configuration template
├── .gitignore                    # Excludes .venv, caches, and secrets
├── README.md                     # Architecture, DynamoDB, IAM, SNS, and EC2 guide
├── deploy/
│   ├── iam-policy.json           # Least-privilege IAM policy for EC2 Instance Profile
│   └── sportsphere.service       # Systemd unit file for Gunicorn on EC2
├── instance/
│   └── demo_data.json            # Persistent local demo storage (events, bookings, SNS logs)
├── static/
│   ├── css/style.css             # Responsive stadium UI design system
│   ├── js/script.js              # Interactive bowl selector, wallet, ops, and SNS stream
│   └── images/                   # Stadium & sport photography/illustrations
└── templates/
    ├── base.html                 # Shared navigation, mode pill, footer, toast notifications
    ├── index.html                # Fixtures discovery & interactive SVG booking modal
    ├── tickets.html              # Digital Pass Wallet & cancellation controls
    ├── organizer.html            # Organizer CRUD console, gate check-in, SNS broadcast
    └── cloud_architecture.html   # AWS integration status & live SNS dispatch feed
```

---

## 6. Application Architecture

```text
Spectator / Organizer Browser (HTML5 + CSS3 + JS)
                    │
                    ▼  HTTPS / REST JSON
Amazon EC2 Instance (Nginx -> Gunicorn -> app.py Flask + Boto3)
        │ Attached IAM Instance Profile (No static keys)
        ├──────────────────────────────┐
        ▼                              ▼
Amazon DynamoDB                 Amazon SNS
  ├─ SportSphere_Events           └─ SportSphere-MatchdayAlerts Topic
  ├─ SportSphere_Bookings             ├─ Booking Confirmations
  └─ SportSphere_Notifications        ├─ Seat Release / Cancellations
                                      ├─ Turnstile Gate Check-Ins
                                      └─ Organizer Matchday Advisories
```

---

## 7. DynamoDB Table Design

| Table Name | Partition Key | Key Type | Purpose & Core Attributes |
| :--- | :--- | :--- | :--- |
| `SportSphere_Events` | `event_id` | String (`S`) | Stores fixtures (`title`, `sport`, `league`, `home_team`, `away_team`, `venue`, `city`, `event_date`, `event_time`, `gates_open`, `status`, `tiers`, `total_capacity`, `available_seats`, `updated_at`). |
| `SportSphere_Bookings` | `booking_id` | String (`S`) | Stores ticket reservations (`event_id`, `fan_name`, `fan_email`, `fan_phone`, `tier_id`, `tier_name`, `quantity`, `seat_numbers`, `total_amount`, `booking_status`, `pass_code`, `checked_in_at`). |
| `SportSphere_Notifications` | `notification_id` | String (`S`) | Stores SNS audit trail (`event_id`, `booking_id`, `notification_type`, `subject`, `message`, `recipient`, `channel`, `sns_message_id`, `topic_arn`, `delivery_status`, `created_at`). |

### Create DynamoDB Tables via AWS CLI

```bash
export AWS_REGION="ap-south-1"

aws dynamodb create-table \
  --table-name SportSphere_Events \
  --attribute-definitions AttributeName=event_id,AttributeType=S \
  --key-schema AttributeName=event_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST \
  --region $AWS_REGION

aws dynamodb create-table \
  --table-name SportSphere_Bookings \
  --attribute-definitions AttributeName=booking_id,AttributeType=S \
  --key-schema AttributeName=booking_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST \
  --region $AWS_REGION

aws dynamodb create-table \
  --table-name SportSphere_Notifications \
  --attribute-definitions AttributeName=notification_id,AttributeType=S \
  --key-schema AttributeName=notification_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST \
  --region $AWS_REGION
```

---

## 8. IAM Role and Permission Requirements

Never hardcode `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY`. Instead:

1. Create an IAM Policy using [`deploy/iam-policy.json`](deploy/iam-policy.json) (replace `${AWS_REGION}` and `${AWS_ACCOUNT_ID}` with your region and 12-digit AWS account ID).
2. Create an IAM Role (`SportSphere-EC2-Role`) with **Trusted Entity = AWS Service -> EC2**.
3. Attach the least-privilege policy (`dynamodb:DescribeTable`, `GetItem`, `PutItem`, `UpdateItem`, `DeleteItem`, `Scan`, `Query` on the three `SportSphere_*` tables, plus `sns:Publish` on `SportSphere-MatchdayAlerts`).
4. Attach `SportSphere-EC2-Role` as the **IAM Instance Profile** on your EC2 instance.

---

## 9. Amazon SNS Topic Configuration

```bash
export AWS_REGION="ap-south-1"

# 1. Create the SNS topic
aws sns create-topic \
  --name SportSphere-MatchdayAlerts \
  --region $AWS_REGION

# 2. Subscribe an operations email or SMS endpoint (confirm subscription via email)
aws sns subscribe \
  --topic-arn arn:aws:sns:$AWS_REGION:<ACCOUNT_ID>:SportSphere-MatchdayAlerts \
  --protocol email \
  --notification-endpoint ops-alerts@yourdomain.com \
  --region $AWS_REGION
```

---

## 10. Local Installation Instructions

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 11. How to Run the Application Locally

```bash
source .venv/bin/activate
python3 app.py
```

Open `http://127.0.0.1:5000` in your browser. In Local Demo Mode, all creations, bookings, check-ins, and cancellations persist across restarts in `instance/demo_data.json`.

---

## 12. AWS EC2 Deployment Steps

1. **Launch EC2 Instance:** Ubuntu 24.04 LTS (`t3.small` or `t3.micro`), Security Group allowing SSH (`22` from your IP) and HTTP/HTTPS (`80`/`443` or `5000`), and attach IAM Instance Profile `SportSphere-EC2-Role`.
2. **Provision Runtime on EC2:**
   ```bash
   sudo apt-get update && sudo apt-get install -y python3-venv python3-pip git nginx
   sudo mkdir -p /opt/sportsphere && sudo chown $USER:$USER /opt/sportsphere
   git clone <your-repo-url> /opt/sportsphere
   cd /opt/sportsphere
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Configure Systemd Service:**
   Copy `deploy/sportsphere.service` to `/etc/systemd/system/sportsphere.service`, update `SNS_TOPIC_ARN` and `AWS_REGION`, then enable:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now sportsphere
   sudo systemctl status sportsphere
   ```
4. **(Optional) Nginx Reverse Proxy:** Proxy port `80` to `http://127.0.0.1:5000`.

---

## 13. Environment Variable Configuration

Only non-secret configuration is supplied via environment variables:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `SPORTSPHERE_MODE` | `auto` | `auto` (detects AWS IAM + DynamoDB, falls back to local), `aws`, or `local` |
| `AWS_REGION` | `ap-south-1` | AWS Region for DynamoDB and SNS |
| `DYNAMODB_EVENTS_TABLE` | `SportSphere_Events` | DynamoDB Events table name |
| `DYNAMODB_BOOKINGS_TABLE` | `SportSphere_Bookings` | DynamoDB Bookings table name |
| `DYNAMODB_NOTIFICATIONS_TABLE` | `SportSphere_Notifications` | DynamoDB SNS logs table name |
| `SNS_TOPIC_ARN` | *(empty)* | Amazon SNS Topic ARN for live match-day publishing |
| `PORT` | `5000` | HTTP port for Flask server |

---

## 14. Testing Instructions

With the server running on `http://127.0.0.1:5000`:
- **Health & Mode Check:** `curl -s http://127.0.0.1:5000/api/health`
- **List Fixtures:** `curl -s http://127.0.0.1:5000/api/events`
- **Create Booking:** `POST /api/bookings` with JSON payload (`event_id`, `tier_id`, `fan_name`, `fan_email`, `fan_phone`, `quantity`)
- **Gate Check-In:** `POST /api/bookings/<booking_id>/checkin`
- **Cancel Booking & Restore Seats:** `POST /api/bookings/<booking_id>/cancel`
- **Persistence Test:** Restart `app.py` and verify new events, bookings, and SNS logs remain intact in `instance/demo_data.json`.
