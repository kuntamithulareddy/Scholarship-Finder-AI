"""
student.py - Student pages: dashboard, profile, saved scholarships,
application tracking and document checklists.
"""
from datetime import date

import plotly.graph_objects as go
import streamlit as st

import database as db
from notifications import render_deadline_alerts, sync_notifications
from scholarship import (
    ELIGIBLE, FIELD_LABELS, NOT_ELIGIBLE, VERIFY, deadline_badge, deadline_info, esc,
    evaluate_all, fmt_date, fmt_inr, navigate, profile_missing_fields, render_card, status_badge,
)

PURPLE, BLUE = "#6D28D9", "#2563EB"
STATUS_COLORS = {"Interested": "#A5B4FC", "Not Started": "#94A3B8", "Applied": BLUE,
                 "Under Review": "#D97706", "Approved": "#16A34A", "Rejected": "#DC2626"}
STATUS_PROGRESS = {"Interested": 0.1, "Not Started": 0.2, "Applied": 0.55, "Under Review": 0.8,
                   "Approved": 1.0, "Rejected": 1.0}


# --------------------------------------------------------------------------- #
# Flash messages that survive st.rerun()
# --------------------------------------------------------------------------- #
def flash(message: str, kind: str = "success") -> None:
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    kind, message = st.session_state.pop("flash", (None, None))
    if message:
        {"success": st.success, "error": st.error, "info": st.info, "warning": st.warning}[kind](message)


# --------------------------------------------------------------------------- #
# Profile
# --------------------------------------------------------------------------- #
def _idx(options: list, value, default: int = 0) -> int:
    return options.index(value) if value in options else default


def render_profile_page(user: dict) -> None:
    st.markdown("## My Profile")
    st.caption("Your profile is used by the eligibility checker and the recommendation agents. "
               "Accurate details give accurate matches.")
    show_flash()
    profile = db.get_profile(user["id"])

    if profile:
        summary_tab, edit_tab = st.tabs(["Profile summary", "Edit profile"])
        with summary_tab:
            _render_profile_summary(profile)
    else:
        st.info("You have not saved a profile yet. Fill in the form to start finding scholarships.")
        edit_tab = st.container()

    with edit_tab:
        _render_profile_form(user, profile)


def _render_profile_summary(p: dict) -> None:
    c1, c2, c3 = st.columns(3)
    c1.metric("Category", p["category"])
    c2.metric("Annual family income", fmt_inr(p["annual_income"]))
    marks_label = f"{p['marks_value']:g}%" if p["marks_type"] == db.MARKS_PERCENT else f"{p['marks_value']:g} CGPA"
    c3.metric("Academic marks", marks_label)
    with st.container(border=True):
        a, b = st.columns(2)
        a.markdown(f"**Name:** {p['full_name']}  \n**Email:** {p['email']}  \n"
                   f"**Date of birth:** {fmt_date(p['dob'])}  \n**Gender:** {p.get('gender') or 'Not provided'}")
        b.markdown(f"**State:** {p['state']}  \n**District:** {p['district']}  \n"
                   f"**Education level:** {p['education_level']}  \n**Course:** {p['current_course']}  \n"
                   f"**College:** {p['college_name']}  \n**Admission year:** {p['admission_year']}")
    st.caption(f"Last updated: {p['updated_at']} UTC")


