import asyncio
import io
import re
from datetime import datetime, timedelta
from xml.sax.saxutils import escape

import pandas as pd
import streamlit as st

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)

from memory import (
    search_incident,
    store_incident,
    get_incident_records,
    get_incident_by_id,
    update_incident,
    find_similar_incidents,
    classify_severity,
    get_notifications,
    mark_notification_read,
    mark_all_notifications_read,
    delete_read_notifications,
    check_overdue_notifications
)


# ==========================================
# CONFIGURATION
# ==========================================

st.set_page_config(
    page_title="Incident Memory Agent",
    page_icon="🛡️",
    layout="wide"
)

SLA_HOURS = {
    "Critical": 4,
    "High": 8,
    "Medium": 24,
    "Low": 72
}

STATUSES = [
    "Open",
    "Investigating",
    "Resolved"
]

SEVERITIES = [
    "Critical",
    "High",
    "Medium",
    "Low"
]


# ==========================================
# SESSION STATE
# ==========================================

defaults = {
    "total_searches": 0,
    "known_incidents": 0,
    "unknown_incidents": 0,
    "search_history": []
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# ==========================================
# DESIGN
# ==========================================

st.markdown("""
<style>
.stApp {
    background-color: #080d18;
    color: white;
}

section[data-testid="stSidebar"] {
    background-color: #101827;
}

h1, h2, h3 {
    color: white;
}

.metric-card {
    background: #121d30;
    padding: 17px;
    border-radius: 12px;
    border: 1px solid #263750;
    text-align: center;
}

.metric-number {
    font-size: 28px;
    font-weight: bold;
    color: #55c8ff;
}

.metric-label {
    color: #aab8ca;
    font-size: 14px;
}
</style>
""", unsafe_allow_html=True)


# ==========================================
# GENERAL HELPERS
# ==========================================

def get_severity(record):
    return (
        record.get("severity")
        or classify_severity(record.get("error", ""))
    )


def get_status(record):
    return record.get("status", "Unknown")


def severity_badge(value):
    symbols = {
        "Critical": "🔴",
        "High": "🟠",
        "Medium": "🟡",
        "Low": "🟢"
    }

    return symbols.get(value, "⚪") + " " + value


def status_badge(value):
    symbols = {
        "Open": "🟠",
        "Investigating": "🔵",
        "Resolved": "🟢"
    }

    return symbols.get(value, "⚪") + " " + value


def parse_datetime(value):
    if not value:
        return None

    try:
        result = pd.to_datetime(
            value,
            errors="coerce"
        )

        return None if pd.isna(result) else result.to_pydatetime()

    except Exception:
        return None


def created_time(record):
    return (
        parse_datetime(record.get("created_at"))
        or parse_datetime(record.get("date"))
        or datetime.now()
    )


def resolved_time(record):
    history = record.get("status_history", [])

    for item in reversed(history):
        if item.get("status") == "Resolved":
            return parse_datetime(item.get("date"))

    return parse_datetime(record.get("resolved_at"))


# ==========================================
# SLA HELPERS
# ==========================================

def get_deadline(record):
    return (
        parse_datetime(record.get("sla_deadline"))
        or created_time(record)
        + timedelta(
            hours=SLA_HOURS.get(
                get_severity(record),
                72
            )
        )
    )


def sla_status(record):
    deadline = get_deadline(record)

    if get_status(record) == "Resolved":
        resolved = resolved_time(record)

        if resolved is None:
            return "Resolution time unavailable"

        if resolved <= deadline:
            return "Resolved On Time"

        return "SLA Breached"

    if datetime.now() > deadline:
        return "Overdue"

    return "On Track"


def remaining(deadline):
    seconds = int(
        (deadline - datetime.now()).total_seconds()
    )

    if seconds <= 0:
        return "Deadline passed"

    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60

    if days:
        return f"{days}d {hours}h remaining"

    if hours:
        return f"{hours}h {minutes}m remaining"

    return f"{minutes}m remaining"


# ==========================================
# HINDSIGHT HELPERS
# ==========================================

def get_text(item):
    if isinstance(item, str):
        return item

    if isinstance(item, dict):
        for key in [
            "content",
            "text",
            "fact",
            "memory",
            "snippet"
        ]:
            if item.get(key):
                return str(item[key])

    for key in [
        "content",
        "text",
        "fact",
        "memory",
        "snippet"
    ]:
        value = getattr(item, key, None)

        if value:
            return str(value)

    return str(item)


def incident_id_from_text(text):
    match = re.search(
        r"INC\d+",
        text.upper()
    )

    return match.group(0) if match else "Previous incident"


def solution_from_text(text):
    match = re.search(
        r"(?:resolved by|fixed by|solution:)\s*(.+)",
        text,
        re.IGNORECASE
    )

    return (
        match.group(1).strip()
        if match
        else "Solution details not found."
    )


# ==========================================
# EXCEL REPORT
# ==========================================

def excel_report(records):
    rows = []

    for record in records:
        rows.append({
            "Incident ID": record.get("id", ""),
            "Error": record.get("error", ""),
            "Root Cause": record.get("cause", ""),
            "Resolution": record.get("solution", ""),
            "Severity": get_severity(record),
            "Status": get_status(record),
            "Assigned To": record.get(
                "assigned_to",
                "Unassigned"
            ),
            "SLA Deadline": get_deadline(
                record
            ).strftime("%Y-%m-%d %H:%M"),
            "SLA Status": sla_status(record),
            "Investigation Notes": record.get("notes", ""),
            "Created": record.get(
                "created_at",
                record.get("date", "")
            ),
            "Updated": record.get("updated_at", "")
        })

    output = io.BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl"
    ) as writer:

        pd.DataFrame(rows).to_excel(
            writer,
            index=False,
            sheet_name="Incidents"
        )

        pd.DataFrame({
            "Status": STATUSES,
            "Count": [
                sum(
                    get_status(r) == s
                    for r in records
                )
                for s in STATUSES
            ]
        }).to_excel(
            writer,
            index=False,
            sheet_name="Status Summary"
        )

    output.seek(0)

    return output.getvalue()


