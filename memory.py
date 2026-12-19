import os
import json
import re
from pathlib import Path
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from dotenv import load_dotenv
from hindsight_client import Hindsight

load_dotenv()

BANK = "incident-memory"
BASE_DIR = Path(__file__).parent
RECORD_FILE = BASE_DIR / "incident_records.json"
NOTIFICATION_FILE = BASE_DIR / "incident_notifications.json"

VALID_STATUSES = ["Open", "Investigating", "Resolved"]

SLA_HOURS = {
    "Critical": 4,
    "High": 8,
    "Medium": 24,
    "Low": 72
}


def current_time():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def classify_severity(error):
    text = str(error).lower()

    critical_words = [
        "system down", "complete outage", "data loss",
        "database down", "server down", "system failure",
        "security breach", "data corruption", "critical failure"
    ]

    high_words = [
        "service unavailable", "payment failed",
        "authentication failed", "server failure",
        "database failure", "multiple users",
        "api unavailable", "connection refused"
    ]

    medium_words = [
        "timeout", "slow", "not responding",
        "intermittent", "partial failure",
        "performance", "delayed", "retry"
    ]

    if any(word in text for word in critical_words):
        return "Critical"

    if any(word in text for word in high_words):
        return "High"

    if any(word in text for word in medium_words):
        return "Medium"

    return "Low"


def create_client():
    base_url = os.getenv("HINDSIGHT_BASE_URL")
    api_key = os.getenv("HINDSIGHT_API_KEY")

    if not base_url or not api_key:
        raise ValueError(
            "HINDSIGHT_BASE_URL or HINDSIGHT_API_KEY "
            "is missing from .env"
        )

    return Hindsight(
        base_url=base_url,
        api_key=api_key
    )


def parse_datetime(value):
    if not value:
        return None

    try:
        return datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def get_sla_hours(severity):
    return SLA_HOURS.get(severity, 72)


def calculate_sla_deadline(created_at, severity):
    created = parse_datetime(created_at) or datetime.now()

    deadline = created + timedelta(
        hours=get_sla_hours(severity)
    )

    return deadline.strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path, default):
    if not path.exists():
        return default

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    except (json.JSONDecodeError, OSError):
        return default


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )


# ==========================================
# INCIDENT RECORD MANAGEMENT
# ==========================================

def get_incident_records():
    records = _read_json(RECORD_FILE, [])

    if not isinstance(records, list):
        return []

    for record in records:
        record.setdefault("status", "Resolved")
        record.setdefault("assigned_to", "Unassigned")
        record.setdefault("notes", "")
        record.setdefault("created_at", record.get("date", ""))
        record.setdefault("updated_at", record.get("date", ""))
        record.setdefault("status_history", [])
        record.setdefault("resolved_at", None)

        severity = record.get(
            "severity"
        ) or classify_severity(record.get("error", ""))

        record.setdefault("severity", severity)

        record.setdefault(
            "sla_hours",
            get_sla_hours(severity)
        )

        record.setdefault(
            "sla_deadline",
            calculate_sla_deadline(
                record.get("created_at") or record.get("date"),
                severity
            )
        )

    return records


def save_incident_records(records):
    _write_json(RECORD_FILE, records)


# ==========================================
# NOTIFICATION MANAGEMENT
# ==========================================

def get_notifications():
    data = _read_json(NOTIFICATION_FILE, [])

    return data if isinstance(data, list) else []


def save_notifications(notifications):
    _write_json(NOTIFICATION_FILE, notifications)


def add_notification(
    title,
    message,
    kind="info",
    incident_id=None,
    event_key=None
):
    notifications = get_notifications()

    if event_key and any(
        n.get("event_key") == event_key
        for n in notifications
    ):
        return

    notifications.append({
        "id": f"NOT{int(datetime.now().timestamp() * 1000000)}",
        "title": title,
        "message": message,
        "type": kind,
        "incident_id": incident_id,
        "created_at": current_time(),
        "read": False,
        "event_key": event_key
    })

    save_notifications(notifications)


