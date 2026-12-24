"""
SportSphere: Cloud-Based Sports Event Management and Ticketing Platform
=======================================================================
Single-module Flask backend integrating Amazon DynamoDB, Amazon SNS, and
AWS IAM Instance Profile authentication via Boto3's default credential chain,
paired with a persistent Local Demo Mode stored in instance/demo_data.json.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from flask import Flask, jsonify, render_template, request

# ---------------------------------------------------------------------------
# Logging & Configuration (Non-secret environment variables only)
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)
logger = logging.getLogger("sportsphere")

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)

DEMO_DATA_PATH = Path(
    os.environ.get("DEMO_DATA_PATH", str(INSTANCE_DIR / "demo_data.json"))
)

AWS_REGION = os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "ap-south-1"))
SPORTSPHERE_MODE = os.environ.get("SPORTSPHERE_MODE", "auto").strip().lower()

DYNAMODB_EVENTS_TABLE = os.environ.get("DYNAMODB_EVENTS_TABLE", "SportSphere_Events")
DYNAMODB_BOOKINGS_TABLE = os.environ.get("DYNAMODB_BOOKINGS_TABLE", "SportSphere_Bookings")
DYNAMODB_NOTIFICATIONS_TABLE = os.environ.get(
    "DYNAMODB_NOTIFICATIONS_TABLE", "SportSphere_Notifications"
)
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "").strip()

VALID_SPORTS = ("Football", "Cricket", "Basketball", "Tennis", "Athletics")
VALID_EVENT_STATUSES = (
    "On Sale",
    "Selling Fast",
    "Gates Open",
    "Delayed",
    "Sold Out",
    "Completed",
    "Cancelled",
)

SPORT_DEFAULT_IMAGES = {
    "Football": "/static/images/football_match.jpg",
    "Cricket": "/static/images/cricket_match.jpg",
    "Basketball": "/static/images/basketball_arena.jpg",
    "Tennis": "/static/images/tennis_open.jpg",
    "Athletics": "/static/images/athletics_track.svg",
}

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_REGEX = re.compile(r"^[+\d\s().-]{7,20}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def to_dynamodb_types(obj: Any) -> Any:
    """Recursively convert float values to Decimal for DynamoDB compatibility."""
    if isinstance(obj, float):
        return Decimal(str(round(obj, 2)))
    if isinstance(obj, dict):
        return {k: to_dynamodb_types(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_dynamodb_types(v) for v in obj]
    return obj


def from_dynamodb_types(obj: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to int or float for JSON."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: from_dynamodb_types(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_dynamodb_types(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Realistic Domain Seed Data (Sports Events, Bookings, SNS Logs)
# ---------------------------------------------------------------------------
def build_seed_data() -> dict[str, Any]:
    now = utc_now_iso()
    events = [
        {
            "event_id": "EVT-2026-101",
            "title": "Premier Champions Cup: Mumbai City vs Bengaluru FC",
            "sport": "Football",
            "league": "Continental Super League",
            "home_team": "Mumbai City FC",
            "away_team": "Bengaluru FC",
            "venue": "DY Patil Stadium",
            "city": "Mumbai",
            "event_date": "2026-12-28",
            "event_time": "19:30",
            "gates_open": "17:30",
            "status": "Selling Fast",
            "image_url": "/static/images/football_match.jpg",
            "description": (
                "High-stakes knockout clash under floodlights featuring two of the league's "
                "highest-scoring attacking sides with full fan-zone hospitality."
            ),
            "tiers": [
                {
                    "tier_id": "vip_box",
                    "name": "VIP Hospitality Lounge",
                    "section": "West Executive Box",
                    "price": 5499.0,
                    "total_seats": 120,
                    "available_seats": 18,
                },
                {
                    "tier_id": "club_pavilion",
                    "name": "Club Pavilion",
                    "section": "Lower West Stand",
                    "price": 2799.0,
                    "total_seats": 450,
                    "available_seats": 94,
                },
                {
                    "tier_id": "lower_sideline",
                    "name": "Lower Bowl Sideline",
                    "section": "East Touchline",
                    "price": 1499.0,
                    "total_seats": 1200,
                    "available_seats": 312,
                },
                {
                    "tier_id": "general_stand",
                    "name": "General Supporters Stand",
                    "section": "North & South Curves",
                    "price": 799.0,
                    "total_seats": 2400,
                    "available_seats": 640,
                },
            ],
            "total_capacity": 4170,
            "available_seats": 1064,
            "created_at": now,
            "updated_at": now,
        },
        {
            "event_id": "EVT-2026-102",
            "title": "T20 Night Clash: Royal Strikers vs Deccan Titans",
            "sport": "Cricket",
            "league": "Apex T20 Premier Series",
            "home_team": "Royal Strikers",
            "away_team": "Deccan Titans",
            "venue": "M. Chinnaswamy Arena",
            "city": "Bengaluru",
            "event_date": "2026-12-30",
            "event_time": "19:00",
            "gates_open": "16:30",
            "status": "On Sale",
            "image_url": "/static/images/cricket_match.jpg",
            "description": (
                "Prime-time T20 fixture featuring power-play fireworks, drone light halftime "
                "show, and express QR turnstile entry across all 12 stadium gates."
            ),
            "tiers": [
                {
                    "tier_id": "vip_box",
                    "name": "Corporate Skybox",
                    "section": "Pavilion Terrace",
                    "price": 6999.0,
                    "total_seats": 150,
                    "available_seats": 42,
                },
                {
                    "tier_id": "club_pavilion",
                    "name": "Grand Members Stand",
                    "section": "Lower Pavilion",
                    "price": 3499.0,
                    "total_seats": 600,
                    "available_seats": 215,
                },
                {
                    "tier_id": "lower_sideline",
                    "name": "Boundary Sightline",
                    "section": "Mid-Wicket East",
                    "price": 1999.0,
                    "total_seats": 1500,
                    "available_seats": 580,
                },
                {
                    "tier_id": "general_stand",
                    "name": "Upper Bowl General",
                    "section": "North & South Upper",
                    "price": 999.0,
                    "total_seats": 3000,
                    "available_seats": 1410,
                },
            ],
            "total_capacity": 5250,
            "available_seats": 2247,
            "created_at": now,
            "updated_at": now,
        },
        {
            "event_id": "EVT-2026-103",
            "title": "Pro Hardwood Finals: Metro Kings vs Coastal Hawks",
            "sport": "Basketball",
            "league": "National Basketball Invitational",
            "home_team": "Metro Kings",
            "away_team": "Coastal Hawks",
            "venue": "Indira Gandhi Indoor Arena",
            "city": "New Delhi",
            "event_date": "2027-01-03",
            "event_time": "20:00",
            "gates_open": "18:30",
            "status": "Selling Fast",
            "image_url": "/static/images/basketball_arena.jpg",
            "description": (
                "Championship Game 5 inside a climate-controlled 14,000-seat arena with "
                "courtside VIP access and synchronized LED perimeter displays."
            ),
            "tiers": [
                {
                    "tier_id": "vip_box",
                    "name": "Courtside Baseline",
                    "section": "Floor Row A-B",
                    "price": 7499.0,
                    "total_seats": 80,
                    "available_seats": 9,
                },
                {
                    "tier_id": "club_pavilion",
                    "name": "Arena Club Tier",
                    "section": "Section 102-108",
                    "price": 3299.0,
                    "total_seats": 500,
                    "available_seats": 88,
                },
                {
                    "tier_id": "lower_sideline",
                    "name": "Lower Bowl Center",
                    "section": "Section 110-124",
                    "price": 1799.0,
                    "total_seats": 1100,
                    "available_seats": 274,
                },
                {
                    "tier_id": "general_stand",
                    "name": "Balcony Bowl",
                    "section": "Section 201-230",
                    "price": 899.0,
                    "total_seats": 1800,
                    "available_seats": 715,
                },
            ],
            "total_capacity": 3480,
            "available_seats": 1086,
            "created_at": now,
            "updated_at": now,
        },
        {
            "event_id": "EVT-2026-104",
            "title": "Asia Pacific Open: Men's & Women's Singles Semifinals",
            "sport": "Tennis",
            "league": "World Tour 500",
            "home_team": "Session A Semifinalists",
            "away_team": "Evening Showdown",
            "venue": "Centre Court Complex",
            "city": "Chennai",
            "event_date": "2027-01-08",
            "event_time": "17:30",
            "gates_open": "15:30",
            "status": "On Sale",
            "image_url": "/static/images/tennis_open.jpg",
            "description": (
                "Back-to-back twilight semifinals on championship blue hardcourt, including "
                "all-day entry to outer practice courts and player autograph plaza."
            ),
            "tiers": [
                {
                    "tier_id": "vip_box",
                    "name": "Player Box Hospitality",
                    "section": "Baseline Box",
                    "price": 5999.0,
                    "total_seats": 100,
                    "available_seats": 34,
                },
                {
                    "tier_id": "club_pavilion",
                    "name": "Umpire Side Club",
                    "section": "Lower West Bowl",
                    "price": 2999.0,
                    "total_seats": 400,
                    "available_seats": 162,
                },
                {
                    "tier_id": "lower_sideline",
                    "name": "Lower Court Bowl",
                    "section": "East & South Tiers",
                    "price": 1599.0,
                    "total_seats": 900,
                    "available_seats": 420,
                },
                {
                    "tier_id": "general_stand",
                    "name": "Upper Terrace",
                    "section": "Upper Ring",
                    "price": 750.0,
                    "total_seats": 1400,
                    "available_seats": 890,
                },
            ],
            "total_capacity": 2800,
            "available_seats": 1506,
            "created_at": now,
            "updated_at": now,
        },
        {
            "event_id": "EVT-2026-105",
            "title": "Diamond Track & Field Invitational",
            "sport": "Athletics",
            "league": "Continental Athletics Tour",
            "home_team": "Sprint & Relay Finals",
            "away_team": "Field Champions",
            "venue": "Jawaharlal Nehru Olympic Stadium",
            "city": "Hyderabad",
            "event_date": "2027-01-14",
            "event_time": "18:00",
            "gates_open": "16:00",
            "status": "On Sale",
            "image_url": "/static/images/athletics_track.svg",
            "description": (
                "An evening of 100m sprint finals, 4x400m national relays, pole vault, and "
                "javelin medal ceremonies under certified championship floodlights."
            ),
            "tiers": [
                {
                    "tier_id": "vip_box",
                    "name": "Finish Line VIP Deck",
                    "section": "Finish Straight",
                    "price": 3999.0,
                    "total_seats": 100,
                    "available_seats": 56,
                },
                {
                    "tier_id": "club_pavilion",
                    "name": "Home Straight Grandstand",
                    "section": "West Main Stand",
                    "price": 1899.0,
                    "total_seats": 500,
                    "available_seats": 290,
                },
                {
                    "tier_id": "lower_sideline",
                    "name": "Backstretch Trackside",
                    "section": "East Stand",
                    "price": 999.0,
                    "total_seats": 1000,
                    "available_seats": 610,
                },
                {
                    "tier_id": "general_stand",
                    "name": "Curve General Admission",
                    "section": "North & South Bends",
                    "price": 499.0,
                    "total_seats": 2000,
                    "available_seats": 1450,
                },
            ],
            "total_capacity": 3600,
            "available_seats": 2406,
            "created_at": now,
            "updated_at": now,
        },
        {
            "event_id": "EVT-2026-106",
            "title": "Federation Cup Derby: Kolkata Mariners vs Goa United",
            "sport": "Football",
            "league": "National Knockout Cup",
            "home_team": "Kolkata Mariners",
            "away_team": "Goa United",
            "venue": "Salt Lake Stadium",
            "city": "Kolkata",
            "event_date": "2027-01-20",
            "event_time": "19:45",
            "gates_open": "17:15",
            "status": "Gates Open",
            "image_url": "/static/images/hero_stadium.jpg",
            "description": (
                "Historic knockout semifinal with pre-match fan march, live SNS gate-traffic "
                "updates, and contactless turnstile admission."
            ),
            "tiers": [
                {
                    "tier_id": "vip_box",
                    "name": "Champions Suite",
                    "section": "VIP Block A",
                    "price": 4999.0,
                    "total_seats": 140,
                    "available_seats": 29,
                },
                {
                    "tier_id": "club_pavilion",
                    "name": "Premier West Tier",
                    "section": "Block B1-B4",
                    "price": 2499.0,
                    "total_seats": 550,
                    "available_seats": 145,
                },
                {
                    "tier_id": "lower_sideline",
                    "name": "Midfield Lower Bowl",
                    "section": "Block C1-C8",
                    "price": 1299.0,
                    "total_seats": 1400,
                    "available_seats": 488,
                },
                {
                    "tier_id": "general_stand",
                    "name": "Gallery Upper Stand",
                    "section": "North/South Gallery",
                    "price": 599.0,
                    "total_seats": 2800,
                    "available_seats": 1120,
                },
            ],
            "total_capacity": 4890,
            "available_seats": 1782,
            "created_at": now,
            "updated_at": now,
        },
    ]

    bookings = [
        {
            "booking_id": "SSP-408219",
            "event_id": "EVT-2026-101",
            "event_title": "Premier Champions Cup: Mumbai City vs Bengaluru FC",
            "sport": "Football",
            "venue": "DY Patil Stadium, Mumbai",
            "event_date": "2026-12-28",
            "event_time": "19:30",
            "gates_open": "17:30",
            "fan_name": "Aarav Sharma",
            "fan_email": "aarav.sharma@example.com",
            "fan_phone": "+91 98201 44210",
            "tier_id": "club_pavilion",
            "tier_name": "Club Pavilion",
            "section": "Lower West Stand",
            "quantity": 2,
            "unit_price": 2799.0,
            "service_fee": 279.9,
            "total_amount": 5877.9,
            "seat_numbers": ["LWS-104", "LWS-105"],
            "booking_status": "CONFIRMED",
            "pass_code": "GATE-408219-MCB",
            "checked_in_at": None,
            "created_at": now,
            "updated_at": now,
        },
        {
            "booking_id": "SSP-519034",
            "event_id": "EVT-2026-102",
            "event_title": "T20 Night Clash: Royal Strikers vs Deccan Titans",
            "sport": "Cricket",
            "venue": "M. Chinnaswamy Arena, Bengaluru",
            "event_date": "2026-12-30",
            "event_time": "19:00",
            "gates_open": "16:30",
            "fan_name": "Priya Nair",
            "fan_email": "priya.nair@example.com",
            "fan_phone": "+91 98450 77812",
            "tier_id": "lower_sideline",
            "tier_name": "Boundary Sightline",
            "section": "Mid-Wicket East",
            "quantity": 3,
            "unit_price": 1999.0,
            "service_fee": 299.85,
            "total_amount": 6296.85,
            "seat_numbers": ["MWE-211", "MWE-212", "MWE-213"],
            "booking_status": "CONFIRMED",
            "pass_code": "GATE-519034-RST",
            "checked_in_at": None,
            "created_at": now,
            "updated_at": now,
        },
        {
            "booking_id": "SSP-612880",
            "event_id": "EVT-2026-106",
            "event_title": "Federation Cup Derby: Kolkata Mariners vs Goa United",
            "sport": "Football",
            "venue": "Salt Lake Stadium, Kolkata",
            "event_date": "2027-01-20",
            "event_time": "19:45",
            "gates_open": "17:15",
            "fan_name": "Rohan Verma",
            "fan_email": "rohan.verma@example.com",
            "fan_phone": "+91 98302 19540",
            "tier_id": "vip_box",
            "tier_name": "Champions Suite",
            "section": "VIP Block A",
            "quantity": 1,
            "unit_price": 4999.0,
            "service_fee": 249.95,
            "total_amount": 5248.95,
            "seat_numbers": ["VIP-012"],
            "booking_status": "CHECKED_IN",
            "pass_code": "GATE-612880-KMG",
            "checked_in_at": now,
            "created_at": now,
            "updated_at": now,
        },
    ]

    notifications = [
        {
            "notification_id": "NTF-1001",
            "event_id": "EVT-2026-101",
            "booking_id": "SSP-408219",
            "notification_type": "BOOKING_CONFIRMED",
            "subject": "[SportSphere] Ticket Confirmed: Premier Champions Cup (SSP-408219)",
            "message": (
                "Confirmed 2x Club Pavilion seats (LWS-104, LWS-105) for Aarav Sharma at "
                "DY Patil Stadium, Mumbai on 2026-12-28 19:30."
            ),
            "recipient": "aarav.sharma@example.com",
            "channel": "SNS_LOCAL_SIM",
            "sns_message_id": "sim-sns-a104f9c2-408219",
            "topic_arn": SNS_TOPIC_ARN or "arn:aws:sns:ap-south-1:000000000000:SportSphere-MatchdayAlerts-LocalSim",
            "delivery_status": "SIMULATED_DELIVERED",
            "created_at": now,
        },
        {
            "notification_id": "NTF-1002",
            "event_id": "EVT-2026-106",
            "booking_id": "SSP-612880",
            "notification_type": "GATE_CHECKIN",
            "subject": "[SportSphere] Turnstile Check-In Verified (SSP-612880)",
            "message": (
                "Spectator Rohan Verma (VIP Block A, Seat VIP-012) checked in at Salt Lake Stadium."
            ),
            "recipient": "rohan.verma@example.com",
            "channel": "SNS_LOCAL_SIM",
            "sns_message_id": "sim-sns-b208e1d9-612880",
            "topic_arn": SNS_TOPIC_ARN or "arn:aws:sns:ap-south-1:000000000000:SportSphere-MatchdayAlerts-LocalSim",
            "delivery_status": "SIMULATED_DELIVERED",
            "created_at": now,
        },
        {
            "notification_id": "NTF-1003",
            "event_id": "EVT-2026-106",
            "booking_id": None,
            "notification_type": "MATCHDAY_ALERT",
            "subject": "[SportSphere] Gates Open: Salt Lake Stadium Derby",
            "message": (
                "Turnstiles Gates 1-8 are now open for Federation Cup Derby. Please keep digital pass QR ready."
            ),
            "recipient": "All Event Subscribers",
            "channel": "SNS_LOCAL_SIM",
            "sns_message_id": "sim-sns-c312d4a8-106",
            "topic_arn": SNS_TOPIC_ARN or "arn:aws:sns:ap-south-1:000000000000:SportSphere-MatchdayAlerts-LocalSim",
            "delivery_status": "SIMULATED_DELIVERED",
            "created_at": now,
        },
    ]

    return {
        "events": events,
        "bookings": bookings,
        "notifications": notifications,
    }


# ---------------------------------------------------------------------------
# Storage Backends (Local Demo JSON Persistence vs. Amazon DynamoDB)
# ---------------------------------------------------------------------------
class LocalDemoStore:
    """Thread-safe JSON-backed persistence with automatic /tmp fallback on read-only filesystems."""

    def __init__(self, filepath: Path) -> None:
        self.source_filepath = filepath
        self.filepath = self._resolve_writable_path(filepath)
        self._memory_cache: dict[str, Any] | None = None
        self._lock = threading.RLock()
        self._ensure_initialized()

    @staticmethod
    def _is_dir_writable(directory: Path) -> bool:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            probe = directory / f".write_probe_{os.getpid()}_{threading.get_ident()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def _resolve_writable_path(self, preferred: Path) -> Path:
        if self._is_dir_writable(preferred.parent):
            return preferred
        tmp_fallback = Path(tempfile.gettempdir()) / "sportsphere_demo_data.json"
        logger.warning(
            "Storage directory %s is read-only; using writable fallback %s",
            preferred.parent,
            tmp_fallback,
        )
        return tmp_fallback

    def _ensure_initialized(self) -> None:
        with self._lock:
            if not self.filepath.exists() or self.filepath.stat().st_size == 0:
                if (
                    self.filepath != self.source_filepath
                    and self.source_filepath.exists()
                    and self.source_filepath.stat().st_size > 0
                ):
                    try:
                        shutil.copyfile(self.source_filepath, self.filepath)
                        logger.info("Seeded writable demo store %s from %s", self.filepath, self.source_filepath)
                    except OSError:
                        self._write_unlocked(build_seed_data())
                else:
                    self._write_unlocked(build_seed_data())
                    logger.info("Initialized SportSphere local demo database at %s", self.filepath)
            else:
                try:
                    data = self._read_unlocked()
                    if not isinstance(data, dict) or "events" not in data:
                        raise ValueError("Invalid demo_data.json schema")
                except Exception as exc:
                    logger.warning("Corrupt demo_data.json (%s); regenerating seed data.", exc)
                    self._write_unlocked(build_seed_data())

    def _read_unlocked(self) -> dict[str, Any]:
        if self._memory_cache is not None:
            return self._memory_cache
        with self.filepath.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_unlocked(self, data: dict[str, Any]) -> None:
        try:
            self.filepath.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.filepath.with_suffix(".tmp")
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp_path, self.filepath)
            self._memory_cache = None
        except OSError as exc:
            # Last-resort fallback if even /tmp is restricted
            tmp_fallback = Path(tempfile.gettempdir()) / "sportsphere_demo_data.json"
            if self.filepath != tmp_fallback:
                try:
                    self.filepath = tmp_fallback
                    tmp_path = self.filepath.with_suffix(".tmp")
                    with tmp_path.open("w", encoding="utf-8") as fh:
                        json.dump(data, fh, indent=2)
                    os.replace(tmp_path, self.filepath)
                    self._memory_cache = None
                    return
                except OSError:
                    pass
            logger.warning("Filesystem write failed (%s); using in-memory store.", exc)
            self._memory_cache = copy.deepcopy(data)

    def reset_seed(self) -> dict[str, Any]:
        with self._lock:
            seed = build_seed_data()
            self._write_unlocked(seed)
            return copy.deepcopy(seed)

    def list_events(self) -> list[dict[str, Any]]:
        with self._lock:
            data = self._read_unlocked()
            return copy.deepcopy(data.get("events", []))

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            for ev in self._read_unlocked().get("events", []):
                if ev["event_id"] == event_id:
                    return copy.deepcopy(ev)
            return None

    def put_event(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read_unlocked()
            events = data.setdefault("events", [])
            for idx, existing in enumerate(events):
                if existing["event_id"] == event["event_id"]:
                    events[idx] = copy.deepcopy(event)
                    self._write_unlocked(data)
                    return copy.deepcopy(event)
            events.insert(0, copy.deepcopy(event))
            self._write_unlocked(data)
            return copy.deepcopy(event)

    def delete_event(self, event_id: str) -> bool:
        with self._lock:
            data = self._read_unlocked()
            events = data.get("events", [])
            new_events = [ev for ev in events if ev["event_id"] != event_id]
            if len(new_events) == len(events):
                return False
            data["events"] = new_events
            self._write_unlocked(data)
            return True

    def list_bookings(self) -> list[dict[str, Any]]:
        with self._lock:
            data = self._read_unlocked()
            return copy.deepcopy(data.get("bookings", []))

    def get_booking(self, booking_id: str) -> dict[str, Any] | None:
        with self._lock:
            for bk in self._read_unlocked().get("bookings", []):
                if bk["booking_id"] == booking_id:
                    return copy.deepcopy(bk)
            return None

    def put_booking(self, booking: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read_unlocked()
            bookings = data.setdefault("bookings", [])
            for idx, existing in enumerate(bookings):
                if existing["booking_id"] == booking["booking_id"]:
                    bookings[idx] = copy.deepcopy(booking)
                    self._write_unlocked(data)
                    return copy.deepcopy(booking)
            bookings.insert(0, copy.deepcopy(booking))
            self._write_unlocked(data)
            return copy.deepcopy(booking)

    def reserve_seats_and_create_booking(
        self, event_id: str, tier_id: str, quantity: int, booking_builder: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Atomic seat reservation + booking creation in Local Demo Mode."""
        with self._lock:
            data = self._read_unlocked()
            events = data.get("events", [])
            target_idx = next((i for i, e in enumerate(events) if e["event_id"] == event_id), None)
            if target_idx is None:
                raise KeyError("Event not found")
            event = events[target_idx]
            if event.get("status") in ("Cancelled", "Completed", "Sold Out"):
                raise ValueError(f"Event is currently '{event.get('status')}' and cannot accept bookings.")

            tier = next((t for t in event.get("tiers", []) if t["tier_id"] == tier_id), None)
            if tier is None:
                raise ValueError("Selected seating tier does not exist for this event.")
            if tier["available_seats"] < quantity:
                raise ValueError(
                    f"Only {tier['available_seats']} seat(s) remain in {tier['name']}."
                )

            sold_in_tier = tier["total_seats"] - tier["available_seats"]
            tier["available_seats"] -= quantity
            event["available_seats"] = sum(int(t["available_seats"]) for t in event["tiers"])
            if event["available_seats"] == 0:
                event["status"] = "Sold Out"
            elif event["available_seats"] <= max(50, int(event["total_capacity"] * 0.15)):
                if event["status"] == "On Sale":
                    event["status"] = "Selling Fast"
            event["updated_at"] = utc_now_iso()

            booking = booking_builder(event, tier, sold_in_tier)
            data.setdefault("bookings", []).insert(0, copy.deepcopy(booking))
            self._write_unlocked(data)
            return copy.deepcopy(booking), copy.deepcopy(event)

    def release_seats_and_cancel_booking(self, booking_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        with self._lock:
            data = self._read_unlocked()
            bookings = data.get("bookings", [])
            bk = next((b for b in bookings if b["booking_id"] == booking_id), None)
            if bk is None:
                raise KeyError("Booking not found")
            if bk["booking_status"] == "CANCELLED":
                raise ValueError("This booking has already been cancelled.")
            if bk["booking_status"] == "CHECKED_IN":
                raise ValueError("Checked-in tickets cannot be cancelled.")

            bk["booking_status"] = "CANCELLED"
            bk["updated_at"] = utc_now_iso()

            updated_event = None
            for ev in data.get("events", []):
                if ev["event_id"] == bk["event_id"]:
                    for t in ev.get("tiers", []):
                        if t["tier_id"] == bk["tier_id"]:
                            t["available_seats"] = min(
                                int(t["total_seats"]), int(t["available_seats"]) + int(bk["quantity"])
                            )
                            break
                    ev["available_seats"] = sum(int(t["available_seats"]) for t in ev["tiers"])
                    if ev["status"] == "Sold Out" and ev["available_seats"] > 0:
                        ev["status"] = "On Sale"
                    ev["updated_at"] = utc_now_iso()
                    updated_event = copy.deepcopy(ev)
                    break

            self._write_unlocked(data)
            return copy.deepcopy(bk), updated_event

    def list_notifications(self) -> list[dict[str, Any]]:
        with self._lock:
            data = self._read_unlocked()
            return copy.deepcopy(data.get("notifications", []))

    def put_notification(self, notification: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read_unlocked()
            notifications = data.setdefault("notifications", [])
            notifications.insert(0, copy.deepcopy(notification))
            # Keep most recent 200 simulated logs
            data["notifications"] = notifications[:200]
            self._write_unlocked(data)
            return copy.deepcopy(notification)


class DynamoDBStore:
    """Amazon DynamoDB backend using Boto3 default credential provider chain."""

    def __init__(
        self,
        session: boto3.Session,
        events_table_name: str,
        bookings_table_name: str,
        notifications_table_name: str,
    ) -> None:
        self.dynamodb = session.resource("dynamodb")
        self.events_table = self.dynamodb.Table(events_table_name)
        self.bookings_table = self.dynamodb.Table(bookings_table_name)
        self.notifications_table = self.dynamodb.Table(notifications_table_name)

    def _scan_all(self, table: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        response = table.scan()
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
            items.extend(response.get("Items", []))
        return [from_dynamodb_types(item) for item in items]

    def list_events(self) -> list[dict[str, Any]]:
        events = self._scan_all(self.events_table)
        return sorted(events, key=lambda e: (e.get("event_date", ""), e.get("event_id", "")))

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        resp = self.events_table.get_item(Key={"event_id": event_id})
        item = resp.get("Item")
        return from_dynamodb_types(item) if item else None

    def put_event(self, event: dict[str, Any]) -> dict[str, Any]:
        self.events_table.put_item(Item=to_dynamodb_types(event))
        return event

    def delete_event(self, event_id: str) -> bool:
        resp = self.events_table.delete_item(
            Key={"event_id": event_id}, ReturnValues="ALL_OLD"
        )
        return "Attributes" in resp

    def list_bookings(self) -> list[dict[str, Any]]:
        bookings = self._scan_all(self.bookings_table)
        return sorted(bookings, key=lambda b: b.get("created_at", ""), reverse=True)

    def get_booking(self, booking_id: str) -> dict[str, Any] | None:
        resp = self.bookings_table.get_item(Key={"booking_id": booking_id})
        item = resp.get("Item")
        return from_dynamodb_types(item) if item else None

    def put_booking(self, booking: dict[str, Any]) -> dict[str, Any]:
        self.bookings_table.put_item(Item=to_dynamodb_types(booking))
        return booking

    def reserve_seats_and_create_booking(
        self, event_id: str, tier_id: str, quantity: int, booking_builder: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Optimistically locked DynamoDB update to prevent overselling under match-day concurrency."""
        for _ in range(3):
            event = self.get_event(event_id)
            if event is None:
                raise KeyError("Event not found")
            if event.get("status") in ("Cancelled", "Completed", "Sold Out"):
                raise ValueError(f"Event is currently '{event.get('status')}' and cannot accept bookings.")

            expected_updated_at = event.get("updated_at", "")
            tier = next((t for t in event.get("tiers", []) if t["tier_id"] == tier_id), None)
            if tier is None:
                raise ValueError("Selected seating tier does not exist for this event.")
            if int(tier["available_seats"]) < quantity:
                raise ValueError(
                    f"Only {tier['available_seats']} seat(s) remain in {tier['name']}."
                )

            sold_in_tier = int(tier["total_seats"]) - int(tier["available_seats"])
            tier["available_seats"] = int(tier["available_seats"]) - quantity
            event["available_seats"] = sum(int(t["available_seats"]) for t in event["tiers"])
            if event["available_seats"] == 0:
                event["status"] = "Sold Out"
            elif event["available_seats"] <= max(50, int(event["total_capacity"] * 0.15)):
                if event["status"] == "On Sale":
                    event["status"] = "Selling Fast"
            new_updated_at = utc_now_iso()
            event["updated_at"] = new_updated_at

            try:
                self.events_table.put_item(
                    Item=to_dynamodb_types(event),
                    ConditionExpression="updated_at = :expected_ts",
                    ExpressionAttributeValues={":expected_ts": expected_updated_at},
                )
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    continue
                raise

            booking = booking_builder(event, tier, sold_in_tier)
            self.put_booking(booking)
            return booking, event

        raise RuntimeError("High match-day booking contention detected. Please retry your seat selection.")

    def release_seats_and_cancel_booking(self, booking_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        bk = self.get_booking(booking_id)
        if bk is None:
            raise KeyError("Booking not found")
        if bk["booking_status"] == "CANCELLED":
            raise ValueError("This booking has already been cancelled.")
        if bk["booking_status"] == "CHECKED_IN":
            raise ValueError("Checked-in tickets cannot be cancelled.")

        bk["booking_status"] = "CANCELLED"
        bk["updated_at"] = utc_now_iso()
        self.put_booking(bk)

        ev = self.get_event(bk["event_id"])
        if ev:
            for t in ev.get("tiers", []):
                if t["tier_id"] == bk["tier_id"]:
                    t["available_seats"] = min(
                        int(t["total_seats"]), int(t["available_seats"]) + int(bk["quantity"])
                    )
                    break
            ev["available_seats"] = sum(int(t["available_seats"]) for t in ev["tiers"])
            if ev["status"] == "Sold Out" and ev["available_seats"] > 0:
                ev["status"] = "On Sale"
            ev["updated_at"] = utc_now_iso()
            self.put_event(ev)
        return bk, ev

    def list_notifications(self) -> list[dict[str, Any]]:
        notes = self._scan_all(self.notifications_table)
        return sorted(notes, key=lambda n: n.get("created_at", ""), reverse=True)

    def put_notification(self, notification: dict[str, Any]) -> dict[str, Any]:
        self.notifications_table.put_item(Item=to_dynamodb_types(notification))
        return notification


# ---------------------------------------------------------------------------
# Amazon SNS Notification Service (Real AWS SNS + Local Simulation Mode)
# ---------------------------------------------------------------------------
class SNSNotificationDispatcher:
    def __init__(
        self,
        store: LocalDemoStore | DynamoDBStore,
        mode: str,
        sns_client: Any = None,
        topic_arn: str = "",
    ) -> None:
        self.store = store
        self.mode = mode
        self.sns_client = sns_client
        self.topic_arn = topic_arn

    def dispatch(
        self,
        notification_type: str,
        subject: str,
        message: str,
        recipient: str,
        event_id: str | None = None,
        booking_id: str | None = None,
    ) -> dict[str, Any]:
        notification_id = f"NTF-{uuid.uuid4().hex[:8].upper()}"
        created_at = utc_now_iso()
        effective_topic = (
            self.topic_arn
            or f"arn:aws:sns:{AWS_REGION}:000000000000:SportSphere-MatchdayAlerts-LocalSim"
        )

        channel = "SNS_LOCAL_SIM"
        delivery_status = "SIMULATED_DELIVERED"
        sns_message_id = f"sim-sns-{uuid.uuid4().hex[:12]}"

        if self.mode == "aws" and self.sns_client is not None and self.topic_arn:
            try:
                resp = self.sns_client.publish(
                    TopicArn=self.topic_arn,
                    Subject=subject[:100],
                    Message=json.dumps(
                        {
                            "platform": "SportSphere",
                            "notification_type": notification_type,
                            "event_id": event_id,
                            "booking_id": booking_id,
                            "recipient": recipient,
                            "summary": message,
                            "timestamp": created_at,
                        },
                        indent=2,
                    ),
                    MessageAttributes={
                        "notification_type": {
                            "DataType": "String",
                            "StringValue": notification_type,
                        }
                    },
                )
                channel = "SNS_AWS"
                delivery_status = "PUBLISHED_TO_SNS"
                sns_message_id = resp.get("MessageId", sns_message_id)
                logger.info(
                    "[SNS-AWS] Published %s (MessageId=%s, Topic=%s)",
                    notification_type,
                    sns_message_id,
                    self.topic_arn,
                )
            except (ClientError, BotoCoreError, NoCredentialsError) as exc:
                channel = "SNS_AWS_FALLBACK"
                delivery_status = f"SNS_PUBLISH_FAILED: {type(exc).__name__}"
                logger.error("Failed to publish to Amazon SNS (%s): %s", self.topic_arn, exc)
        else:
            logger.info(
                "[SNS-LOCAL-SIM] Type=%s | Recipient=%s | Subject=%s | MsgId=%s",
                notification_type,
                recipient,
                subject,
                sns_message_id,
            )

        record = {
            "notification_id": notification_id,
            "event_id": event_id,
            "booking_id": booking_id,
            "notification_type": notification_type,
            "subject": subject,
            "message": message,
            "recipient": recipient,
            "channel": channel,
            "sns_message_id": sns_message_id,
            "topic_arn": effective_topic,
            "delivery_status": delivery_status,
            "created_at": created_at,
        }
        try:
            self.store.put_notification(record)
        except Exception as exc:
            logger.error("Unable to persist notification log: %s", exc)
        return record


# ---------------------------------------------------------------------------
# Runtime Mode Detection (IAM Default Credential Chain vs. Local Demo Mode)
# ---------------------------------------------------------------------------
def initialize_runtime() -> tuple[str, LocalDemoStore | DynamoDBStore, SNSNotificationDispatcher, dict[str, Any]]:
    diagnostics: dict[str, Any] = {
        "requested_mode": SPORTSPHERE_MODE,
        "aws_region": AWS_REGION,
        "events_table": DYNAMODB_EVENTS_TABLE,
        "bookings_table": DYNAMODB_BOOKINGS_TABLE,
        "notifications_table": DYNAMODB_NOTIFICATIONS_TABLE,
        "sns_topic_arn": SNS_TOPIC_ARN or "Not configured (Local simulation active)",
        "iam_auth_method": "Boto3 Default Credential Provider Chain (EC2 IAM Instance Profile)",
        "aws_reason": "",
    }

    if SPORTSPHERE_MODE == "local":
        store = LocalDemoStore(DEMO_DATA_PATH)
        dispatcher = SNSNotificationDispatcher(store=store, mode="local", topic_arn=SNS_TOPIC_ARN)
        diagnostics["aws_reason"] = "Explicitly running in local demo mode (SPORTSPHERE_MODE=local)."
        return "local", store, dispatcher, diagnostics

    try:
        session = boto3.Session(region_name=AWS_REGION)
        credentials = session.get_credentials()
        if credentials is None:
            raise NoCredentialsError()

        ddb_client = session.client("dynamodb")
        ddb_client.describe_table(TableName=DYNAMODB_EVENTS_TABLE)
        ddb_client.describe_table(TableName=DYNAMODB_BOOKINGS_TABLE)
        ddb_client.describe_table(TableName=DYNAMODB_NOTIFICATIONS_TABLE)

        sns_client = session.client("sns") if SNS_TOPIC_ARN else None
        store = DynamoDBStore(
            session=session,
            events_table_name=DYNAMODB_EVENTS_TABLE,
            bookings_table_name=DYNAMODB_BOOKINGS_TABLE,
            notifications_table_name=DYNAMODB_NOTIFICATIONS_TABLE,
        )
        dispatcher = SNSNotificationDispatcher(
            store=store,
            mode="aws",
            sns_client=sns_client,
            topic_arn=SNS_TOPIC_ARN,
        )
        diagnostics["aws_reason"] = "Connected to Amazon DynamoDB using IAM credentials."
        logger.info("SportSphere started in AWS_CLOUD_MODE (region=%s)", AWS_REGION)
        return "aws", store, dispatcher, diagnostics
    except (NoCredentialsError, ClientError, BotoCoreError) as exc:
        if SPORTSPHERE_MODE == "aws":
            logger.warning(
                "SPORTSPHERE_MODE=aws requested, but AWS verification failed (%s). Falling back to local demo mode.",
                exc,
            )
        else:
            logger.info("AWS resources unavailable (%s). Using Local Demo Mode.", exc)
        store = LocalDemoStore(DEMO_DATA_PATH)
        dispatcher = SNSNotificationDispatcher(store=store, mode="local", topic_arn=SNS_TOPIC_ARN)
        diagnostics["aws_reason"] = (
            "AWS IAM credentials or DynamoDB tables unavailable in local environment; "
            "serving persistent local demo storage."
        )
        return "local", store, dispatcher, diagnostics


RUNTIME_MODE, DATA_STORE, SNS_DISPATCHER, RUNTIME_DIAGNOSTICS = initialize_runtime()

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False


# ---------------------------------------------------------------------------
# Validation & Domain Business Logic Helpers
# ---------------------------------------------------------------------------
def build_seat_labels(section: str, sold_offset: int, quantity: int) -> list[str]:
    prefix = "".join(ch for ch in section.upper() if ch.isalpha())[:3] or "SEC"
    return [f"{prefix}-{101 + sold_offset + i}" for i in range(quantity)]


def validate_event_payload(payload: dict[str, Any], is_update: bool = False) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(payload, dict):
        return None, "Request body must be a JSON object."

    title = str(payload.get("title", "")).strip()
    sport = str(payload.get("sport", "")).strip()
    league = str(payload.get("league", "SportSphere Championship")).strip()
    home_team = str(payload.get("home_team", "")).strip()
    away_team = str(payload.get("away_team", "")).strip()
    venue = str(payload.get("venue", "")).strip()
    city = str(payload.get("city", "")).strip()
    event_date = str(payload.get("event_date", "")).strip()
    event_time = str(payload.get("event_time", "")).strip()
    gates_open = str(payload.get("gates_open", "")).strip() or "17:00"
    status = str(payload.get("status", "On Sale")).strip()
    description = str(payload.get("description", "")).strip()
    image_url = str(payload.get("image_url", "")).strip()

    if not is_update:
        for field_name, val in (
            ("title", title),
            ("sport", sport),
            ("home_team", home_team),
            ("away_team", away_team),
            ("venue", venue),
            ("city", city),
            ("event_date", event_date),
            ("event_time", event_time),
        ):
            if not val:
                return None, f"Missing required field: {field_name}."

    if sport and sport not in VALID_SPORTS:
        return None, f"Invalid sport '{sport}'. Must be one of: {', '.join(VALID_SPORTS)}."
    if status and status not in VALID_EVENT_STATUSES:
        return None, f"Invalid status '{status}'. Must be one of: {', '.join(VALID_EVENT_STATUSES)}."

    if event_date:
        try:
            datetime.strptime(event_date, "%Y-%m-%d")
        except ValueError:
            return None, "event_date must be in YYYY-MM-DD format."

    if not image_url and sport:
        image_url = SPORT_DEFAULT_IMAGES.get(sport, "/static/images/hero_stadium.jpg")

    tiers_input = payload.get("tiers")
    cleaned_tiers: list[dict[str, Any]] = []
    if tiers_input is not None:
        if not isinstance(tiers_input, list) or len(tiers_input) == 0:
            return None, "tiers must be a non-empty list of seating tiers."
        for idx, t in enumerate(tiers_input):
            if not isinstance(t, dict):
                return None, "Each seating tier must be an object."
            t_name = str(t.get("name", f"Tier {idx + 1}")).strip()
            t_id = str(t.get("tier_id", f"tier_{idx + 1}")).strip() or f"tier_{idx + 1}"
            section = str(t.get("section", "Main Bowl")).strip()
            try:
                price = float(t.get("price", 0))
                total_seats = int(t.get("total_seats", 0))
                avail_seats = int(t.get("available_seats", total_seats))
            except (TypeError, ValueError):
                return None, f"Invalid numeric price or seat count in tier '{t_name}'."
            if price <= 0 or total_seats <= 0 or avail_seats < 0 or avail_seats > total_seats:
                return None, f"Tier '{t_name}' must have positive price, positive capacity, and valid available seats."
            cleaned_tiers.append(
                {
                    "tier_id": t_id,
                    "name": t_name,
                    "section": section,
                    "price": round(price, 2),
                    "total_seats": total_seats,
                    "available_seats": avail_seats,
                }
            )

    result = {
        "title": title,
        "sport": sport,
        "league": league,
        "home_team": home_team,
        "away_team": away_team,
        "venue": venue,
        "city": city,
        "event_date": event_date,
        "event_time": event_time,
        "gates_open": gates_open,
        "status": status,
        "description": description or f"{home_team} vs {away_team} live at {venue}, {city}.",
        "image_url": image_url,
    }
    if cleaned_tiers:
        result["tiers"] = cleaned_tiers
    return result, None


def compute_stats(
    events: list[dict[str, Any]],
    bookings: list[dict[str, Any]],
    notifications: list[dict[str, Any]],
) -> dict[str, Any]:
    total_capacity = sum(int(e.get("total_capacity", 0)) for e in events)
    available_seats = sum(int(e.get("available_seats", 0)) for e in events)
    active_bookings = [b for b in bookings if b.get("booking_status") != "CANCELLED"]
    checked_in = [b for b in bookings if b.get("booking_status") == "CHECKED_IN"]
    tickets_sold = sum(int(b.get("quantity", 0)) for b in active_bookings)
    gross_revenue = round(sum(float(b.get("total_amount", 0.0)) for b in active_bookings), 2)

    sports_breakdown: dict[str, int] = {}
    for ev in events:
        sp = ev.get("sport", "Other")
        sports_breakdown[sp] = sports_breakdown.get(sp, 0) + 1

    return {
        "total_events": len(events),
        "live_events": sum(1 for e in events if e.get("status") in ("On Sale", "Selling Fast", "Gates Open")),
        "total_capacity": total_capacity,
        "available_seats": available_seats,
        "tickets_sold": tickets_sold,
        "active_bookings": len(active_bookings),
        "checked_in_count": len(checked_in),
        "gross_revenue": gross_revenue,
        "notifications_sent": len(notifications),
        "sports_breakdown": sports_breakdown,
    }


# ---------------------------------------------------------------------------
# Frontend Page Routes (Templates)
# ---------------------------------------------------------------------------
@app.route("/")
def index_page() -> str:
    return render_template(
        "index.html",
        active_page="events",
        runtime_mode=RUNTIME_MODE,
        aws_region=AWS_REGION,
    )


@app.route("/tickets")
def tickets_page() -> str:
    return render_template(
        "tickets.html",
        active_page="tickets",
        runtime_mode=RUNTIME_MODE,
        aws_region=AWS_REGION,
    )


@app.route("/organizer")
def organizer_page() -> str:
    return render_template(
        "organizer.html",
        active_page="organizer",
        runtime_mode=RUNTIME_MODE,
        aws_region=AWS_REGION,
    )


@app.route("/cloud-architecture")
def cloud_architecture_page() -> str:
    return render_template(
        "cloud_architecture.html",
        active_page="cloud",
        runtime_mode=RUNTIME_MODE,
        aws_region=AWS_REGION,
        diagnostics=RUNTIME_DIAGNOSTICS,
    )


# ---------------------------------------------------------------------------
# REST API Endpoints
# ---------------------------------------------------------------------------
@app.route("/favicon.ico")
def favicon():
    return ("", 204)


@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify(
        {
            "status": "ok",
            "service": "SportSphere API",
            "runtime_mode": RUNTIME_MODE,
            "diagnostics": RUNTIME_DIAGNOSTICS,
            "timestamp": utc_now_iso(),
        }
    )


@app.route("/api/stats", methods=["GET"])
def api_stats():
    try:
        events = DATA_STORE.list_events()
        bookings = DATA_STORE.list_bookings()
        notifications = DATA_STORE.list_notifications()
        return jsonify(
            {
                "runtime_mode": RUNTIME_MODE,
                "stats": compute_stats(events, bookings, notifications),
            }
        )
    except Exception as exc:
        logger.exception("Error computing platform stats")
        return jsonify({"error": f"Failed to load platform stats: {exc}"}), 500


@app.route("/api/events", methods=["GET"])
def api_list_events():
    try:
        sport_filter = request.args.get("sport", "").strip()
        status_filter = request.args.get("status", "").strip()
        query = request.args.get("q", "").strip().lower()

        events = DATA_STORE.list_events()
        if sport_filter and sport_filter.lower() != "all":
            events = [e for e in events if e.get("sport", "").lower() == sport_filter.lower()]
        if status_filter and status_filter.lower() != "all":
            events = [e for e in events if e.get("status", "").lower() == status_filter.lower()]
        if query:
            events = [
                e
                for e in events
                if query in e.get("title", "").lower()
                or query in e.get("venue", "").lower()
                or query in e.get("city", "").lower()
                or query in e.get("home_team", "").lower()
                or query in e.get("away_team", "").lower()
                or query in e.get("league", "").lower()
            ]
        return jsonify({"events": events, "count": len(events), "runtime_mode": RUNTIME_MODE})
    except Exception as exc:
        logger.exception("Error listing events")
        return jsonify({"error": f"Unable to fetch events: {exc}"}), 500


@app.route("/api/events/<event_id>", methods=["GET"])
def api_get_event(event_id: str):
    try:
        event = DATA_STORE.get_event(event_id)
        if not event:
            return jsonify({"error": f"Event '{event_id}' not found."}), 404
        return jsonify({"event": event, "runtime_mode": RUNTIME_MODE})
    except Exception as exc:
        logger.exception("Error fetching event %s", event_id)
        return jsonify({"error": f"Unable to fetch event: {exc}"}), 500


@app.route("/api/events", methods=["POST"])
def api_create_event():
    payload = request.get_json(silent=True) or {}
    cleaned, err = validate_event_payload(payload, is_update=False)
    if err or cleaned is None:
        return jsonify({"error": err}), 400

    if "tiers" not in cleaned:
        cleaned["tiers"] = [
            {
                "tier_id": "vip_box",
                "name": "VIP Hospitality Lounge",
                "section": "Executive Suite",
                "price": 4999.0,
                "total_seats": 100,
                "available_seats": 100,
            },
            {
                "tier_id": "club_pavilion",
                "name": "Club Pavilion",
                "section": "Lower West Stand",
                "price": 2499.0,
                "total_seats": 400,
                "available_seats": 400,
            },
            {
                "tier_id": "lower_sideline",
                "name": "Lower Bowl Sideline",
                "section": "East Touchline",
                "price": 1499.0,
                "total_seats": 1000,
                "available_seats": 1000,
            },
            {
                "tier_id": "general_stand",
                "name": "General Supporters Stand",
                "section": "North & South Curves",
                "price": 799.0,
                "total_seats": 2000,
                "available_seats": 2000,
            },
        ]

    total_cap = sum(int(t["total_seats"]) for t in cleaned["tiers"])
    avail_cap = sum(int(t["available_seats"]) for t in cleaned["tiers"])
    now = utc_now_iso()
    event = {
        "event_id": f"EVT-{datetime.now(timezone.utc).year}-{uuid.uuid4().hex[:4].upper()}",
        **cleaned,
        "total_capacity": total_cap,
        "available_seats": avail_cap,
        "created_at": now,
        "updated_at": now,
    }

    try:
        saved = DATA_STORE.put_event(event)
        notification = SNS_DISPATCHER.dispatch(
            notification_type="EVENT_CREATED",
            subject=f"[SportSphere] New Event Published: {saved['title']}",
            message=(
                f"{saved['sport']} fixture {saved['home_team']} vs {saved['away_team']} "
                f"is now listed at {saved['venue']}, {saved['city']} on {saved['event_date']} "
                f"({saved['total_capacity']} seats)."
            ),
            recipient="Event Operations & Subscribers",
            event_id=saved["event_id"],
        )
        return jsonify({"event": saved, "notification": notification}), 201
    except Exception as exc:
        logger.exception("Error creating event")
        return jsonify({"error": f"Failed to create event: {exc}"}), 500


@app.route("/api/events/<event_id>", methods=["PUT"])
def api_update_event(event_id: str):
    existing = DATA_STORE.get_event(event_id)
    if not existing:
        return jsonify({"error": f"Event '{event_id}' not found."}), 404

    payload = request.get_json(silent=True) or {}
    cleaned, err = validate_event_payload(payload, is_update=True)
    if err or cleaned is None:
        return jsonify({"error": err}), 400

    updated = copy.deepcopy(existing)
    for key in (
        "title",
        "sport",
        "league",
        "home_team",
        "away_team",
        "venue",
        "city",
        "event_date",
        "event_time",
        "gates_open",
        "status",
        "description",
        "image_url",
    ):
        if payload.get(key) not in (None, ""):
            updated[key] = cleaned[key]

    if "tiers" in cleaned:
        updated["tiers"] = cleaned["tiers"]
        updated["total_capacity"] = sum(int(t["total_seats"]) for t in updated["tiers"])
        updated["available_seats"] = sum(int(t["available_seats"]) for t in updated["tiers"])

    updated["updated_at"] = utc_now_iso()

    try:
        saved = DATA_STORE.put_event(updated)
        notification = None
        if existing.get("status") != saved.get("status") or existing.get("event_time") != saved.get("event_time"):
            notification = SNS_DISPATCHER.dispatch(
                notification_type="MATCHDAY_ALERT",
                subject=f"[SportSphere] Event Update: {saved['title']} ({saved['status']})",
                message=(
                    f"Status updated to '{saved['status']}' for {saved['title']} at {saved['venue']} "
                    f"({saved['event_date']} {saved['event_time']})."
                ),
                recipient="All Event Ticket Holders",
                event_id=saved["event_id"],
            )
        return jsonify({"event": saved, "notification": notification})
    except Exception as exc:
        logger.exception("Error updating event %s", event_id)
        return jsonify({"error": f"Failed to update event: {exc}"}), 500


@app.route("/api/events/<event_id>", methods=["DELETE"])
def api_delete_event(event_id: str):
    existing = DATA_STORE.get_event(event_id)
    if not existing:
        return jsonify({"error": f"Event '{event_id}' not found."}), 404

    force = request.args.get("force", "false").lower() == "true"
    bookings = DATA_STORE.list_bookings()
    active_for_event = [
        b
        for b in bookings
        if b.get("event_id") == event_id and b.get("booking_status") in ("CONFIRMED", "CHECKED_IN")
    ]
    if active_for_event and not force:
        return (
            jsonify(
                {
                    "error": (
                        f"Cannot delete event with {len(active_for_event)} active ticket booking(s). "
                        "Cancel bookings first or update event status to Cancelled."
                    )
                }
            ),
            409,
        )

    try:
        deleted = DATA_STORE.delete_event(event_id)
        if not deleted:
            return jsonify({"error": f"Event '{event_id}' not found."}), 404
        SNS_DISPATCHER.dispatch(
            notification_type="MATCHDAY_ALERT",
            subject=f"[SportSphere] Event Removed: {existing['title']}",
            message=f"Event {existing['title']} ({event_id}) was removed from active schedules.",
            recipient="Event Operations",
            event_id=event_id,
        )
        return jsonify({"message": f"Event '{existing['title']}' deleted.", "event_id": event_id})
    except Exception as exc:
        logger.exception("Error deleting event %s", event_id)
        return jsonify({"error": f"Failed to delete event: {exc}"}), 500


@app.route("/api/bookings", methods=["GET"])
def api_list_bookings():
    try:
        email = request.args.get("email", "").strip().lower()
        booking_id = request.args.get("booking_id", "").strip().upper()
        event_id = request.args.get("event_id", "").strip()
        status = request.args.get("status", "").strip().upper()
        query = request.args.get("q", "").strip().lower()

        bookings = DATA_STORE.list_bookings()
        if email:
            bookings = [b for b in bookings if b.get("fan_email", "").lower() == email]
        if booking_id:
            bookings = [b for b in bookings if b.get("booking_id", "").upper() == booking_id]
        if event_id:
            bookings = [b for b in bookings if b.get("event_id") == event_id]
        if status and status != "ALL":
            bookings = [b for b in bookings if b.get("booking_status", "").upper() == status]
        if query:
            bookings = [
                b
                for b in bookings
                if query in b.get("booking_id", "").lower()
                or query in b.get("fan_name", "").lower()
                or query in b.get("fan_email", "").lower()
                or query in b.get("event_title", "").lower()
                or query in b.get("pass_code", "").lower()
            ]
        return jsonify({"bookings": bookings, "count": len(bookings), "runtime_mode": RUNTIME_MODE})
    except Exception as exc:
        logger.exception("Error listing bookings")
        return jsonify({"error": f"Unable to fetch bookings: {exc}"}), 500


@app.route("/api/bookings/<booking_id>", methods=["GET"])
def api_get_booking(booking_id: str):
    try:
        bk = DATA_STORE.get_booking(booking_id)
        if not bk:
            return jsonify({"error": f"Booking '{booking_id}' not found."}), 404
        return jsonify({"booking": bk, "runtime_mode": RUNTIME_MODE})
    except Exception as exc:
        logger.exception("Error fetching booking %s", booking_id)
        return jsonify({"error": f"Unable to fetch booking: {exc}"}), 500


@app.route("/api/bookings", methods=["POST"])
def api_create_booking():
    payload = request.get_json(silent=True) or {}
    event_id = str(payload.get("event_id", "")).strip()
    tier_id = str(payload.get("tier_id", "")).strip()
    fan_name = str(payload.get("fan_name", "")).strip()
    fan_email = str(payload.get("fan_email", "")).strip()
    fan_phone = str(payload.get("fan_phone", "")).strip()

    try:
        quantity = int(payload.get("quantity", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "Quantity must be an integer between 1 and 8."}), 400

    if not event_id or not tier_id:
        return jsonify({"error": "event_id and tier_id are required."}), 400
    if len(fan_name) < 2:
        return jsonify({"error": "Please enter a valid spectator full name."}), 400
    if not EMAIL_REGEX.match(fan_email):
        return jsonify({"error": "Please enter a valid email address for e-ticket delivery."}), 400
    if not PHONE_REGEX.match(fan_phone):
        return jsonify({"error": "Please enter a valid mobile number for SNS matchday alerts."}), 400
    if quantity < 1 or quantity > 8:
        return jsonify({"error": "You can book between 1 and 8 tickets per transaction."}), 400

    def build_booking(event: dict[str, Any], tier: dict[str, Any], sold_offset: int) -> dict[str, Any]:
        now = utc_now_iso()
        booking_id = f"SSP-{uuid.uuid4().hex[:6].upper()}"
        unit_price = float(tier["price"])
        subtotal = round(unit_price * quantity, 2)
        service_fee = round(subtotal * 0.05, 2)
        total_amount = round(subtotal + service_fee, 2)
        seat_numbers = build_seat_labels(tier["section"], sold_offset, quantity)
        team_tag = (
            "".join(w[0] for w in event["home_team"].split()[:2]).upper()
            + "".join(w[0] for w in event["away_team"].split()[:1]).upper()
        ) or "EVT"
        pass_code = f"GATE-{booking_id.split('-')[1]}-{team_tag}"
        return {
            "booking_id": booking_id,
            "event_id": event["event_id"],
            "event_title": event["title"],
            "sport": event["sport"],
            "venue": f"{event['venue']}, {event['city']}",
            "event_date": event["event_date"],
            "event_time": event["event_time"],
            "gates_open": event.get("gates_open", "17:00"),
            "fan_name": fan_name,
            "fan_email": fan_email,
            "fan_phone": fan_phone,
            "tier_id": tier["tier_id"],
            "tier_name": tier["name"],
            "section": tier["section"],
            "quantity": quantity,
            "unit_price": unit_price,
            "service_fee": service_fee,
            "total_amount": total_amount,
            "seat_numbers": seat_numbers,
            "booking_status": "CONFIRMED",
            "pass_code": pass_code,
            "checked_in_at": None,
            "created_at": now,
            "updated_at": now,
        }

    try:
        booking, updated_event = DATA_STORE.reserve_seats_and_create_booking(
            event_id=event_id,
            tier_id=tier_id,
            quantity=quantity,
            booking_builder=build_booking,
        )
        notification = SNS_DISPATCHER.dispatch(
            notification_type="BOOKING_CONFIRMED",
            subject=f"[SportSphere] Ticket Confirmed: {booking['event_title']} ({booking['booking_id']})",
            message=(
                f"Confirmed {booking['quantity']}x {booking['tier_name']} "
                f"({', '.join(booking['seat_numbers'])}) for {booking['fan_name']} at "
                f"{booking['venue']} on {booking['event_date']} {booking['event_time']}. "
                f"Pass Code: {booking['pass_code']}."
            ),
            recipient=booking["fan_email"],
            event_id=booking["event_id"],
            booking_id=booking["booking_id"],
        )
        return (
            jsonify(
                {
                    "booking": booking,
                    "event": updated_event,
                    "notification": notification,
                }
            ),
            201,
        )
    except KeyError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception("Booking failed")
        return jsonify({"error": f"Failed to complete booking: {exc}"}), 500


@app.route("/api/bookings/<booking_id>/cancel", methods=["POST"])
def api_cancel_booking(booking_id: str):
    try:
        booking, updated_event = DATA_STORE.release_seats_and_cancel_booking(booking_id)
        notification = SNS_DISPATCHER.dispatch(
            notification_type="BOOKING_CANCELLED",
            subject=f"[SportSphere] Booking Cancelled & Seats Released ({booking_id})",
            message=(
                f"Booking {booking_id} for {booking['fan_name']} ({booking['quantity']}x "
                f"{booking['tier_name']}) was cancelled. {booking['quantity']} seat(s) returned "
                f"to live inventory for {booking['event_title']}."
            ),
            recipient=booking["fan_email"],
            event_id=booking["event_id"],
            booking_id=booking["booking_id"],
        )
        return jsonify(
            {
                "booking": booking,
                "event": updated_event,
                "notification": notification,
            }
        )
    except KeyError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception("Cancellation failed for %s", booking_id)
        return jsonify({"error": f"Failed to cancel booking: {exc}"}), 500


@app.route("/api/bookings/<booking_id>/checkin", methods=["POST"])
def api_checkin_booking(booking_id: str):
    try:
        # Support lookup by either booking_id (SSP-...) or pass_code (GATE-...)
        target = DATA_STORE.get_booking(booking_id)
        if not target:
            all_bookings = DATA_STORE.list_bookings()
            target = next(
                (
                    b
                    for b in all_bookings
                    if b.get("pass_code", "").upper() == booking_id.upper()
                    or b.get("booking_id", "").upper() == booking_id.upper()
                ),
                None,
            )
        if not target:
            return jsonify({"error": f"No ticket found matching '{booking_id}'."}), 404
        if target["booking_status"] == "CANCELLED":
            return jsonify({"error": "Ticket was cancelled and is not valid for stadium entry."}), 400
        if target["booking_status"] == "CHECKED_IN":
            return (
                jsonify(
                    {
                        "error": f"Ticket {target['booking_id']} already checked in at {target['checked_in_at']}.",
                        "booking": target,
                    }
                ),
                409,
            )

        now = utc_now_iso()
        target["booking_status"] = "CHECKED_IN"
        target["checked_in_at"] = now
        target["updated_at"] = now
        saved = DATA_STORE.put_booking(target)

        notification = SNS_DISPATCHER.dispatch(
            notification_type="GATE_CHECKIN",
            subject=f"[SportSphere] Gate Check-In Verified ({saved['booking_id']})",
            message=(
                f"Spectator {saved['fan_name']} ({saved['quantity']}x {saved['tier_name']} - "
                f"{', '.join(saved['seat_numbers'])}) admitted at {saved['venue']}."
            ),
            recipient=saved["fan_email"],
            event_id=saved["event_id"],
            booking_id=saved["booking_id"],
        )
        return jsonify({"booking": saved, "notification": notification})
    except Exception as exc:
        logger.exception("Check-in failed for %s", booking_id)
        return jsonify({"error": f"Gate check-in failed: {exc}"}), 500


@app.route("/api/notifications", methods=["GET"])
def api_list_notifications():
    try:
        notif_type = request.args.get("type", "").strip().upper()
        event_id = request.args.get("event_id", "").strip()
        notifications = DATA_STORE.list_notifications()
        if notif_type and notif_type != "ALL":
            notifications = [
                n for n in notifications if n.get("notification_type", "").upper() == notif_type
            ]
        if event_id:
            notifications = [n for n in notifications if n.get("event_id") == event_id]
        return jsonify(
            {
                "notifications": notifications,
                "count": len(notifications),
                "runtime_mode": RUNTIME_MODE,
            }
        )
    except Exception as exc:
        logger.exception("Error fetching notifications")
        return jsonify({"error": f"Unable to fetch SNS logs: {exc}"}), 500


@app.route("/api/notifications/broadcast", methods=["POST"])
def api_broadcast_notification():
    payload = request.get_json(silent=True) or {}
    event_id = str(payload.get("event_id", "")).strip() or None
    notif_type = str(payload.get("notification_type", "MATCHDAY_ALERT")).strip().upper()
    subject = str(payload.get("subject", "")).strip()
    message = str(payload.get("message", "")).strip()

    if not subject or not message:
        return jsonify({"error": "Both subject and message are required for SNS broadcast."}), 400

    event_label = "All Stadium Venues"
    if event_id:
        ev = DATA_STORE.get_event(event_id)
        if not ev:
            return jsonify({"error": f"Event '{event_id}' not found."}), 404
        event_label = f"{ev['title']} Subscribers"

    try:
        record = SNS_DISPATCHER.dispatch(
            notification_type=notif_type,
            subject=f"[SportSphere] {subject}",
            message=message,
            recipient=event_label,
            event_id=event_id,
        )
        return jsonify({"notification": record}), 201
    except Exception as exc:
        logger.exception("Broadcast failed")
        return jsonify({"error": f"SNS broadcast failed: {exc}"}), 500


@app.route("/api/demo/reset", methods=["POST"])
def api_reset_demo():
    if RUNTIME_MODE != "local" or not isinstance(DATA_STORE, LocalDemoStore):
        return jsonify({"error": "Demo reset is only available in Local Demo Mode."}), 403
    seed = DATA_STORE.reset_seed()
    return jsonify(
        {
            "message": "Local demo database restored to initial realistic sports data.",
            "events_count": len(seed["events"]),
            "bookings_count": len(seed["bookings"]),
        }
    )


@app.errorhandler(404)
def handle_404(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    return render_template(
        "index.html",
        active_page="events",
        runtime_mode=RUNTIME_MODE,
        aws_region=AWS_REGION,
    ), 404


@app.errorhandler(500)
def handle_500(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Internal server error."}), 500
    return jsonify({"error": "Internal server error."}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "0.0.0.0")
    logger.info("Launching SportSphere on http://127.0.0.1:%s (mode=%s)", port, RUNTIME_MODE)
    app.run(host=host, port=port, debug=False)