# ==========================================
# PDF REPORT
# ==========================================

def pdf_report(record):
    output = io.BytesIO()

    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=40,
        leftMargin=40,
        topMargin=45,
        bottomMargin=40
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        fontSize=20,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#17365D"),
        spaceAfter=20
    )

    fields = [
        ["Field", "Details"],
        ["Incident ID", record.get("id", "")],
        ["Error", record.get("error", "")],
        ["Root Cause", record.get("cause", "")],
        ["Resolution", record.get("solution", "")],
        ["Severity", get_severity(record)],
        ["Status", get_status(record)],
        ["Assigned To", record.get("assigned_to", "Unassigned")],
        [
            "SLA Deadline",
            get_deadline(record).strftime("%Y-%m-%d %H:%M")
        ],
        ["SLA Status", sla_status(record)],
        ["Investigation Notes", record.get("notes", "")],
        [
            "Created",
            record.get("created_at", record.get("date", ""))
        ],
        ["Last Updated", record.get("updated_at", "")]
    ]

    table_data = []

    for row in fields:
        table_data.append([
            Paragraph(
                escape(str(row[0])),
                styles["BodyText"]
            ),
            Paragraph(
                escape(str(row[1])),
                styles["BodyText"]
            )
        ])

    table = Table(
        table_data,
        colWidths=[125, 345]
    )

    table.setStyle(TableStyle([
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            colors.HexColor("#17365D")
        ),
        (
            "TEXTCOLOR",
            (0, 0),
            (-1, 0),
            colors.white
        ),
        (
            "BACKGROUND",
            (0, 1),
            (0, -1),
            colors.HexColor("#DCE6F1")
        ),
        (
            "GRID",
            (0, 0),
            (-1, -1),
            0.5,
            colors.grey
        ),
        (
            "VALIGN",
            (0, 0),
            (-1, -1),
            "TOP"
        ),
        (
            "LEFTPADDING",
            (0, 0),
            (-1, -1),
            8
        ),
        (
            "RIGHTPADDING",
            (0, 0),
            (-1, -1),
            8
        ),
        (
            "TOPPADDING",
            (0, 0),
            (-1, -1),
            9
        ),
        (
            "BOTTOMPADDING",
            (0, 0),
            (-1, -1),
            9
        )
    ]))

    story = [
        Paragraph("INCIDENT REPORT", title_style),
        Paragraph(
            "Incident Operations Center",
            styles["Normal"]
        ),
        Spacer(1, 20),
        table,
        Spacer(1, 20),
        Paragraph(
            "Generated by Incident Memory Agent",
            styles["Normal"]
        )
    ]

    document.build(story)

    output.seek(0)

    return output.getvalue()


