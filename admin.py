"""
admin.py - Administrator dashboard (role-protected).

Overview statistics, scholarship management (add / edit / delete),
student records and all applications.
"""
import pandas as pd
import plotly.express as px
import streamlit as st

import auth
import database as db
from scholarship import deadline_info, fmt_date, fmt_inr
from student import flash, show_flash

PALETTE = ["#6D28D9", "#2563EB", "#8B5CF6", "#60A5FA", "#A78BFA", "#1E3A8A"]


def _style(fig, height: int = 300):
    fig.update_layout(template="plotly_white", height=height, margin=dict(l=0, r=0, t=30, b=0),
                      font=dict(family="Manrope, sans-serif"))
    return fig


def render_admin_page(user: dict) -> None:
    if not auth.require_admin():  # re-checks the role in the database
        return
    st.markdown("## Admin dashboard")
    show_flash()
    tab_over, tab_sch, tab_stu, tab_app = st.tabs(["Overview", "Scholarships", "Students", "Applications"])
    with tab_over:
        _overview()
    with tab_sch:
        _scholarship_management()
    with tab_stu:
        _students()
    with tab_app:
        _applications()


# --------------------------------------------------------------------------- #
def _overview() -> None:
    stats = db.get_stats()
    c = st.columns(5)
    c[0].metric("Registered students", stats["students"])
    c[1].metric("Scholarships", stats["scholarships"])
    c[2].metric("Applications", stats["applications"])
    c[3].metric("Approved", stats["approved"])
    c[4].metric("Pending", stats["pending"], help="Applications with status Applied or Under Review.")

    left, right = st.columns(2)
    with left:
        if stats["by_status"]:
            df = pd.DataFrame({"Status": list(stats["by_status"]), "Applications": list(stats["by_status"].values())})
            fig = px.bar(df, x="Status", y="Applications", color="Status", color_discrete_sequence=PALETTE,
                         title="Applications by status")
            fig.update_layout(showlegend=False)
            st.plotly_chart(_style(fig), width="stretch")
        else:
            st.info("No applications yet.")
    with right:
        sch = db.list_scholarships()
        if sch:
            df = pd.DataFrame({"Data status": [s["data_status"] for s in sch]}).value_counts().reset_index(name="Count")
            fig = px.pie(df, names="Data status", values="Count", hole=0.55, title="Scholarship data status",
                         color_discrete_sequence=PALETTE)
            st.plotly_chart(_style(fig), width="stretch")
    students = [s for s in db.list_students() if s["state"]]
    if students:
        df = pd.DataFrame(students)["state"].value_counts().reset_index()
        df.columns = ["State", "Students"]
        fig = px.bar(df, x="State", y="Students", title="Students by state (with profiles)",
                     color_discrete_sequence=[PALETTE[1]])
        st.plotly_chart(_style(fig, 280), width="stretch")
    sch = db.list_scholarships()
    no_deadline = sum(1 for s in sch if deadline_info(s)["state"] == "not_published")
    if no_deadline:
        st.info(f"{no_deadline} scholarship(s) have no published deadline, so they cannot trigger deadline alerts. "
                "Add real deadlines from the official portal in the Scholarships tab.")


