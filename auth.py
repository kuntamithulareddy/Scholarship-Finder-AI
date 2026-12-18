"""
auth.py - Registration, login/logout, bcrypt hashing, session handling and role checks.

Sessions live in st.session_state["user"]. Admin authorisation is always re-checked
against the database role so a stale or tampered session value cannot grant access.
"""
import os
import re
import time

import bcrypt
import streamlit as st

import database as db

MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 60
MIN_PASSWORD = 8


# --------------------------------------------------------------------------- #
# Password hashing
# --------------------------------------------------------------------------- #
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise db.ValidationError(f"Password must be at least {MIN_PASSWORD} characters.")
    if len(password.encode("utf-8")) > 72:
        raise db.ValidationError("Password must be at most 72 bytes (bcrypt limit).")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise db.ValidationError("Password must contain at least one letter and one number.")


# --------------------------------------------------------------------------- #
# Account operations
# --------------------------------------------------------------------------- #
def register_student(full_name: str, email: str, password: str, confirm: str) -> dict:
    """Create a student account. Raises db.ValidationError with a user-friendly message."""
    if password != confirm:
        raise db.ValidationError("Passwords do not match.")
    validate_password(password)
    user_id = db.create_user(full_name, email, hash_password(password), role="student")
    return db.get_user_by_id(user_id)  # type: ignore[return-value]


def authenticate(email: str, password: str) -> dict | None:
    user = db.get_user_by_email(email)
    if user and verify_password(password, user["password_hash"]):
        return user
    return None


def change_password(user_id: int, old: str, new: str, confirm: str) -> None:
    """Change a password after verifying the current one. Raises db.ValidationError."""
    user = db.get_user_by_id(user_id)
    if not user or not verify_password(old, user["password_hash"]):
        raise db.ValidationError("Current password is incorrect.")
    if new != confirm:
        raise db.ValidationError("New passwords do not match.")
    validate_password(new)
    db.update_password_hash(user_id, hash_password(new))


def uses_default_admin_password() -> bool:
    """True if the logged-in admin still has the documented default password."""
    user = current_user()
    row = db.get_user_by_id(user["id"]) if user else None
    return bool(row and row["role"] == "admin" and verify_password("Admin@12345", row["password_hash"]))


def ensure_admin_exists() -> None:
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD (.env) when no admin exists."""
    if db.count_admins() > 0:
        return
    email = os.getenv("ADMIN_EMAIL", "admin@scholarfinder.local")
    password = os.getenv("ADMIN_PASSWORD", "Admin@12345")
    try:
        db.create_user("Administrator", email, hash_password(password), role="admin")
    except db.ValidationError:
        pass  # e-mail already used by a student account; admin can be set up manually


# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #
def current_user() -> dict | None:
    return st.session_state.get("user")


def login_user(user: dict) -> None:
    st.session_state.clear()
    st.session_state["user"] = {"id": user["id"], "full_name": user["full_name"],
                                "email": user["email"], "role": user["role"]}


def logout_user() -> None:
    st.session_state.clear()


def is_admin() -> bool:
    """True only if a user is logged in AND the database still says they are an admin."""
    user = current_user()
    if not user or user.get("role") != "admin":
        return False
    row = db.get_user_by_id(user["id"])
    return bool(row and row["role"] == "admin")


def require_admin() -> bool:
    """Call at the top of every admin page; renders an error and returns False if unauthorised."""
    if is_admin():
        return True
    st.error("Access denied. This page is only available to administrators.")
    return False


# --------------------------------------------------------------------------- #
# Login / registration UI
# --------------------------------------------------------------------------- #
def _locked_seconds() -> int:
    until = st.session_state.get("lock_until", 0)
    return max(0, int(until - time.time()))


def render_auth_forms() -> None:
    tab_login, tab_register = st.tabs(["Log in", "Create account"])
    with tab_login:
        with st.form("login_form"):
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            submitted = st.form_submit_button("Log in", type="primary", width="stretch")
        if submitted:
            wait = _locked_seconds()
            if wait:
                st.error(f"Too many failed attempts. Try again in {wait} seconds.")
            elif not email.strip() or not password:
                st.error("Enter your email and password.")
            else:
                user = authenticate(email, password)
                if user:
                    login_user(user)
                    st.rerun()
                else:
                    attempts = st.session_state.get("failed_attempts", 0) + 1
                    st.session_state["failed_attempts"] = attempts
                    if attempts >= MAX_ATTEMPTS:
                        st.session_state["lock_until"] = time.time() + LOCKOUT_SECONDS
                        st.session_state["failed_attempts"] = 0
                    st.error("Incorrect email or password.")
    with tab_register:
        with st.form("register_form"):
            name = st.text_input("Full name", key="reg_name")
            email = st.text_input("Email", key="reg_email")
            p1 = st.text_input("Password", type="password", key="reg_pw1",
                               help="At least 8 characters with a letter and a number.")
            p2 = st.text_input("Confirm password", type="password", key="reg_pw2")
            submitted = st.form_submit_button("Create student account", type="primary", width="stretch")
        if submitted:
            try:
                user = register_student(name, email, p1, p2)
                login_user(user)
                st.rerun()
            except db.ValidationError as exc:
                st.error(str(exc))