# ==========================================
# LOAD DATA AND CHECK NOTIFICATIONS
# ==========================================

records = get_incident_records()

check_overdue_notifications(records)

notifications = get_notifications()

unread_count = sum(
    not n.get("read", False)
    for n in notifications
)


# ==========================================
# SIDEBAR
# ==========================================

st.sidebar.title("🛡️ Incident Memory Agent")

st.sidebar.caption(
    "Incident Operations Center"
)

st.sidebar.markdown("---")

st.sidebar.subheader("System Status")

st.sidebar.write("● Hindsight Memory Configured")
st.sidebar.write("● BAND Agent Configured")
st.sidebar.write("● SLA Monitoring Active")

st.sidebar.write(
    f"🔔 {unread_count} unread notification(s)"
)

st.sidebar.markdown("---")

st.sidebar.subheader("Architecture")

architecture = [
    "1. Error Detection",
    "2. Hindsight Memory Search",
    "3. Similarity Detection",
    "4. Severity Classification",
    "5. Solution Recommendation",
    "6. Incident Lifecycle",
    "7. SLA Monitoring",
    "8. Escalation Alerts",
    "9. Incident Analytics",
    "10. Report Generation",
    "11. Notification Center"
]

for item in architecture:
    st.sidebar.write(item)

st.sidebar.markdown("---")

st.sidebar.caption(
    "Incident Memory Agent | Demo"
)


# ==========================================
# MAIN DASHBOARD
# ==========================================

st.title("🛡️ Incident Operations Dashboard")

st.caption(
    "Monitor, investigate and manage incidents "
    "using previous incident memory."
)

total = st.session_state.total_searches
known = st.session_state.known_incidents
unknown = st.session_state.unknown_incidents

rate = known / total * 100 if total else 0

cols = st.columns(4)

metrics = [
    (total, "Total Searches"),
    (known, "Known Incidents"),
    (unknown, "Unknown Incidents"),
    (f"{rate:.0f}%", "Match Rate")
]

for col, (number, label) in zip(cols, metrics):
    with col:
        st.markdown(f"""
        <div class="metric-card">
            <div class="metric-number">{number}</div>
            <div class="metric-label">{label}</div>
        </div>
        """, unsafe_allow_html=True)


# ==========================================
# NOTIFICATION CENTER
# ==========================================

st.markdown("---")

st.title(
    f"🔔 Notification Center ({unread_count} unread)"
)

ncol1, ncol2 = st.columns(2)

with ncol1:
    if st.button(
        "Mark all as read",
        use_container_width=True
    ):
        mark_all_notifications_read()
        st.rerun()

with ncol2:
    if st.button(
        "Clear read notifications",
        use_container_width=True
    ):
        delete_read_notifications()
        st.rerun()


if notifications:

    for note in reversed(notifications[-100:]):

        icon = {
            "critical": "🚨",
            "overdue": "⏰",
            "assignment": "👤",
            "success": "✅",
            "warning": "⚠️",
            "info": "ℹ️"
        }.get(
            note.get("type"),
            "🔔"
        )

        with st.container(border=True):

            c1, c2 = st.columns([5, 1])

            with c1:
                st.write(
                    f"{icon} **{note.get('title', 'Notification')}**"
                )

                st.write(
                    note.get("message", "")
                )

                st.caption(
                    f"{note.get('created_at', '')} | "
                    f"{note.get('incident_id') or 'General'} | "
                    f"{'Read' if note.get('read') else 'Unread'}"
                )

            with c2:
                if not note.get("read"):

                    if st.button(
                        "Mark read",
                        key=f"read_{note.get('id')}"
                    ):
                        mark_notification_read(
                            note.get("id")
                        )

                        st.rerun()

else:
    st.info(
        "No notifications yet. New critical incidents, "
        "assignments and SLA breaches will appear here."
    )


# ==========================================
# SLA MONITORING
# ==========================================

st.markdown("---")

st.title("⏱️ SLA Monitoring & Escalation")

sla_names = [
    "On Track",
    "Overdue",
    "Resolved On Time",
    "SLA Breached"
]