# --------------------------------------------------------------------------- #
def _scholarship_form(prefix: str, d: dict | None) -> tuple:
    """Render the add/edit form. Returns (submitted, data_dict)."""
    d = d or {}
    existing_docs = db.split_list(d.get("documents"), ";")
    doc_options = db.DEFAULT_DOCUMENTS + [x for x in existing_docs if x not in db.DEFAULT_DOCUMENTS]
    with st.form(f"{prefix}_form"):
        name = st.text_input("Scholarship name", value=d.get("name", ""), max_chars=200)
        provider = st.text_input("Provider / organisation", value=d.get("provider", ""), max_chars=200)
        description = st.text_area("Description", value=d.get("description") or "", max_chars=3000)
        url = st.text_input("Official application URL", value=d.get("official_url", ""),
                            placeholder="https://scholarships.gov.in/")
        c1, c2 = st.columns(2)
        levels = c1.multiselect("Education levels", db.EDUCATION_LEVELS, default=db.split_list(d.get("education_levels")))
        courses = c2.multiselect("Course groups (empty = any)", db.COURSE_GROUP_NAMES,
                                 default=[x for x in db.split_list(d.get("courses")) if x in db.COURSE_GROUP_NAMES])
        c1, c2 = st.columns(2)
        cats = c1.multiselect("Eligible categories (empty = all)", db.CATEGORIES,
                              default=[x for x in db.split_list(d.get("categories")) if x in db.CATEGORIES])
        states = c2.multiselect("Eligible states (empty = all)", db.STATES,
                                default=[x for x in db.split_list(d.get("states")) if x in db.STATES])
        c1, c2, c3 = st.columns(3)
        gender_opts = ["Any", "Female", "Male"]
        gender = c1.selectbox("Gender", gender_opts, index=gender_opts.index(d.get("gender") or "Any")
                              if (d.get("gender") or "Any") in gender_opts else 0)
        min_marks = c2.number_input("Minimum marks (%) - 0 = none recorded", min_value=0.0, max_value=100.0,
                                    value=float(d.get("min_marks") or 0.0), step=1.0)
        max_income = c3.number_input("Maximum family income (INR) - 0 = none recorded", min_value=0.0,
                                     value=float(d.get("max_income") or 0.0), step=10000.0, format="%.0f")
        amount = st.text_input("Scholarship amount / benefits", value=d.get("amount_text") or "", max_chars=500,
                               help="Leave blank unless you have confirmed it from the official source.")
        c1, c2 = st.columns(2)
        start = c1.text_input("Application start date (YYYY-MM-DD)", value=d.get("start_date") or "")
        deadline = c2.text_input("Application deadline (YYYY-MM-DD)", value=d.get("deadline") or "")
        docs = st.multiselect("Required documents", doc_options, default=existing_docs)
        extra_docs = st.text_area("Other required documents (one per line)", height=70)
        other = st.text_area("Other conditions (anything the profile cannot verify)", value=d.get("other_conditions") or "",
                             max_chars=1000)
        c1, c2 = st.columns(2)
        status = c1.selectbox("Data status", db.DATA_STATUSES,
                              index=db.DATA_STATUSES.index(d.get("data_status") or db.DATA_STATUS_SAMPLE),
                              help="Choose Verified only after checking every detail on the official source.")
        source = c2.text_input("Source note", value=d.get("source_note") or "", max_chars=500)
        submitted = st.form_submit_button("Save scholarship", type="primary", icon=":material/save:")
    data = {
        "name": name, "provider": provider, "description": description, "official_url": url,
        "education_levels": levels, "courses": courses, "categories": cats, "states": states, "gender": gender,
        "min_marks": min_marks, "max_income": max_income, "amount_text": amount, "start_date": start,
        "deadline": deadline, "documents": docs + [x.strip() for x in extra_docs.splitlines() if x.strip()],
        "other_conditions": other, "data_status": status, "source_note": source,
    }
    return submitted, data


