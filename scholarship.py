"""
scholarship.py - Eligibility engine, scoring, deadline logic and scholarship UI.

The eligibility engine is 100% deterministic Python (no LLM). It never assumes
eligibility when the student's data is missing: such criteria become
"Needs Verification" and the missing field is reported.
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime
from typing import Any

import plotly.graph_objects as go
import streamlit as st

import database as db

ELIGIBLE = "Eligible"
NOT_ELIGIBLE = "Not Eligible"
VERIFY = "Needs Verification"

FIELD_LABELS = {
    "state": "State",
    "category": "Category",
    "annual_income": "Annual family income",
    "education_level": "Education level",
    "current_course": "Current course",
    "marks_value": "Academic marks / CGPA",
    "gender": "Gender",
}
# Fields that must be present before the matching workflow can run
REQUIRED_PROFILE_FIELDS = ["state", "category", "annual_income", "education_level",
                           "current_course", "marks_value"]

PASS, FAIL, CHECK = "pass", "fail", "verify"
NOT_SPECIFIED = "Not specified in dataset"


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #
def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def fmt_inr(amount: float | int | None) -> str:
    if amount is None:
        return NOT_SPECIFIED
    n = int(round(float(amount)))
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = f"{head},{tail}"
    return f"{'-' if n < 0 else ''}₹{s}"


def fmt_date(iso: str | None) -> str:
    if not iso:
        return "Not published in dataset"
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return iso


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# --------------------------------------------------------------------------- #
# Deadlines
# --------------------------------------------------------------------------- #
def deadline_info(sch: dict, today: date | None = None) -> dict:
    """Classify a scholarship using its real deadline/start dates from the database."""
    today = today or date.today()
    dl, start = sch.get("deadline"), sch.get("start_date")
    if not dl:
        return {"state": "not_published", "days_left": None, "label": "Deadline not published"}
    try:
        days = (date.fromisoformat(dl) - today).days
    except ValueError:
        return {"state": "not_published", "days_left": None, "label": "Deadline not published"}
    if days < 0:
        return {"state": "closed", "days_left": days, "label": f"Closed on {fmt_date(dl)}"}
    if start:
        try:
            if date.fromisoformat(start) > today:
                return {"state": "upcoming", "days_left": days, "label": f"Opens {fmt_date(start)}"}
        except ValueError:
            pass
    if days == 0:
        return {"state": "closing_7", "days_left": 0, "label": "Closes today"}
    if days <= 7:
        return {"state": "closing_7", "days_left": days, "label": f"Closes in {days} day{'s' if days != 1 else ''}"}
    if days <= 30:
        return {"state": "closing_30", "days_left": days, "label": f"Closes in {days} days"}
    return {"state": "open", "days_left": days, "label": f"Open until {fmt_date(dl)}"}


# --------------------------------------------------------------------------- #
# Eligibility engine
# --------------------------------------------------------------------------- #
def student_marks_range(profile: dict) -> tuple[float, float] | None:
    """Return (low, high) percentage estimate. A CGPA has no official conversion, so a range is used."""
    value = profile.get("marks_value")
    if _blank(value):
        return None
    value = float(value)
    if profile.get("marks_type") == db.MARKS_CGPA:
        return value * 9.5, min(100.0, value * 10.0)
    return value, value


def profile_missing_fields(profile: dict | None) -> list[str]:
    """Required profile fields that are empty."""
    if not profile:
        return list(REQUIRED_PROFILE_FIELDS)
    return [f for f in REQUIRED_PROFILE_FIELDS if _blank(profile.get(f))]


def check_eligibility(profile: dict | None, sch: dict) -> dict:
    """Compare a student profile with a scholarship's rules.

    Returns {'status', 'checks': [{'criterion','outcome','message'}], 'missing_fields': [...]}.
    status: Eligible / Not Eligible / Needs Verification.
    """
    profile = profile or {}
    checks: list[dict] = []
    missing: list[str] = []

    def add(criterion: str, outcome: str, message: str, field: str | None = None):
        checks.append({"criterion": criterion, "outcome": outcome, "message": message})
        if outcome == CHECK and field and field not in missing:
            missing.append(field)

    # Education level
    levels = db.split_list(sch.get("education_levels"))
    if levels:
        mine = profile.get("education_level")
        if _blank(mine):
            add("Education level", CHECK, f"Requires one of: {', '.join(levels)}. Your education level is missing.", "education_level")
        elif mine in levels:
            add("Education level", PASS, f"Your level ({mine}) is covered.")
        else:
            add("Education level", FAIL, f"Open to {', '.join(levels)}; you are in {mine}.")

    # Course group
    groups = db.split_list(sch.get("courses"))
    if groups and "Any" not in groups:
        course = profile.get("current_course")
        if _blank(course):
            add("Course", CHECK, f"Requires a {' / '.join(groups)} course. Your course is missing.", "current_course")
        else:
            group = db.COURSE_GROUPS.get(course, "Other")
            if group in groups:
                add("Course", PASS, f"Your course ({course}) is in the {group} group.")
            elif group == "Other":
                add("Course", CHECK, f"Requires a {' / '.join(groups)} course; your course is listed as 'Other'.", "current_course")
            else:
                add("Course", FAIL, f"Requires a {' / '.join(groups)} course; yours ({course}) is {group}.")

    # State
    states = db.split_list(sch.get("states"))
    if states and "All" not in states:
        mine = profile.get("state")
        if _blank(mine):
            add("State", CHECK, f"Restricted to {', '.join(states)}. Your state is missing.", "state")
        elif mine in states:
            add("State", PASS, f"Open to students of {mine}.")
        else:
            add("State", FAIL, f"Restricted to {', '.join(states)}; your state is {mine}.")

    # Category
    cats = db.split_list(sch.get("categories"))
    if cats and "All" not in cats:
        mine = profile.get("category")
        if _blank(mine):
            add("Category", CHECK, f"Restricted to {', '.join(cats)}. Your category is missing.", "category")
        elif mine in cats:
            add("Category", PASS, f"Your category ({mine}) is eligible.")
        else:
            add("Category", FAIL, f"Restricted to {', '.join(cats)}; your category is {mine}.")

    # Gender
    gender_rule = (sch.get("gender") or "Any").strip()
    if gender_rule and gender_rule != "Any":
        mine = profile.get("gender")
        if _blank(mine) or mine == "Prefer not to say":
            add("Gender", CHECK, f"Open to {gender_rule} students only. Your gender is not provided.", "gender")
        elif mine == gender_rule:
            add("Gender", PASS, f"Open to {gender_rule} students.")
        elif mine == "Other":
            add("Gender", CHECK, f"Listed for {gender_rule} students; confirm how the scheme treats your gender.")
        else:
            add("Gender", FAIL, f"Open to {gender_rule} students only.")

    # Income
    max_income = sch.get("max_income")
    if not _blank(max_income):
        income = profile.get("annual_income")
        if _blank(income):
            add("Family income", CHECK, f"Family income must be at most {fmt_inr(max_income)}. Your income is missing.", "annual_income")
        elif float(income) <= float(max_income):
            add("Family income", PASS, f"Your income ({fmt_inr(income)}) is within the {fmt_inr(max_income)} limit.")
        else:
            add("Family income", FAIL, f"Your income ({fmt_inr(income)}) is above the {fmt_inr(max_income)} limit.")

    # Marks
    min_marks = sch.get("min_marks")
    if not _blank(min_marks):
        rng = student_marks_range(profile)
        if rng is None:
            add("Academic marks", CHECK, f"Requires at least {min_marks:g}%. Your marks are missing.", "marks_value")
        else:
            low, high = rng
            if low >= float(min_marks):
                note = "" if low == high else " (CGPA converted approximately)"
                add("Academic marks", PASS, f"Your marks (about {low:.1f}%) meet the {min_marks:g}% minimum{note}.")
            elif high < float(min_marks):
                add("Academic marks", FAIL, f"Requires at least {min_marks:g}%; your marks are about {high:.1f}%.")
            else:
                add("Academic marks", CHECK, f"Your CGPA converts to {low:.1f}-{high:.1f}%, close to the {min_marks:g}% minimum. Check your marks memo.")

    # Other scholarship-specific conditions (cannot be decided from the profile)
    other = (sch.get("other_conditions") or "").strip()
    if other:
        add("Other conditions", CHECK, other)

    fails = [c for c in checks if c["outcome"] == FAIL]
    verifies = [c for c in checks if c["outcome"] == CHECK]
    if fails:
        status = NOT_ELIGIBLE
    elif verifies:
        status = VERIFY
    else:
        status = ELIGIBLE
    return {"status": status, "checks": checks, "missing_fields": missing}


def compute_score(profile: dict | None, sch: dict, elig: dict, dl: dict) -> int:
    """Recommendation score 0-100 (0 for Not Eligible). Transparent, rule-based."""
    if elig["status"] == NOT_ELIGIBLE:
        return 0
    profile = profile or {}
    score = 58.0 if elig["status"] == ELIGIBLE else 32.0
    score -= 4 * len(elig["missing_fields"])
    if "All" not in db.split_list(sch.get("categories")) and db.split_list(sch.get("categories")):
        score += 10  # targeted at the student's category
    if "All" not in db.split_list(sch.get("states")) and db.split_list(sch.get("states")):
        score += 8   # state-specific scheme
    if "Any" not in db.split_list(sch.get("courses")) and db.split_list(sch.get("courses")):
        score += 5
    if (sch.get("gender") or "Any") != "Any":
        score += 4
    # Comfortable margins
    if not _blank(sch.get("max_income")) and not _blank(profile.get("annual_income")):
        margin = (float(sch["max_income"]) - float(profile["annual_income"])) / float(sch["max_income"])
        score += 8 * max(0.0, min(1.0, margin))
    rng = student_marks_range(profile) if not _blank(sch.get("min_marks")) else None
    if rng and sch.get("min_marks") is not None and rng[0] >= sch["min_marks"]:
        score += 6 * min(1.0, (rng[0] - sch["min_marks"]) / max(1.0, 100 - sch["min_marks"]) * 2)
    if dl["state"] in ("closing_7", "closing_30"):
        score += 4
    if dl["state"] == "closed":
        score -= 25
    if sch.get("data_status") == db.DATA_STATUS_VERIFIED:
        score += 5
    return int(max(0, min(100, round(score))))


def basic_explanation(sch: dict, elig: dict, score: int | None = None) -> str:
    """Deterministic plain-language explanation (also the fallback when Gemini is unavailable)."""
    passed = [c["message"] for c in elig["checks"] if c["outcome"] == PASS]
    failed = [c["message"] for c in elig["checks"] if c["outcome"] == FAIL]
    verify = [c["message"] for c in elig["checks"] if c["outcome"] == CHECK]
    parts: list[str] = []
    if elig["status"] == ELIGIBLE:
        parts.append("You meet every criterion recorded for this scholarship." if passed else
                     "This scholarship records no restrictive criteria that apply to you.")
        if passed:
            parts.append("Why it matches: " + " ".join(passed))
    elif elig["status"] == VERIFY:
        parts.append("You do not fail any recorded criterion, but some points need to be confirmed.")
        if passed:
            parts.append("Matches: " + " ".join(passed))
        parts.append("To confirm: " + " ".join(verify))
    else:
        parts.append("Not eligible based on the recorded criteria: " + " ".join(failed))
    if sch.get("data_status") != db.DATA_STATUS_VERIFIED:
        parts.append("This is sample data that has not been verified - confirm the criteria on the official website before applying.")
    return " ".join(parts)


def evaluate_all(profile: dict | None, scholarships: list[dict] | None = None) -> list[dict]:
    """Evaluate every scholarship for a profile. Returns dicts with scholarship/result/score/deadline."""
    out = []
    for sch in scholarships if scholarships is not None else db.list_scholarships():
        elig = check_eligibility(profile, sch)
        dl = deadline_info(sch)
        out.append({"scholarship": sch, "result": elig, "deadline": dl,
                    "score": compute_score(profile, sch, elig, dl),
                    "explanation": basic_explanation(sch, elig)})
    return out


# --------------------------------------------------------------------------- #
# UI helpers
# --------------------------------------------------------------------------- #
def status_badge(status: str) -> str:
    cls = {ELIGIBLE: "ok", VERIFY: "warn", NOT_ELIGIBLE: "bad"}.get(status, "muted")
    return f"<span class='sf-badge sf-{cls}'>{esc(status)}</span>"


def data_badge(sch: dict) -> str:
    if sch.get("data_status") == db.DATA_STATUS_VERIFIED:
        return "<span class='sf-badge sf-ok'>Verified data</span>"
    return "<span class='sf-badge sf-sample'>Sample - unverified</span>"


def deadline_badge(info: dict) -> str:
    cls = {"closing_7": "bad", "closing_30": "warn", "closed": "muted", "open": "info",
           "upcoming": "info", "not_published": "muted"}.get(info["state"], "muted")
    return f"<span class='sf-badge sf-{cls}'>{esc(info['label'])}</span>"


def navigate(page: str) -> None:
    st.session_state["nav_target"] = page
    st.rerun()


def render_details(sch: dict) -> None:
    """Full scholarship details (all fields required by the specification)."""
    st.markdown(f"**Provider:** {sch['provider']}")
    st.markdown(sch.get("description") or "_No description in dataset._")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Eligibility criteria**")
        st.markdown(
            f"- Education level: {sch.get('education_levels') or 'Any'}\n"
            f"- Course group: {sch.get('courses') or 'Any'}\n"
            f"- Category: {sch.get('categories') or 'All'}\n"
            f"- State: {sch.get('states') or 'All'}\n"
            f"- Gender: {sch.get('gender') or 'Any'}\n"
            f"- Minimum marks: {str(sch['min_marks']) + '%' if sch.get('min_marks') is not None else 'No minimum recorded'}\n"
            f"- Maximum family income: {fmt_inr(sch['max_income']) if sch.get('max_income') is not None else 'No limit recorded'}"
        )
        if sch.get("other_conditions"):
            st.markdown(f"- Other conditions: {sch['other_conditions']}")
    with c2:
        st.markdown("**Benefits and dates**")
        st.markdown(
            f"- Amount / benefits: {sch.get('amount_text') or 'Not specified in dataset - see official site'}\n"
            f"- Application start: {fmt_date(sch.get('start_date'))}\n"
            f"- Application deadline: {fmt_date(sch.get('deadline'))}"
        )
        st.markdown("**Required documents**")
        docs = db.split_list(sch.get("documents"), ";")
        st.markdown("\n".join(f"- {d}" for d in docs) if docs else "_No documents listed in dataset._")
    st.markdown(f"**Official application link:** {sch['official_url']}")
    if sch.get("data_status") != db.DATA_STATUS_VERIFIED:
        st.warning("Sample data - not verified. Confirm eligibility, amounts and dates on the official website.")
    if sch.get("source_note"):
        st.caption(sch["source_note"])


def render_card(sch: dict, user: dict, item: dict | None = None, key: str = "c") -> None:
    """A scholarship card with badges, key facts, actions and expandable details."""
    sid = sch["id"]
    dl = item["deadline"] if item else deadline_info(sch)
    uid = user["id"]
    with st.container(border=True):
        badges = ""
        if item:
            badges += status_badge(item["result"]["status"])
        badges += deadline_badge(dl) + data_badge(sch)
        st.markdown(
            f"<div class='sf-title'>{esc(sch['name'])}</div>"
            f"<div class='sf-provider'>{esc(sch['provider'])}</div>"
            f"<div class='sf-badges'>{badges}</div>", unsafe_allow_html=True)
        if item:
            st.progress(item["score"] / 100, text=f"Recommendation score: {item['score']}/100"
                        if item["result"]["status"] != NOT_ELIGIBLE else "Not scored (not eligible)")
            st.markdown(item["explanation"])
        elif sch.get("description"):
            st.write(sch["description"])

        f1, f2, f3 = st.columns(3)
        f1.metric("Benefit", (sch.get("amount_text") or "See official site")[:40])
        f2.metric("Max income", fmt_inr(sch["max_income"]) if sch.get("max_income") is not None else "Not recorded")
        f3.metric("Min marks", f"{sch['min_marks']:g}%" if sch.get("min_marks") is not None else "Not recorded")

        saved = sid in db.saved_ids(uid)
        tracked = sid in db.application_ids(uid)
        b1, b2, b3 = st.columns(3)
        with b1:
            if saved:
                if st.button("Saved - remove", key=f"unsave_{key}_{sid}", icon=":material/bookmark_added:", width="stretch"):
                    db.unsave_scholarship(uid, sid)
                    st.rerun()
            elif st.button("Save", key=f"save_{key}_{sid}", icon=":material/bookmark:", width="stretch"):
                db.save_scholarship(uid, sid)
                st.rerun()
        with b2:
            if tracked:
                st.button("In my applications", key=f"tracked_{key}_{sid}", icon=":material/task_alt:",
                          disabled=True, width="stretch")
            elif st.button("Add to applications", key=f"track_{key}_{sid}", icon=":material/add_task:", width="stretch"):
                db.add_application(uid, sid, "Interested")
                st.rerun()
        with b3:
            st.link_button("Official site", sch["official_url"], icon=":material/open_in_new:", width="stretch")

        if item and item["result"]["checks"]:
            with st.expander("Eligibility breakdown"):
                icon = {PASS: ":material/check_circle:", FAIL: ":material/cancel:", CHECK: ":material/help:"}
                for c in item["result"]["checks"]:
                    st.markdown(f"{icon[c['outcome']]} **{c['criterion']}** - {c['message']}")
                if item["result"]["missing_fields"]:
                    st.info("Missing profile information: " + ", ".join(
                        FIELD_LABELS.get(f, f) for f in item["result"]["missing_fields"]))
        with st.expander("Full details"):
            render_details(sch)


# --------------------------------------------------------------------------- #
# Page: AI Scholarship Finder
# --------------------------------------------------------------------------- #
def render_finder_page(user: dict) -> None:
    from agents import run_recommendation, gemini_available  # lazy import avoids a circular import

    st.markdown("## AI Scholarship Finder")
    st.caption("Five LangGraph agents analyse your profile, search the database, check eligibility with fixed rules, "
               "rank the matches and explain them.")
    profile = db.get_profile(user["id"])
    if not profile:
        st.warning("Complete your student profile first so the agents have something to match against.")
        if st.button("Go to My Profile", icon=":material/person:"):
            navigate("My Profile")
        return

    c1, c2, c3 = st.columns([2, 2, 2])
    include_closed = c1.toggle("Include closed scholarships", value=False)
    use_ai = c2.toggle("Gemini explanations", value=gemini_available(), disabled=not gemini_available(),
                       help="Needs GEMINI_API_KEY in your .env file. Without it, rule-based explanations are used.")
    if c3.button("Find my scholarships", type="primary", icon=":material/search:", width="stretch"):
        with st.status("Running the agent workflow...", expanded=False) as status:
            result = run_recommendation(user["id"], include_closed=include_closed, use_llm=use_ai)
            status.update(label="Agent workflow finished", state="complete")
        result["_user_id"] = user["id"]
        st.session_state["rec_result"] = result

    result = st.session_state.get("rec_result")
    if not result or result.get("_user_id") != user["id"]:
        st.info("Press **Find my scholarships** to run the workflow.")
        return
    _render_recommendation(user, result)


def _render_recommendation(user: dict, result: dict) -> None:
    status = result.get("status")
    with st.expander("Agent workflow trace"):
        for line in result.get("trace", []):
            st.markdown(f"- {line}")
        if result.get("errors"):
            for e in result["errors"]:
                st.error(e)
    if status == "incomplete_profile":
        st.warning(result.get("message", "Your profile is incomplete."))
        if st.button("Complete my profile", icon=":material/person:"):
            navigate("My Profile")
        return
    if status == "error":
        st.error(result.get("message", "Something went wrong while matching scholarships."))
        return
    if status == "no_scholarships":
        st.info(result.get("message", "No scholarships are available."))
        return

    ranked = result.get("ranked", [])
    not_eligible = result.get("not_eligible", [])
    eligible = [r for r in ranked if r["result"]["status"] == ELIGIBLE]
    verify = [r for r in ranked if r["result"]["status"] == VERIFY]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Eligible", len(eligible))
    m2.metric("Needs verification", len(verify))
    m3.metric("Not eligible", len(not_eligible))
    m4.metric("Evaluated", len(ranked) + len(not_eligible))
    if result.get("llm_used"):
        st.caption("Explanations written by Gemini from the rule-based results. Eligibility decisions always come from fixed rules.")
    else:
        st.caption("Explanations generated by the rule engine (Gemini not used).")
    if status == "no_matches":
        st.info(result.get("message", ""))

    if ranked:
        top = ranked[:10]
        colors = {ELIGIBLE: "#16A34A", VERIFY: "#D97706"}
        fig = go.Figure(go.Bar(
            x=[r["score"] for r in reversed(top)],
            y=[r["scholarship"]["name"][:46] for r in reversed(top)],
            orientation="h",
            marker_color=[colors[r["result"]["status"]] for r in reversed(top)],
            hovertemplate="%{y}<br>Score %{x}<extra></extra>",
        ))
        fig.update_layout(template="plotly_white", height=60 + 38 * len(top), margin=dict(l=0, r=10, t=30, b=0),
                          title="Recommendation scores (green = eligible, amber = needs verification)",
                          xaxis=dict(range=[0, 100], title="Score"), font=dict(family="Manrope, sans-serif"))
        st.plotly_chart(fig, width="stretch")

    missing = sorted({f for r in ranked + not_eligible for f in r["result"]["missing_fields"]})
    if missing:
        st.info("Missing information limited some results: "
                + ", ".join(FIELD_LABELS.get(f, f) for f in missing)
                + ". Update your profile to improve accuracy.")

    t1, t2, t3 = st.tabs([f"Eligible ({len(eligible)})", f"Needs verification ({len(verify)})",
                          f"Not eligible ({len(not_eligible)})"])
    for tab, items, tag in ((t1, eligible, "elig"), (t2, verify, "ver"), (t3, not_eligible, "no")):
        with tab:
            if not items:
                st.write("Nothing in this group.")
            for item in items:
                render_card(item["scholarship"], user, item, key=f"find_{tag}")


# --------------------------------------------------------------------------- #
# Page: Browse and search
# --------------------------------------------------------------------------- #
DEADLINE_FILTERS = ["Any", "Open (not closed)", "Closing within 7 days", "Closing within 30 days",
                    "Closed / expired", "Deadline not published"]
SORT_OPTIONS = ["Deadline (soonest first)", "Recommendation score (best first)", "Name (A-Z)"]


def _matches_filters(sch: dict, q: str, state: str, category: str, level: str, group: str,
                     income: float, dl_filter: str, dl: dict) -> bool:
    if q:
        hay = f"{sch['name']} {sch['provider']} {sch.get('description') or ''}".lower()
        if not all(tok in hay for tok in q.lower().split()):
            return False
    states = db.split_list(sch.get("states"))
    if state != "Any" and states and "All" not in states and state not in states:
        return False
    cats = db.split_list(sch.get("categories"))
    if category != "Any" and cats and "All" not in cats and category not in cats:
        return False
    levels = db.split_list(sch.get("education_levels"))
    if level != "Any" and levels and level not in levels:
        return False
    groups = db.split_list(sch.get("courses"))
    if group != "Any" and groups and "Any" not in groups and group not in groups:
        return False
    if income > 0 and sch.get("max_income") is not None and income > sch["max_income"]:
        return False
    s = dl["state"]
    if dl_filter == "Open (not closed)" and s in ("closed",):
        return False
    if dl_filter == "Closing within 7 days" and s != "closing_7":
        return False
    if dl_filter == "Closing within 30 days" and s not in ("closing_7", "closing_30"):
        return False
    if dl_filter == "Closed / expired" and s != "closed":
        return False
    if dl_filter == "Deadline not published" and s != "not_published":
        return False
    return True


def render_browse_page(user: dict) -> None:
    st.markdown("## Browse and search scholarships")
    st.caption("Search the database, narrow it with filters, and sort by deadline or by how well it fits your profile.")
    profile = db.get_profile(user["id"])
    with st.container(border=True):
        q = st.text_input("Scholarship name", placeholder="Search by name, provider or keyword")
        r1 = st.columns(4)
        state = r1[0].selectbox("State", ["Any"] + db.STATES)
        category = r1[1].selectbox("Category", ["Any"] + db.CATEGORIES)
        level = r1[2].selectbox("Education level", ["Any"] + db.EDUCATION_LEVELS)
        group = r1[3].selectbox("Course group", ["Any"] + db.COURSE_GROUP_NAMES)
        r2 = st.columns([2, 2, 2])
        income = r2[0].number_input("My family income (INR)", min_value=0.0, step=10000.0, value=0.0,
                                    help="Hides schemes whose income limit is below this. 0 = no filter.")
        dl_filter = r2[1].selectbox("Application deadline", DEADLINE_FILTERS)
        sort_by = r2[2].selectbox("Sort by", SORT_OPTIONS)

    items = evaluate_all(profile)
    items = [i for i in items if _matches_filters(i["scholarship"], q, state, category, level, group,
                                                  income, dl_filter, i["deadline"])]
    if sort_by == SORT_OPTIONS[0]:
        far = date.max.isoformat()
        items.sort(key=lambda i: (i["scholarship"].get("deadline") or far, i["scholarship"]["name"]))
        st.caption("Scholarships without a published deadline are listed last.")
    elif sort_by == SORT_OPTIONS[1]:
        if not profile:
            st.info("Complete your profile to get recommendation scores. Showing A-Z for now.")
            items.sort(key=lambda i: i["scholarship"]["name"].lower())
        else:
            items.sort(key=lambda i: (-i["score"], i["scholarship"]["name"]))
    else:
        items.sort(key=lambda i: i["scholarship"]["name"].lower())

    st.markdown(f"**{len(items)}** scholarship{'s' if len(items) != 1 else ''} found")
    if not items:
        st.info("No scholarships match these filters. Try clearing some of them.")
    for item in items[:50]:
        render_card(item["scholarship"], user, item if profile else None, key="browse")
    if len(items) > 50:
        st.caption("Showing the first 50 results. Narrow the filters to see others.")