sla_counts = {
    name: sum(
        sla_status(r) == name
        for r in records
    )
    for name in sla_names
}

cols = st.columns(4)

for col, name in zip(cols, sla_names):
    with col:
        st.markdown(f"""
        <div class="metric-card">
            <div class="metric-number">{sla_counts[name]}</div>
            <div class="metric-label">{name}</div>
        </div>
        """, unsafe_allow_html=True)


overdue = [
    r for r in records
    if sla_status(r) == "Overdue"
]

breached = [
    r for r in records
    if sla_status(r) == "SLA Breached"
]

if overdue:
    st.error(
        f"🚨 {len(overdue)} active incident(s) "
        "have crossed their SLA deadline."
    )

if breached:
    st.warning(
        f"⚠️ {len(breached)} resolved incident(s) "
        "missed their SLA deadline."
    )

if not overdue and not breached:
    st.success("No SLA breaches detected.")


if records:

    sla_table = []

    for record in records:
        deadline = get_deadline(record)

        sla_table.append({
            "Incident ID": record.get("id"),
            "Severity": get_severity(record),
            "Status": get_status(record),
            "Assigned To": record.get(
                "assigned_to",
                "Unassigned"
            ),
            "SLA Deadline": deadline.strftime(
                "%Y-%m-%d %H:%M"
            ),
            "SLA Result": sla_status(record),
            "Time Remaining": (
                remaining(deadline)
                if get_status(record) != "Resolved"
                else "-"
            )
        })

    st.dataframe(
        pd.DataFrame(sla_table),
        use_container_width=True,
        hide_index=True
    )

else:
    st.info(
        "No incidents available for SLA monitoring."
    )


# ==========================================
# PRIORITY ESCALATION
# ==========================================

st.subheader("🚨 Priority Escalation")

priority = [
    r for r in records
    if get_severity(r) in ["Critical", "High"]
    and get_status(r) != "Resolved"
]

if priority:

    for record in priority:

        with st.container(border=True):

            st.write(
                f"**{record.get('id')}** — "
                f"{severity_badge(get_severity(record))}"
            )

            st.write(
                "Error:",
                record.get("error", "")
            )

            st.write(
                "Assigned To:",
                record.get("assigned_to", "Unassigned")
            )

            st.write(
                "SLA:",
                sla_status(record)
            )

else:
    st.success(
        "No active Critical or High priority incidents."
    )


# ==========================================
# INCIDENT LIFECYCLE OVERVIEW
# ==========================================

st.markdown("---")

st.subheader("📌 Incident Lifecycle Overview")

status_counts = {
    status: sum(
        get_status(r) == status
        for r in records
    )
    for status in STATUSES
}

cols = st.columns(3)

for col, status in zip(cols, STATUSES):
    with col:
        st.markdown(f"""
        <div class="metric-card">
            <div class="metric-number">{status_counts[status]}</div>
            <div class="metric-label">{status}</div>
        </div>
        """, unsafe_allow_html=True)

if records:
    st.bar_chart(
        pd.Series(
            status_counts,
            name="Incidents"
        )
    )


# ==========================================
# SEVERITY ANALYTICS
# ==========================================

st.markdown("---")

st.subheader("🚨 Severity Analytics")

if records:

    severity_counts = pd.Series(
        [get_severity(r) for r in records]
    ).value_counts().reindex(
        SEVERITIES,
        fill_value=0
    )

    c1, c2 = st.columns(2)

    with c1:
        st.markdown("### Severity Distribution")
        st.bar_chart(severity_counts)

    with c2:
        st.markdown("### Severity Breakdown")

        for severity, count in severity_counts.items():
            st.write(
                f"{severity_badge(severity)} : "
                f"**{count} incidents**"
            )

else:
    st.info(
        "Store incidents to display severity analytics."
    )


# ==========================================
# SMART INCIDENT SEARCH
# ==========================================

st.markdown("---")

st.subheader("🔍 Smart Incident Search")

error = st.text_input(
    "Enter error or crash message",
    placeholder="Example: Database connection timeout"
)

if error.strip():
    st.info(
        "Detected Severity: "
        + severity_badge(classify_severity(error))
    )