def _scholarship_management() -> None:
    sch = db.list_scholarships()
    if sch:
        df = pd.DataFrame([{
            "ID": s["id"], "Name": s["name"], "Provider": s["provider"], "Data status": s["data_status"],
            "Max income": fmt_inr(s["max_income"]) if s["max_income"] is not None else "-",
            "Min marks": f"{s['min_marks']:g}%" if s["min_marks"] is not None else "-",
            "Deadline": fmt_date(s["deadline"]) if s["deadline"] else "-",
        } for s in sch])
        st.dataframe(df, width="stretch", hide_index=True)

    mode = st.radio("Action", ["Add new scholarship", "Edit scholarship", "Delete scholarship"],
                    horizontal=True, key="admin_sch_mode")
    if mode == "Add new scholarship":
        submitted, data = _scholarship_form("add", None)
        if submitted:
            try:
                new_id = db.create_scholarship(data)
                flash(f"Scholarship added (ID {new_id}).")
                st.rerun()
            except db.ValidationError as exc:
                st.error(str(exc))
    elif not sch:
        st.info("No scholarships to manage yet.")
    else:
        by_id = {s["id"]: s for s in sch}
        sid = st.selectbox("Choose a scholarship", list(by_id), format_func=lambda i: f"{i} - {by_id[i]['name']}",
                           key="admin_sch_pick")
        if mode == "Edit scholarship":
            submitted, data = _scholarship_form(f"edit_{sid}", by_id[sid])
            if submitted:
                try:
                    db.update_scholarship(sid, data)
                    flash("Scholarship updated.")
                    st.rerun()
                except db.ValidationError as exc:
                    st.error(str(exc))
        else:
            st.warning(f"Deleting '{by_id[sid]['name']}' also removes it from every student's saved list, "
                       "applications, checklists and alerts. This cannot be undone.")
            confirm = st.checkbox("I understand and want to delete this scholarship", key=f"confirm_del_{sid}")
            if st.button("Delete scholarship", type="primary", icon=":material/delete:", disabled=not confirm):
                if auth.require_admin():
                    db.delete_scholarship(sid)
                    flash("Scholarship deleted.", "info")
                    st.rerun()


# --------------------------------------------------------------------------- #
def _students() -> None:
    rows = db.list_students()
    if not rows:
        st.info("No students have registered yet.")
        return
    df = pd.DataFrame(rows)
    q = st.text_input("Search students", placeholder="Name or email")
    if q:
        mask = df["full_name"].str.contains(q, case=False, na=False) | df["email"].str.contains(q, case=False, na=False)
        df = df[mask]
    show = df[["user_id", "full_name", "email", "state", "category", "education_level", "current_course",
               "annual_income", "applications", "created_at"]].rename(columns={
        "user_id": "ID", "full_name": "Name", "email": "Email", "state": "State", "category": "Category",
        "education_level": "Education", "current_course": "Course", "annual_income": "Family income",
        "applications": "Applications", "created_at": "Registered"})
    st.dataframe(show, width="stretch", hide_index=True)
    st.download_button("Download student records (CSV)", show.to_csv(index=False).encode("utf-8"),
                       "student_records.csv", "text/csv", icon=":material/download:")

    if df.empty:
        return
    options = {int(r.user_id): f"{r.full_name} ({r.email})" for r in df.itertuples()}
    uid = st.selectbox("View a student's details", list(options), format_func=lambda i: options[i])
    profile = db.get_profile(uid)
    with st.container(border=True):
        if profile:
            st.markdown(
                f"**{profile['full_name']}** - {profile['email']}  \n"
                f"DOB {fmt_date(profile['dob'])} | {profile.get('gender') or 'Gender not provided'} | {profile['category']}  \n"
                f"{profile['district']}, {profile['state']}  \n"
                f"{profile['education_level']} - {profile['current_course']} at {profile['college_name']} "
                f"(admitted {profile['admission_year']})  \n"
                f"Family income {fmt_inr(profile['annual_income'])} | marks {profile['marks_value']:g} ({profile['marks_type']})")
        else:
            st.write("This student has not completed a profile yet.")
        apps = db.list_applications(uid)
        if apps:
            st.dataframe(pd.DataFrame([{"Scholarship": a["name"], "Status": a["status"],
                                        "Deadline": fmt_date(a["deadline"]) if a["deadline"] else "-"} for a in apps]),
                         width="stretch", hide_index=True)
        else:
            st.caption("No applications.")


def _applications() -> None:
    rows = db.list_all_applications()
    if not rows:
        st.info("No applications have been created yet.")
        return
    df = pd.DataFrame(rows).rename(columns={"student": "Student", "email": "Email", "scholarship": "Scholarship",
                                            "status": "Status", "updated_at": "Last updated", "id": "ID"})
    status = st.multiselect("Filter by status", db.APPLICATION_STATUSES, default=db.APPLICATION_STATUSES)
    st.dataframe(df[df["Status"].isin(status)], width="stretch", hide_index=True)