def mark_notification_read(notification_id):
    notifications = get_notifications()

    for item in notifications:
        if item.get("id") == notification_id:
            item["read"] = True
            break

    save_notifications(notifications)


def mark_all_notifications_read():
    notifications = get_notifications()

    for item in notifications:
        item["read"] = True

    save_notifications(notifications)


def delete_read_notifications():
    notifications = get_notifications()

    save_notifications([
        n for n in notifications
        if not n.get("read")
    ])


def check_overdue_notifications(records=None):
    records = (
        records
        if records is not None
        else get_incident_records()
    )

    now = datetime.now()

    for record in records:
        if record.get("status") == "Resolved":
            continue

        deadline = parse_datetime(
            record.get("sla_deadline")
        )

        if deadline and now > deadline:
            incident_id = record.get("id", "Unknown")

            add_notification(
                "SLA deadline exceeded",
                (
                    f"{incident_id} is overdue. "
                    f"Assigned to: "
                    f"{record.get('assigned_to', 'Unassigned')}."
                ),
                "overdue",
                incident_id,
                (
                    f"overdue:{incident_id}:"
                    f"{record.get('sla_deadline')}"
                )
            )


# ==========================================
# CREATE INCIDENT
# ==========================================

def store_incident(
    error,
    cause=None,
    solution=None,
    assigned_to="Unassigned",
    status="Open"
):
    if status not in VALID_STATUSES:
        raise ValueError("Invalid incident status.")

    if not error or not str(error).strip():
        raise ValueError("Error message cannot be empty.")

    records = get_incident_records()

    numbers = []

    for record in records:
        match = re.search(
            r"\d+",
            record.get("id", "")
        )

        if match:
            numbers.append(int(match.group()))

    incident_id = (
        f"INC{max(numbers, default=0) + 1:03d}"
    )

    now = current_time()
    severity = classify_severity(error)

    deadline = calculate_sla_deadline(
        now,
        severity
    )

    record = {
        "id": incident_id,
        "error": str(error).strip(),
        "cause": cause or "Not specified",
        "solution": solution or "Not specified",
        "severity": severity,
        "status": status,
        "assigned_to": assigned_to or "Unassigned",
        "notes": "",
        "date": now,
        "created_at": now,
        "updated_at": now,
        "resolved_at": now if status == "Resolved" else None,
        "sla_hours": get_sla_hours(severity),
        "sla_deadline": deadline,
        "status_history": [
            {
                "status": status,
                "date": now
            }
        ]
    }

    records.append(record)
    save_incident_records(records)

    add_notification(
        "New incident created",
        f"{incident_id} was created with {severity} severity.",
        "critical" if severity == "Critical" else "info",
        incident_id,
        f"created:{incident_id}"
    )

    if severity == "Critical":
        add_notification(
            "Critical incident detected",
            f"{incident_id}: {record['error']}",
            "critical",
            incident_id,
            f"critical:{incident_id}"
        )

    if assigned_to and assigned_to != "Unassigned":
        add_notification(
            "Incident assigned",
            f"{incident_id} was assigned to {assigned_to}.",
            "assignment",
            incident_id,
            f"assignment:{incident_id}:{assigned_to}"
        )

    incident_text = (
        f"Incident ID: {incident_id}\n"
        f"Error: {record['error']}\n"
        f"Cause: {record['cause']}\n"
        f"Solution: {record['solution']}\n"
        f"Severity: {severity}\n"
        f"Status: {status}\n"
        f"Assigned To: {record['assigned_to']}\n"
        f"SLA Deadline: {deadline}\n"
        f"Date: {now}"
    )

    # Save locally even if Hindsight is temporarily unavailable.
    try:
        create_client().retain(
            bank_id=BANK,
            content=incident_text
        )

    except Exception as exc:
        add_notification(
            "Hindsight memory save failed",
            (
                f"{incident_id} was saved locally, "
                f"but Hindsight retain failed: {exc}"
            ),
            "warning",
            incident_id,
            f"hindsight-retain-failed:{incident_id}"
        )

    return incident_id