if st.button(
    "Search Previous Incidents",
    type="primary"
):

    if not error.strip():

        st.warning(
            "Please enter an error message."
        )

    else:

        try:
            with st.spinner(
                "Searching Hindsight and previous incidents..."
            ):

                hindsight_results = asyncio.run(
                    search_incident(error.strip())
                )

                similar = find_similar_incidents(
                    error.strip()
                )

                hindsight_matches = []
                seen = set()

                for item in hindsight_results:
                    value = get_text(item)

                    if value not in seen:
                        seen.add(value)
                        hindsight_matches.append(value)

                combined = {
                    r["id"]: {
                        **r,
                        "source": "Saved Incident Records"
                    }
                    for r in similar
                }

                for value in hindsight_matches:

                    iid = incident_id_from_text(value)

                    if iid not in combined:

                        combined[iid] = {
                            "id": iid,
                            "error": value,
                            "cause": "See previous incident memory",
                            "solution": solution_from_text(value),
                            "severity": classify_severity(value),
                            "status": "Memory result",
                            "score": 0,
                            "source": "Hindsight Memory"
                        }

                matches = sorted(
                    combined.values(),
                    key=lambda x: x.get("score", 0),
                    reverse=True
                )

                st.session_state.total_searches += 1

                today = datetime.now().strftime(
                    "%Y-%m-%d"
                )

                if matches:

                    st.session_state.known_incidents += 1

                    st.session_state.search_history.append({
                        "date": today,
                        "type": "Known"
                    })

                    st.success(
                        "Previous incidents found!"
                    )

                    for item in matches[:5]:

                        with st.container(border=True):

                            st.subheader(item["id"])

                            st.write(
                                "**Previous Error:**",
                                item["error"]
                            )

                            st.write(
                                "**Root Cause:**",
                                item["cause"]
                            )

                            st.write(
                                "**Recommended Solution:**",
                                item["solution"]
                            )

                            st.write(
                                "**Severity:**",
                                severity_badge(item["severity"])
                            )

                            st.write(
                                "**Previous Status:**",
                                item["status"]
                            )

                            if item.get("score", 0) > 0:
                                st.write(
                                    f"**Similarity:** "
                                    f"{item['score'] * 100:.1f}%"
                                )

                            st.caption(
                                "Source: " + item["source"]
                            )

                    st.info(
                        "Verify the previous solution before applying it."
                    )

                else:

                    st.session_state.unknown_incidents += 1

                    st.session_state.search_history.append({
                        "date": today,
                        "type": "Unknown"
                    })

                    st.warning(
                        "NO MATCHING PREVIOUS INCIDENT FOUND"
                    )

                    st.write(
                        "Investigate this error and save its cause and resolution."
                    )

        except Exception as exc:
            st.error(
                f"Search failed: {exc}"
            )


# ==========================================
# CREATE NEW INCIDENT
# ==========================================

st.markdown("---")

st.subheader("➕ Create New Incident")

with st.form("new_incident_form"):

    new_error = st.text_input(
        "Error Message",
        placeholder="Example: Payment gateway authentication failed"
    )

    if new_error.strip():
        st.info(
            "Detected Severity: "
            + severity_badge(classify_severity(new_error))
        )

    cause = st.text_area(
        "Root Cause",
        placeholder="Explain why the error occurred..."
    )

    solution = st.text_area(
        "Known Resolution (optional)",
        placeholder="Enter a verified resolution, if available..."
    )

    assignee = st.text_input(
        "Assign To",
        value="Unassigned"
    )

    submitted = st.form_submit_button(
        "Create Incident",
        type="primary"
    )

    if submitted:

        if not new_error.strip():

            st.warning(
                "Enter an error message."
            )

        elif not cause.strip():

            st.warning(
                "Enter the root cause, or enter 'Under investigation'."
            )

        else:

            try:

                iid = store_incident(
                    new_error.strip(),
                    cause.strip(),
                    solution.strip() or "Not resolved yet",
                    assigned_to=assignee.strip() or "Unassigned",
                    status="Open"
                )

                st.success(
                    f"{iid} created successfully!"
                )

                st.rerun()

            except Exception as exc:
                st.error(
                    f"Incident creation failed: {exc}"
                )


# ==========================================
# INCIDENT LIFECYCLE MANAGEMENT
# ==========================================

st.markdown("---")

st.title("🛠️ Incident Lifecycle Management")

