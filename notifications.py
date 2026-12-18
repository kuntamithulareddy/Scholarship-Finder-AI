"""
notifications.py - Deadline alerts built from the real deadline values in the database.

* sync_notifications(): stores personal alerts (saved / tracked scholarships) in the notifications table
* deadline_buckets(): groups ALL scholarships into closing in 7 days / 30 days / expired
* UI helpers for dashboard reminders and the notifications page
"""
import streamlit as st

import database as db
from scholarship import deadline_info, esc, fmt_date, navigate

FINISHED = {"Approved", "Rejected"}


def deadline_buckets(scholarships: list | None = None) -> dict:
    """Classify every scholarship that has a published deadline."""
    buckets = {"closing_7": [], "closing_30": [], "expired": []}
    for sch in scholarships if scholarships is not None else db.list_scholarships():
        info = deadline_info(sch)
        item = {**sch, "deadline_info": info}
        if info["state"] == "closing_7":
            buckets["closing_7"].append(item)
        elif info["state"] == "closing_30":
            buckets["closing_30"].append(item)
        elif info["state"] == "closed":
            buckets["expired"].append(item)
    buckets["closing_7"].sort(key=lambda s: s["deadline"])
    buckets["closing_30"].sort(key=lambda s: s["deadline"])
    buckets["expired"].sort(key=lambda s: s["deadline"], reverse=True)
    return buckets


def sync_notifications(user_id: int) -> int:
    """Create alerts for the student's saved and tracked scholarships. Returns how many were new."""
    status_by_id = {a["id"]: a["status"] for a in db.list_applications(user_id)}
    relevant = {s["id"]: s for s in db.list_saved(user_id)}
    for a in db.list_applications(user_id):
        relevant[a["id"]] = a
    created = 0
    for sid, sch in relevant.items():
        if status_by_id.get(sid) in FINISHED or not sch.get("deadline"):
            continue
        info = deadline_info(sch)
        name, when = sch["name"], fmt_date(sch["deadline"])
        if info["state"] == "closing_7":
            kind, msg = "closing_7", f"{name} closes {info['label'].replace('Closes ', '')} (deadline {when})."
        elif info["state"] == "closing_30":
            kind, msg = "closing_30", f"{name} closes in {info['days_left']} days (deadline {when})."
        elif info["state"] == "closed":
            if status_by_id.get(sid) in ("Applied", "Under Review"):
                continue  # already submitted - an expiry alert would only be noise
            kind, msg = "expired", f"{name} closed on {when}."
        else:
            continue
        # The deadline is part of the key, so a changed deadline produces a fresh alert
        if db.add_notification(user_id, sid, kind, msg, f"{kind}:{sid}:{sch['deadline']}"):
            created += 1
    return created


def _row(sch: dict, mine: set) -> str:
    star = " (in your list)" if sch["id"] in mine else ""
    return f"**{esc(sch['name'])}**{star} - {esc(sch['deadline_info']['label'])}"


def render_deadline_alerts(user: dict, compact: bool = False) -> None:
    """Dashboard reminders for scholarships closing within 7 / 30 days and expired ones."""
    buckets = deadline_buckets()
    mine = db.saved_ids(user["id"]) | db.application_ids(user["id"])
    total = sum(len(v) for v in buckets.values())
    if total == 0:
        st.info("No scholarship in the database has a published deadline yet. "
                "Alerts appear here as soon as deadlines are added.")
        return
    cols = st.columns(3)
    spec = [("closing_7", "Closing within 7 days", "error"), ("closing_30", "Closing within 30 days", "warning"),
            ("expired", "Expired", "info")]
    for col, (key, title, level) in zip(cols, spec):
        with col:
            with st.container(border=True):
                st.metric(title, len(buckets[key]))
                items = buckets[key][:3] if compact else buckets[key]
                for sch in items:
                    st.markdown(_row(sch, mine))
                if compact and len(buckets[key]) > 3:
                    st.caption(f"+ {len(buckets[key]) - 3} more")


def render_notifications_page(user: dict) -> None:
    st.markdown("## Notifications and deadlines")
    created = sync_notifications(user["id"])
    if created:
        st.toast(f"{created} new deadline alert(s)")
    st.markdown("### Deadline overview")
    render_deadline_alerts(user)

    st.markdown("### Your alerts")
    st.caption("Alerts are created for scholarships you saved or added to your applications.")
    notes = db.list_notifications(user["id"])
    if not notes:
        st.info("No alerts yet. Save a scholarship or add it to your applications to be notified about its deadline.")
        return
    top = st.columns([4, 1])
    unread = sum(1 for n in notes if not n["is_read"])
    top[0].markdown(f"**{unread}** unread of {len(notes)}")
    if unread and top[1].button("Mark all read", icon=":material/done_all:", width="stretch"):
        db.mark_notifications_read(user["id"])
        st.rerun()
    icons = {"closing_7": ":material/priority_high:", "closing_30": ":material/schedule:", "expired": ":material/event_busy:"}
    for n in notes:
        with st.container(border=True):
            c1, c2, c3 = st.columns([8, 1.5, 1.5])
            weight = "" if n["is_read"] else "**"
            c1.markdown(f"{icons.get(n['kind'], ':material/notifications:')} {weight}{n['message']}{weight}")
            if not n["is_read"] and c2.button("Read", key=f"read_{n['id']}"):
                db.mark_notifications_read(user["id"], n["id"])
                st.rerun()
            if c3.button("Dismiss", key=f"del_{n['id']}"):
                db.delete_notification(user["id"], n["id"])
                st.rerun()