# ==========================================
# UPDATE INCIDENT
# ==========================================

def update_incident(
    incident_id,
    status=None,
    assigned_to=None,
    notes=None,
    solution=None
):
    records = get_incident_records()

    target = next(
        (
            r for r in records
            if r.get("id") == incident_id
        ),
        None
    )

    if target is None:
        raise ValueError("Incident not found.")

    old_assignee = target.get(
        "assigned_to",
        "Unassigned"
    )

    old_status = target.get("status", "Open")

    if status is not None:
        if status not in VALID_STATUSES:
            raise ValueError("Invalid incident status.")

        if old_status != status:
            now = current_time()

            target["status"] = status

            target.setdefault(
                "status_history",
                []
            ).append({
                "status": status,
                "date": now
            })

            target["resolved_at"] = (
                now if status == "Resolved" else None
            )

            if status == "Resolved":
                add_notification(
                    "Incident resolved",
                    f"{incident_id} was marked as resolved.",
                    "success",
                    incident_id,
                    f"resolved:{incident_id}:{now}"
                )

    if assigned_to is not None:
        new_assignee = (
            assigned_to.strip() or "Unassigned"
        )

        target["assigned_to"] = new_assignee

        if (
            new_assignee != old_assignee
            and new_assignee != "Unassigned"
        ):
            add_notification(
                "Incident assigned or reassigned",
                f"{incident_id} was assigned to {new_assignee}.",
                "assignment",
                incident_id,
                (
                    f"assignment:{incident_id}:"
                    f"{new_assignee}:{current_time()}"
                )
            )

    if notes is not None:
        target["notes"] = notes

    if solution is not None:
        target["solution"] = solution

    target["updated_at"] = current_time()

    save_incident_records(records)

    return target


def get_incident_by_id(incident_id):
    return next(
        (
            r for r in get_incident_records()
            if r.get("id") == incident_id
        ),
        None
    )


# ==========================================
# HINDSIGHT SEARCH
# ==========================================

async def search_incident(error):
    client = create_client()

    result = await client.arecall(
        bank_id=BANK,
        query=error
    )

    return result.results


# ==========================================
# SIMILARITY DETECTION
# ==========================================

def calculate_similarity(new_error, previous_error):

    def clean_words(text):
        return set(
            re.findall(r"\w+", str(text).lower())
        )

    new_words = clean_words(new_error)
    old_words = clean_words(previous_error)

    if not new_words or not old_words:
        return 0

    common = new_words & old_words

    word_score = len(common) / len(
        new_words | old_words
    )

    sequence_score = SequenceMatcher(
        None,
        str(new_error).lower(),
        str(previous_error).lower()
    ).ratio()

    containment_score = len(common) / min(
        len(new_words),
        len(old_words)
    )

    score = (
        word_score * 0.40
        + sequence_score * 0.20
        + containment_score * 0.40
    )

    return round(score, 3)


def find_similar_incidents(error):
    matching = []

    for record in get_incident_records():
        score = calculate_similarity(
            error,
            record.get("error", "")
        )

        if score >= 0.25:
            matching.append({
                "id": record.get("id"),
                "error": record.get("error"),
                "cause": record.get("cause"),
                "solution": record.get("solution"),
                "severity": record.get(
                    "severity",
                    classify_severity(
                        record.get("error", "")
                    )
                ),
                "status": record.get("status", "Unknown"),
                "assigned_to": record.get(
                    "assigned_to",
                    "Unassigned"
                ),
                "date": record.get("date"),
                "score": score
            })

    matching.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    return matching