st.caption(
    "Assign incidents, record investigation notes "
    "and update their status."
)

records = get_incident_records()

if records:

    incident_map = {
        r["id"]: r
        for r in records
        if r.get("id")
    }

    selected_id = st.selectbox(
        "Select Incident",
        list(incident_map.keys()),
        key="lifecycle_incident"
    )

    selected = incident_map[selected_id]

    with st.container(border=True):

        st.subheader(selected_id)

        st.write(
            "**Error:**",
            selected.get("error", "")
        )

        st.write(
            "**Severity:**",
            severity_badge(get_severity(selected))
        )

        st.write(
            "**Current Status:**",
            status_badge(get_status(selected))
        )

        st.write(
            "**Assigned To:**",
            selected.get("assigned_to", "Unassigned")
        )

        st.write(
            "**SLA Deadline:**",
            get_deadline(selected).strftime("%Y-%m-%d %H:%M")
        )

        st.write(
            "**SLA Status:**",
            sla_status(selected)
        )

    # UPDATE INCIDENT

    with st.form("update_incident_form"):

        current = get_status(selected)

        new_status = st.selectbox(
            "Update Status",
            STATUSES,
            index=(
                STATUSES.index(current)
                if current in STATUSES
                else 0
            )
        )

        new_assignee = st.text_input(
            "Assigned Team Member",
            value=selected.get(
                "assigned_to",
                "Unassigned"
            )
        )

        new_solution = st.text_area(
            "Resolution Details",
            value=selected.get("solution", "")
        )

        new_notes = st.text_area(
            "Investigation Notes",
            value=selected.get("notes", ""),
            placeholder="Add investigation progress, findings or actions..."
        )

        update_button = st.form_submit_button(
            "Update Incident",
            type="primary"
        )

        if update_button:

            if (
                new_status == "Resolved"
                and new_solution.strip().lower()
                in ["", "not resolved yet", "not specified"]
            ):

                st.error(
                    "Enter the verified resolution before marking this incident Resolved."
                )

            else:

                try:

                    update_incident(
                        selected_id,
                        status=new_status,
                        assigned_to=new_assignee,
                        notes=new_notes,
                        solution=new_solution
                    )

                    st.success(
                        f"{selected_id} updated successfully!"
                    )

                    st.rerun()

                except Exception as exc:
                    st.error(
                        f"Update failed: {exc}"
                    )

    # STATUS HISTORY

    st.markdown("### 🕒 Status History")

    history = selected.get(
        "status_history",
        []
    )

    if history:

        for entry in reversed(history):

            st.write(
                f"• {status_badge(entry.get('status', 'Unknown'))}"
                f" — {entry.get('date', '')}"
            )

    else:
        st.info(
            "No status history available."
        )

    # SLA DEADLINE MANAGEMENT

    st.markdown("---")

    st.markdown("### ⏱️ Manage SLA Deadline")

    current_deadline = get_deadline(selected)

    with st.form("sla_deadline_form"):

        new_date = st.date_input(
            "SLA Deadline Date",
            value=current_deadline.date()
        )

        new_time = st.time_input(
            "SLA Deadline Time",
            value=current_deadline.time().replace(
                microsecond=0
            )
        )

        save_deadline = st.form_submit_button(
            "Save SLA Deadline"
        )

        if save_deadline:

            updated = datetime.combine(
                new_date,
                new_time
            )

            if updated <= created_time(selected):

                st.error(
                    "The SLA deadline must be after the incident creation time."
                )

            else:

                records = get_incident_records()

                for record in records:

                    if record.get("id") == selected_id:

                        record["sla_deadline"] = (
                            updated.strftime(
                                "%Y-%m-%d %H:%M:%S"
                            )
                        )

                        record["updated_at"] = (
                            datetime.now().strftime(
                                "%Y-%m-%d %H:%M:%S"
                            )
                        )

                from memory import save_incident_records

                save_incident_records(records)

                st.success(
                    "SLA deadline updated!"
                )

                st.rerun()

else:
    st.info(
        "Create an incident to use lifecycle management."
    )


# ==========================================
# INCIDENT RECORDS
# ==========================================

st.markdown("---")

st.subheader("📁 Incident Records")

records = get_incident_records()