def _render_profile_form(user: dict, p: dict | None) -> None:
    p = p or {}
    with st.form("profile_form"):
        c1, c2 = st.columns(2)
        full_name = c1.text_input("Full name", value=p.get("full_name") or user["full_name"], max_chars=100)
        email = c2.text_input("Email", value=p.get("email") or user["email"], max_chars=254)
        dob_default = date.fromisoformat(p["dob"]) if p.get("dob") else date(2004, 1, 1)
        c1, c2, c3 = st.columns(3)
        dob = c1.date_input("Date of birth", value=dob_default, min_value=date(1940, 1, 1), max_value=date.today(),
                            format="DD/MM/YYYY")
        gender = c2.selectbox("Gender (optional)", [""] + db.GENDERS,
                              index=_idx([""] + db.GENDERS, p.get("gender") or ""),
                              format_func=lambda g: g or "Prefer not to answer")
        category = c3.selectbox("Category", db.CATEGORIES, index=_idx(db.CATEGORIES, p.get("category")))
        c1, c2 = st.columns(2)
        state = c1.selectbox("State", db.STATES, index=_idx(db.STATES, p.get("state"), db.STATES.index("Telangana")))
        district = c2.text_input("District", value=p.get("district") or "", max_chars=60)
        income = st.number_input("Annual family income (INR)", min_value=0.0, max_value=1_000_000_000.0,
                                 step=10000.0, value=float(p.get("annual_income") or 0.0), format="%.0f")
        c1, c2 = st.columns(2)
        level = c1.selectbox("Education level", db.EDUCATION_LEVELS,
                             index=_idx(db.EDUCATION_LEVELS, p.get("education_level"), 2))
        course = c2.selectbox("Current course", db.COURSES, index=_idx(db.COURSES, p.get("current_course"), 2))
        college = st.text_input("College name", value=p.get("college_name") or "", max_chars=150)
        c1, c2, c3 = st.columns(3)
        marks_type = c1.selectbox("Marks type", db.MARKS_TYPES, index=_idx(db.MARKS_TYPES, p.get("marks_type")))
        marks = c2.number_input("Marks / CGPA", min_value=0.0, max_value=100.0, step=0.1,
                                value=float(p.get("marks_value") or 0.0), format="%.2f",
                                help="Percentage up to 100, or CGPA up to 10.")
        year = c3.number_input("Admission year", min_value=1990, max_value=date.today().year + 1, step=1,
                               value=int(p.get("admission_year") or date.today().year))
        saved = st.form_submit_button("Save profile", type="primary", icon=":material/save:")
    if saved:
        try:
            db.upsert_profile(user["id"], {
                "full_name": full_name, "email": email, "dob": dob, "gender": gender, "category": category,
                "state": state, "district": district, "annual_income": income, "education_level": level,
                "current_course": course, "college_name": college, "marks_type": marks_type,
                "marks_value": marks, "admission_year": year,
            })
            st.session_state.pop("rec_result", None)  # old recommendations are now stale
            flash("Profile saved. Your recommendations will use the new details.")
            st.rerun()
        except db.ValidationError as exc:
            st.error(str(exc))


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
def render_dashboard(user: dict) -> None:
    first = user["full_name"].split()[0]
    st.markdown(f"## Welcome back, {esc(first)}")
    st.caption(f"Today is {date.today().strftime('%d %B %Y')}.")
    profile = db.get_profile(user["id"])
    created = sync_notifications(user["id"])
    if created:
        st.toast(f"{created} new deadline alert(s) in Notifications")

    missing = profile_missing_fields(profile)
    if missing:
        with st.container(border=True):
            st.markdown("**Finish your profile to unlock recommendations**")
            st.write("Still needed: " + ", ".join(FIELD_LABELS[f] for f in missing) if profile
                     else "Add your academic and financial details so the agents can match scholarships.")
            if st.button("Complete my profile", icon=":material/person:", type="primary"):
                navigate("My Profile")

    apps = db.list_applications(user["id"])
    by_status = {s: 0 for s in db.APPLICATION_STATUSES}
    for a in apps:
        by_status[a["status"]] += 1
    m = st.columns(4)
    m[0].metric("Saved scholarships", len(db.saved_ids(user["id"])))
    m[1].metric("In my applications", len(apps))
    m[2].metric("Approved", by_status["Approved"])
    m[3].metric("Unread alerts", db.unread_count(user["id"]))

    st.markdown("### Deadline reminders")
    render_deadline_alerts(user, compact=True)

    left, right = st.columns([3, 2])
    with left:
        st.markdown("### Your best matches")
        if missing:
            st.caption("Complete your profile to see matches.")
        else:
            items = [i for i in evaluate_all(profile) if i["result"]["status"] != NOT_ELIGIBLE
                     and i["deadline"]["state"] != "closed"]
            items.sort(key=lambda i: -i["score"])
            if not items:
                st.info("No open scholarship matches your profile right now.")
            for item in items[:4]:
                sch = item["scholarship"]
                with st.container(border=True):
                    st.markdown(f"**{esc(sch['name'])}**<br>{status_badge(item['result']['status'])}"
                                f"{deadline_badge(item['deadline'])}<span class='sf-score'>Score {item['score']}/100</span>",
                                unsafe_allow_html=True)
            if st.button("Open the AI Scholarship Finder", icon=":material/search:"):
                navigate("AI Scholarship Finder")
    with right:
        st.markdown("### Application progress")
        if not apps:
            st.info("You are not tracking any application yet. Add one from the finder or browse page.")
        else:
            labels = [s for s in db.APPLICATION_STATUSES if by_status[s]]
            fig = go.Figure(go.Pie(labels=labels, values=[by_status[s] for s in labels], hole=0.6,
                                   marker=dict(colors=[STATUS_COLORS[s] for s in labels]),
                                   textinfo="value", sort=False))
            fig.update_layout(template="plotly_white", height=280, margin=dict(l=0, r=0, t=10, b=0),
                              legend=dict(orientation="h", y=-0.1), font=dict(family="Manrope, sans-serif"))
            st.plotly_chart(fig, width="stretch")


# --------------------------------------------------------------------------- #
# Saved scholarships
# --------------------------------------------------------------------------- #
def render_saved_page(user: dict) -> None:
    st.markdown("## Saved scholarships")
    saved = db.list_saved(user["id"])
    if not saved:
        st.info("Nothing saved yet. Use the Save button on any scholarship to keep it here.")
        if st.button("Browse scholarships", icon=":material/search:"):
            navigate("Browse Scholarships")
        return
    profile = db.get_profile(user["id"])
    evaluated = {i["scholarship"]["id"]: i for i in evaluate_all(profile, saved)} if profile else {}
    st.caption(f"{len(saved)} saved")
    for sch in saved:
        render_card(sch, user, evaluated.get(sch["id"]), key="saved")


