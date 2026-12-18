"""
app.py - Scholarship Finder AI: entry point, theme, landing page and navigation.

Run with:  streamlit run app.py
"""
import streamlit as st

import auth
import database as db
from admin import render_admin_page
from agents import gemini_available
from chatbot import render_chatbot_page
from notifications import render_notifications_page
from scholarship import esc, render_browse_page, render_finder_page
from student import (
    render_applications_page, render_checklist_page, render_dashboard, render_profile_page,
    render_saved_page,
)

st.set_page_config(page_title="Scholarship Finder AI", page_icon=":material/school:", layout="wide",
                   initial_sidebar_state="expanded")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700&family=Sora:wght@500;600;700&display=swap');
:root { --ink:#1E1B4B; --violet:#6D28D9; --blue:#2563EB; --mist:#F5F3FF; --line:#E4E0F7; --muted:#5B5886; }
html, body, [class*="st-"], .stMarkdown, button, input, textarea { font-family:'Manrope', sans-serif; }
h1, h2, h3, h4, .sf-title, .sf-brand, .sf-hero h1 { font-family:'Sora', sans-serif !important; color:var(--ink); letter-spacing:-0.01em; }
.block-container { padding-top:2.2rem; max-width:1180px; }

/* sidebar */
section[data-testid="stSidebar"] { border-right:1px solid var(--line); }
.sf-brand { font-size:1.15rem; font-weight:700; color:var(--violet) !important; margin:0.2rem 0 0.1rem; }
.sf-brand-sub { color:var(--muted); font-size:0.8rem; margin-bottom:0.8rem; }
.sf-user { background:#fff; border:1px solid var(--line); border-radius:10px; padding:0.55rem 0.8rem; margin-bottom:0.9rem; font-size:0.85rem; }
.sf-user b { color:var(--ink); }
section[data-testid="stSidebar"] div[role="radiogroup"] { gap:2px; }
section[data-testid="stSidebar"] div[role="radiogroup"] > label { padding:0.5rem 0.7rem; border-radius:8px; width:100%; cursor:pointer; }
section[data-testid="stSidebar"] div[role="radiogroup"] > label > div:first-child { display:none; }
section[data-testid="stSidebar"] div[role="radiogroup"] > label:hover { background:#EDE9FE; }
section[data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) { background:var(--violet); }
section[data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) * { color:#fff !important; }

/* cards, badges */
.sf-title { font-size:1.08rem; font-weight:600; line-height:1.3; }
.sf-provider { color:var(--muted); font-size:0.85rem; margin:0.1rem 0 0.5rem; }
.sf-badges { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:0.6rem; }
.sf-badge { display:inline-block; padding:2px 10px; border-radius:999px; font-size:0.74rem; font-weight:600; margin-right:4px; border:1px solid transparent; }
.sf-ok { background:#DCFCE7; color:#166534; border-color:#BBF7D0; }
.sf-warn { background:#FEF3C7; color:#92400E; border-color:#FDE68A; }
.sf-bad { background:#FEE2E2; color:#991B1B; border-color:#FECACA; }
.sf-info { background:#DBEAFE; color:#1E40AF; border-color:#BFDBFE; }
.sf-muted { background:#F1F5F9; color:#475569; border-color:#E2E8F0; }
.sf-sample { background:#fff; color:#6D28D9; border:1px dashed #6D28D9; }
.sf-score { color:var(--muted); font-size:0.8rem; margin-left:6px; }
[data-testid="stMetric"] { background:var(--mist); border:1px solid var(--line); border-radius:12px; padding:0.7rem 0.9rem; }
[data-testid="stMetricLabel"] p { color:var(--muted); font-size:0.8rem; }
[data-testid="stMetricValue"] { color:var(--ink); font-family:'Sora', sans-serif; font-size:1.35rem; }
[data-testid="stVerticalBlockBorderWrapper"] { border-color:var(--line) !important; border-radius:14px !important; }

/* landing */
.sf-hero h1 { font-size:2.5rem; line-height:1.15; margin:0 0 0.8rem; }
.sf-hero p { color:var(--muted); font-size:1.05rem; max-width:34rem; margin-bottom:1.4rem; }
.sf-hero-wrap { background:linear-gradient(135deg, #6D28D9 0%, #2563EB 100%); border-radius:20px; padding:2rem 2.2rem; margin-bottom:1.2rem; }
.sf-hero-wrap h1, .sf-hero-wrap p { color:#fff !important; }
.sf-hero-wrap p { opacity:0.92; margin-bottom:0.2rem; }
.sf-example { background:#fff; border:1px solid var(--line); border-radius:14px; padding:0.4rem 1rem; }
.sf-example-row { padding:0.65rem 0; border-bottom:1px solid var(--line); }
.sf-example-row:last-child { border-bottom:none; }
.sf-example-row .n { font-weight:600; color:var(--ink); font-size:0.92rem; }
.sf-example-row .r { color:var(--muted); font-size:0.84rem; margin-top:2px; }
.sf-cap { color:var(--muted); font-size:0.8rem; margin:0.2rem 0 0.4rem; }
.sf-step { border-left:3px solid var(--violet); padding:0.2rem 0 0.2rem 0.8rem; }
.sf-step b { color:var(--ink); font-family:'Sora', sans-serif; font-size:0.95rem; }
.sf-step span { display:block; color:var(--muted); font-size:0.84rem; margin-top:2px; }
@media (max-width: 640px) { .sf-hero h1 { font-size:1.8rem; } .sf-hero-wrap { padding:1.3rem; } }
</style>
"""

STUDENT_PAGES = {
    "Dashboard": ":material/dashboard:",
    "AI Scholarship Finder": ":material/auto_awesome:",
    "Browse Scholarships": ":material/search:",
    "Saved Scholarships": ":material/bookmark:",
    "My Applications": ":material/task_alt:",
    "Document Checklist": ":material/checklist:",
    "AI Chatbot": ":material/forum:",
    "Notifications": ":material/notifications:",
    "My Profile": ":material/person:",
}
ADMIN_PAGES = {"Admin Dashboard": ":material/admin_panel_settings:"}


@st.cache_resource(show_spinner="Setting up the database...")
def bootstrap() -> bool:
    db.init_db()
    auth.ensure_admin_exists()
    return True


# --------------------------------------------------------------------------- #
# Landing page (signed-out)
# --------------------------------------------------------------------------- #
def render_landing() -> None:
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown(
            "<div class='sf-hero-wrap sf-hero'><h1>Find the scholarships you actually qualify for.</h1>"
            "<p>Enter your marks, family income, category and course once. Rule-based checks decide "
            "eligibility and AI agents rank and explain the matches. Nothing is assumed when your "
            "details are missing.</p></div>", unsafe_allow_html=True)
        st.markdown("<div class='sf-cap'>Example of what an eligibility result looks like</div>", unsafe_allow_html=True)
        st.markdown(
            "<div class='sf-example'>"
            "<div class='sf-example-row'><div class='n'>Post Matric Scholarship for SC Students "
            "<span class='sf-badge sf-ok'>Eligible</span></div>"
            "<div class='r'>Category SC is covered. Income of ₹2,10,000 is within the ₹2,50,000 limit.</div></div>"
            "<div class='sf-example-row'><div class='n'>Merit-cum-Means Scholarship (Minorities) "
            "<span class='sf-badge sf-warn'>Needs Verification</span></div>"
            "<div class='r'>Marks and income pass, but community membership is not in your profile.</div></div>"
            "<div class='sf-example-row'><div class='n'>AICTE Pragati Scholarship for Girl Students "
            "<span class='sf-badge sf-bad'>Not Eligible</span></div>"
            "<div class='r'>Open to girl students only; your profile says otherwise.</div></div>"
            "</div>", unsafe_allow_html=True)
    with right:
        with st.container(border=True):
            st.markdown("#### Start with your account")
            auth.render_auth_forms()

    st.markdown("### How the agents work")
    steps = [("Profile analysis", "Checks your details are complete and valid."),
             ("Scholarship search", "Pulls candidate schemes from the database."),
             ("Eligibility check", "Applies fixed rules on marks, income, category, state and course."),
             ("Ranking", "Scores every match you could apply for."),
             ("Explanation", "Tells you why each one fits, in plain language.")]
    for col, (title, text) in zip(st.columns(5), steps):
        col.markdown(f"<div class='sf-step'><b>{esc(title)}</b><span>{esc(text)}</span></div>", unsafe_allow_html=True)
    st.markdown("")
    st.info("The bundled scholarship list is sample data and is marked unverified. Criteria, amounts and "
            "dates can change, so always confirm on the official website before you apply.")


# --------------------------------------------------------------------------- #
# Signed-in shell
# --------------------------------------------------------------------------- #
def render_sidebar(user: dict, pages: dict) -> str:
    with st.sidebar:
        st.markdown("<div class='sf-brand'>Scholarship Finder AI</div>"
                    "<div class='sf-brand-sub'>Smart scholarship recommendations</div>", unsafe_allow_html=True)
        role = "Administrator" if user["role"] == "admin" else "Student"
        st.markdown(f"<div class='sf-user'><b>{esc(user['full_name'])}</b><br>{esc(user['email'])}<br>{role}</div>",
                    unsafe_allow_html=True)
        names = list(pages)
        target = st.session_state.pop("nav_target", None)
        if target in names:
            st.session_state["nav_radio"] = target
        if st.session_state.get("nav_radio") not in names:
            st.session_state["nav_radio"] = names[0]
        unread = db.unread_count(user["id"]) if user["role"] == "student" else 0

        def label(p: str) -> str:
            extra = f" ({unread})" if p == "Notifications" and unread else ""
            return f"{pages[p]} {p}{extra}"

        page = st.radio("Navigation", names, key="nav_radio", format_func=label, label_visibility="collapsed")
        st.divider()
        with st.expander("Change password"):
            with st.form("pw_form", clear_on_submit=True):
                old = st.text_input("Current password", type="password")
                new = st.text_input("New password", type="password")
                conf = st.text_input("Confirm new password", type="password")
                if st.form_submit_button("Update password"):
                    try:
                        auth.change_password(user["id"], old, new, conf)
                        st.success("Password updated.")
                    except db.ValidationError as exc:
                        st.error(str(exc))
        st.caption("AI mode: Gemini connected" if gemini_available() else "AI mode: rule-based (no Gemini key)")
        if st.button("Log out", icon=":material/logout:", width="stretch"):
            auth.logout_user()
            st.rerun()
    return page


def route(page: str, user: dict) -> None:
    if page == "Admin Dashboard":
        if auth.uses_default_admin_password():
            st.warning("This admin account still uses the default password. Change it from the sidebar.")
        render_admin_page(user)
        return
    if user["role"] != "student":
        st.error("Access denied.")
        return
    {
        "Dashboard": render_dashboard,
        "AI Scholarship Finder": render_finder_page,
        "Browse Scholarships": render_browse_page,
        "Saved Scholarships": render_saved_page,
        "My Applications": render_applications_page,
        "Document Checklist": render_checklist_page,
        "AI Chatbot": render_chatbot_page,
        "Notifications": render_notifications_page,
        "My Profile": render_profile_page,
    }[page](user)


def main() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    try:
        bootstrap()
    except Exception as exc:
        st.error(f"Could not initialise the database: {exc}")
        st.stop()
    user = auth.current_user()
    if not user:
        render_landing()
        return
    # Re-read the role from the database so a changed role takes effect immediately
    fresh = db.get_user_by_id(user["id"])
    if not fresh:
        auth.logout_user()
        st.rerun()
    user = {"id": fresh["id"], "full_name": fresh["full_name"], "email": fresh["email"], "role": fresh["role"]}
    st.session_state["user"] = user
    pages = ADMIN_PAGES if user["role"] == "admin" else STUDENT_PAGES
    page = render_sidebar(user, pages)
    route(page, user)


main()