if records:

    c1, c2 = st.columns(2)

    with c1:
        status_filter = st.selectbox(
            "Filter by Status",
            ["All"] + STATUSES,
            key="record_status_filter"
        )

    with c2:
        severity_filter = st.selectbox(
            "Filter by Severity",
            ["All"] + SEVERITIES,
            key="record_severity_filter"
        )

    search_record = st.text_input(
        "Search records",
        placeholder="Search ID, error, cause or assigned person..."
    )

    filtered = []

    for record in records:

        searchable = " ".join(
            str(record.get(k, ""))
            for k in [
                "id",
                "error",
                "cause",
                "solution",
                "assigned_to",
                "notes"
            ]
        ).lower()

        status_match = (
            status_filter == "All"
            or get_status(record) == status_filter
        )

        severity_match = (
            severity_filter == "All"
            or get_severity(record) == severity_filter
        )

        text_match = (
            search_record.lower() in searchable
        )

        if status_match and severity_match and text_match:
            filtered.append(record)

    table_data = []

    for record in filtered:

        table_data.append({
            "Incident ID": record.get("id", ""),
            "Error": record.get("error", ""),
            "Severity": get_severity(record),
            "Status": get_status(record),
            "Assigned To": record.get(
                "assigned_to",
                "Unassigned"
            ),
            "SLA Status": sla_status(record),
            "SLA Deadline": get_deadline(
                record
            ).strftime("%Y-%m-%d %H:%M"),
            "Date": record.get("date", "")
        })

    st.dataframe(
        pd.DataFrame(table_data),
        use_container_width=True,
        hide_index=True
    )

    st.write(
        f"Showing {len(filtered)} of {len(records)} incidents."
    )

else:
    st.info(
        "No saved incident records yet."
    )


# ==========================================
# INCIDENT INTELLIGENCE
# ==========================================

st.markdown("---")

st.title("🧠 Incident Intelligence")

records = get_incident_records()

if records:

    df = pd.DataFrame(records)

    df["Severity"] = df.apply(
        get_severity,
        axis=1
    )

    df["Parsed Date"] = pd.to_datetime(
        df.get("date"),
        errors="coerce"
    )

    df["Normalized Error"] = (
        df["error"]
        .astype(str)
        .str.lower()
        .str.replace(r"\s+", " ", regex=True)
        .str.strip()
    )

    df["Normalized Cause"] = (
        df["cause"]
        .astype(str)
        .str.lower()
        .str.replace(r"\s+", " ", regex=True)
        .str.strip()
    )

    # DAILY TRENDS

    st.subheader("📈 Daily Incident Trends")

    dated = df.dropna(
        subset=["Parsed Date"]
    ).copy()

    if not dated.empty:

        dated["Day"] = dated["Parsed Date"].dt.date

        st.line_chart(
            dated.groupby("Day").size()
        )

    else:
        st.info(
            "No valid incident dates available."
        )

    # SEVERITY TRENDS

    st.markdown("---")

    st.subheader("🚨 Severity Trends")

    if not dated.empty:

        trend = pd.crosstab(
            dated["Day"],
            dated["Severity"]
        ).reindex(
            columns=SEVERITIES,
            fill_value=0
        )

        st.line_chart(trend)

    # RECURRING ERRORS

    st.markdown("---")

    st.subheader("🔁 Recurring Errors")

    counts = (
        df["Normalized Error"]
        .value_counts()
        .head(10)
    )

    st.dataframe(
        pd.DataFrame({
            "Error": counts.index,
            "Occurrences": counts.values
        }),
        use_container_width=True,
        hide_index=True
    )

    repeated = counts[counts > 1]

    if not repeated.empty:
        st.warning(
            f"{len(repeated)} error descriptions "
            "occurred more than once."
        )

    # ROOT CAUSES

    st.markdown("---")

    st.subheader("🔍 Common Root Causes")

    causes = (
        df[
            ~df["Normalized Cause"].isin([
                "",
                "not specified"
            ])
        ]["Normalized Cause"]
        .value_counts()
        .head(10)
    )

    if not causes.empty:
        st.bar_chart(causes)

    else:
        st.info(
            "No root cause information available."
        )

    # RESOLUTION STATISTICS

    st.markdown("---")

    st.subheader("✅ Resolution Statistics")

    resolution_counts = pd.Series({
        status: sum(
            get_status(r) == status
            for r in records
        )
        for status in STATUSES
    })

    resolved = int(
        resolution_counts["Resolved"]
    )

    resolution_rate = (
        resolved / len(records) * 100
    )

    st.metric(
        "Resolution Rate",
        f"{resolution_rate:.1f}%"
    )

    c1, c2, c3 = st.columns(3)

    c1.metric(
        "Open",
        int(resolution_counts["Open"])
    )

    c2.metric(
        "Investigating",
        int(resolution_counts["Investigating"])
    )

    c3.metric(
        "Resolved",
        resolved
    )

    st.bar_chart(resolution_counts)

    # SLA PERFORMANCE

    st.markdown("---")

    st.subheader("⏱️ SLA Performance")

    st.bar_chart(
        pd.Series({
            name: sum(
                sla_status(r) == name
                for r in records
            )
            for name in [
                "On Track",
                "Overdue",
                "Resolved On Time",
                "SLA Breached"
            ]
        })
    )