# --------------------------------------------------------------------------- #
# Application tracking
# --------------------------------------------------------------------------- #
def _on_status_change(user_id: int, sid: int, key: str) -> None:
    try:
        db.update_application(user_id, sid, status=st.session_state[key])
        flash("Status updated.")
    except db.ValidationError as exc:
        flash(str(exc), "error")


def render_applications_page(user: dict) -> None:
    st.markdown("## My applications")
    st.caption("Track each scholarship from interest to decision.")
    show_flash()
    apps = db.list_applications(user["id"])
    if not apps:
        st.info("Your application list is empty. Add scholarships from the finder, browse or saved pages.")
        return
    counts = {s: sum(1 for a in apps if a["status"] == s) for s in db.APPLICATION_STATUSES}
    cols = st.columns(len(db.APPLICATION_STATUSES))
    for col, s in zip(cols, db.APPLICATION_STATUSES):
        col.metric(s, counts[s])
    chosen = st.multiselect("Show statuses", db.APPLICATION_STATUSES, default=db.APPLICATION_STATUSES)

    for a in apps:
        if a["status"] not in chosen:
            continue
        sid, uid = a["id"], user["id"]
        dl = deadline_info(a)
        with st.container(border=True):
            st.markdown(f"<div class='sf-title'>{esc(a['name'])}</div>"
                        f"<div class='sf-provider'>{esc(a['provider'])}</div>"
                        f"<div class='sf-badges'>{deadline_badge(dl)}</div>", unsafe_allow_html=True)
            st.progress(STATUS_PROGRESS[a["status"]], text=f"Progress: {a['status']}")
            docs = db.split_list(a.get("documents"), ";")
            if docs:
                done = sum(1 for d in db.get_checklist(uid, sid, docs) if d["is_completed"])
                st.caption(f"Documents ready: {done} of {len(docs)}")
            c1, c2 = st.columns([1, 2])
            key = f"status_{sid}"
            c1.selectbox("Status", db.APPLICATION_STATUSES, index=db.APPLICATION_STATUSES.index(a["status"]),
                         key=key, on_change=_on_status_change, args=(uid, sid, key))
            note_key = f"note_{sid}"
            note = c2.text_area("Notes", value=a.get("notes") or "", key=note_key, height=80, max_chars=1000,
                                placeholder="Application ID, portal login hints, reminders...")
            b1, b2, b3 = st.columns(3)
            if b1.button("Save note", key=f"savenote_{sid}", icon=":material/save:", width="stretch"):
                db.update_application(uid, sid, notes=note)
                flash("Note saved.")
                st.rerun()
            if b2.button("Open checklist", key=f"chk_{sid}", icon=":material/checklist:", width="stretch"):
                st.session_state["checklist_sid"] = sid
                navigate("Document Checklist")
            b3.link_button("Official site", a["official_url"], icon=":material/open_in_new:", width="stretch")
            if st.button("Remove from my list", key=f"rm_{sid}", icon=":material/delete:"):
                db.remove_application(uid, sid)
                flash("Removed from your applications.", "info")
                st.rerun()


# --------------------------------------------------------------------------- #
# Document checklist
# --------------------------------------------------------------------------- #
def _on_doc_toggle(user_id: int, sid: int, doc: str, key: str) -> None:
    db.set_document_status(user_id, sid, doc, bool(st.session_state[key]))


def render_checklist_page(user: dict) -> None:
    st.markdown("## Document checklist")
    st.caption("Tick each document as you collect it.")
    scholarships = db.list_scholarships()
    if not scholarships:
        st.info("No scholarships available.")
        return
    tracked = db.application_ids(user["id"]) | db.saved_ids(user["id"])
    scholarships.sort(key=lambda s: (s["id"] not in tracked, s["name"].lower()))
    ids = [s["id"] for s in scholarships]
    by_id = {s["id"]: s for s in scholarships}
    preset = st.session_state.pop("checklist_sid", None)
    if preset in ids:
        st.session_state["checklist_pick"] = preset
    sid = st.selectbox("Scholarship", ids, key="checklist_pick",
                       format_func=lambda i: by_id[i]["name"] + ("  (in my list)" if i in tracked else ""))
    sch = by_id[sid]
    docs = db.split_list(sch.get("documents"), ";")
    if not docs:
        st.info("This scholarship has no documents listed in the database. Check the official site.")
        st.link_button("Official site", sch["official_url"], icon=":material/open_in_new:")
        return
    items = db.get_checklist(user["id"], sid, docs)
    done = sum(1 for i in items if i["is_completed"])
    st.progress(done / len(items), text=f"{done} of {len(items)} documents ready")
    with st.container(border=True):
        for n, item in enumerate(items):
            key = f"doc_{user['id']}_{sid}_{n}"
            st.checkbox(item["document_name"], value=item["is_completed"], key=key,
                        on_change=_on_doc_toggle, args=(user["id"], sid, item["document_name"], key))
    if done == len(items):
        st.success("All documents are ready. Check the deadline and apply on the official site.")
    if sch.get("data_status") != db.DATA_STATUS_VERIFIED:
        st.warning("The document list is sample data. Confirm the required documents on the official website.")
    st.link_button("Official site", sch["official_url"], icon=":material/open_in_new:")