else:
    st.info(
        "Store incidents to generate intelligence analytics."
    )


# ==========================================
# REPORT CENTER
# ==========================================

st.markdown("---")

st.title("📑 Incident Report Center")

records = get_incident_records()

if records:

    cols = st.columns(5)

    report_metrics = [
        (len(records), "Total"),
        (
            sum(
                get_severity(r) == "Critical"
                for r in records
            ),
            "Critical"
        ),
        (
            sum(
                get_severity(r) == "High"
                for r in records
            ),
            "High"
        ),
        (
            sum(
                get_severity(r) == "Medium"
                for r in records
            ),
            "Medium"
        ),
        (
            sum(
                get_severity(r) == "Low"
                for r in records
            ),
            "Low"
        )
    ]

    for col, (number, label) in zip(
        cols,
        report_metrics
    ):

        with col:
            st.markdown(f"""
            <div class="metric-card">
                <div class="metric-number">{number}</div>
                <div class="metric-label">{label}</div>
            </div>
            """, unsafe_allow_html=True)

    st.markdown("### Filter Reports")

    report_filter = st.selectbox(
        "Choose severity",
        ["All"] + SEVERITIES,
        key="report_filter"
    )

    report_records = [
        r for r in records
        if (
            report_filter == "All"
            or get_severity(r) == report_filter
        )
    ]

    st.write(
        f"{len(report_records)} incidents available."
    )

    c1, c2 = st.columns(2)

    with c1:

        if report_records:

            st.download_button(
                "📊 Download Excel Report",
                data=excel_report(report_records),
                file_name="incident_report.xlsx",
                mime=(
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
                use_container_width=True
            )

        else:
            st.info(
                "No incidents for this filter."
            )

    with c2:

        st.download_button(
            "📥 Download All Incidents",
            data=excel_report(records),
            file_name="all_incident_records.xlsx",
            mime=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            use_container_width=True
        )

    # INDIVIDUAL PDF

    st.markdown("### Individual PDF Report")

    pdf_map = {
        r["id"]: r
        for r in report_records
        if r.get("id")
    }

    if pdf_map:

        pdf_id = st.selectbox(
            "Select incident",
            list(pdf_map.keys()),
            key="pdf_report_id"
        )

        st.download_button(
            "📄 Download PDF",
            data=pdf_report(pdf_map[pdf_id]),
            file_name=f"{pdf_id}_report.pdf",
            mime="application/pdf",
            use_container_width=True
        )

    # STATUS SUMMARY

    st.markdown("### Status Summary")

    st.dataframe(
        pd.DataFrame({
            "Status": STATUSES,
            "Count": [
                sum(
                    get_status(r) == status
                    for r in records
                )
                for status in STATUSES
            ]
        }),
        use_container_width=True,
        hide_index=True
    )

else:
    st.info(
        "Store incidents first to generate reports."
    )


# ==========================================
# RECENT SEARCH ACTIVITY
# ==========================================

st.markdown("---")

st.subheader("🕒 Recent Search Activity")

if st.session_state.search_history:

    for item in reversed(
        st.session_state.search_history[-10:]
    ):

        if item["type"] == "Known":

            st.write(
                f"🟢 {item['date']} — Previous incident found"
            )

        else:

            st.write(
                f"🟠 {item['date']} — Unknown incident"
            )

else:
    st.info(
        "No recent searches."
    )