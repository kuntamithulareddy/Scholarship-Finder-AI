# Scholarship Finder AI - Smart Scholarship Recommendation System

A Streamlit + LangGraph + Gemini application that helps Indian students find scholarships they qualify for.
Eligibility is decided by **deterministic Python rules**; Gemini only writes explanations and chat answers.

## Features

| Area | What you get |
|---|---|
| Accounts | Student registration, bcrypt-hashed passwords, login/logout, student and admin roles, login lockout after 5 failures, password change |
| Profile | Save, view and update all required academic and financial details |
| AI Scholarship Finder | 5-agent LangGraph workflow: profile analysis, search, eligibility, ranking, explanation |
| Eligibility checker | **Eligible / Not Eligible / Needs Verification** with a reason for every criterion; missing data is never assumed |
| Browse and search | Filter by name, state, category, education level, course group, family income, deadline; sort by deadline, score or name |
| Scholarship details | Provider, description, criteria, minimum marks, maximum income, benefits, dates, documents, official link |
| Application tracking | Save scholarships; statuses Interested, Not Started, Applied, Under Review, Approved, Rejected; notes |
| Deadline alerts | Closing within 7 days, within 30 days, expired; dashboard reminders; stored notifications |
| Chatbot | LangGraph chatbot with session history that answers only from the database and says when something is unknown |
| Document checklist | Per-scholarship checklist with completion tracking |
| Admin dashboard | Statistics, add/edit/delete scholarships, student records (CSV export), all applications |

## Requirements

* Python **3.10 or newer** (3.11 or 3.12 recommended)
* A Gemini API key is **optional** (free key at https://aistudio.google.com/apikey). Without it the app runs in rule-based mode.

## Project structure

Create this folder structure (the zip already contains it):

```
Scholarship_Finder_AI/
    app.py              entry point, theme, landing page, navigation
    database.py         SQLite schema, constants, validated CRUD
    auth.py             registration, login, bcrypt, role checks
    student.py          dashboard, profile, saved, applications, checklist
    admin.py            admin dashboard
    scholarship.py      eligibility engine, scoring, deadlines, finder and browse pages
    agents.py           LangGraph agents (recommendation + chatbot) and Gemini helper
    chatbot.py          chatbot page and graph runner
    notifications.py    deadline alerts and notifications page
    requirements.txt
    .env.example
    scholarships.csv    sample dataset (unverified)
    README.md
    .streamlit/config.toml   purple / blue / white theme
```

## Setup on Windows (Command Prompt or PowerShell)

```bat
cd Scholarship_Finder_AI
py -m venv venv
venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
notepad .env
streamlit run app.py
```

PowerShell may block activation. If so, run this once in the same window, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
venv\Scripts\Activate.ps1
```

The app opens at http://localhost:8501.

### macOS / Linux

```bash
cd Scholarship_Finder_AI
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

## Configuration (`.env`)

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Enables Gemini explanations and chat answers. Leave blank for rule-based mode. |
| `GEMINI_MODEL` | Default `gemini-2.5-flash`. |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | First admin account, created automatically if no admin exists. |
| `DATABASE_PATH` | Optional custom SQLite file location. |

**Default admin login:** `admin@scholarfinder.local` / `Admin@12345`. Change it from the sidebar (Change password) after your first login.
Students register themselves on the landing page; nobody can register as admin from the UI.

## How it works

### Recommendation workflow (`agents.py`)

```
Student Input -> Profile Analysis -> Scholarship Search -> Eligibility Check
              -> Recommendation Ranking -> AI Explanation -> Results
```

* Shared state: `RecommendationState` (TypedDict); one function per agent node; `MemorySaver` checkpointing per run.
* Conditional edges: incomplete profile -> stop with the list of missing fields; no candidates -> stop; nothing eligible -> skip ranking but still return reasons; any agent error -> end with a message.
* The Explanation agent asks Gemini to rewrite the already-decided facts. If Gemini is missing or fails, rule-based explanations are used.

### Chatbot workflow

`retrieve_context -> chatbot_agent -> END`. Retrieval pulls the matching scholarships (and the student's own eligibility results) from SQLite and hands them to Gemini with strict "use only this context" instructions. Conversation history lives in the LangGraph checkpointer for the chat session. Without Gemini, answers are assembled directly from the database.

### Eligibility rules (`scholarship.py`)

Each scholarship is compared on education level, course group, state, category, gender, family income, minimum marks and free-text other conditions.

* Any failed criterion -> **Not Eligible**
* No failures, but missing student data or an unverifiable condition -> **Needs Verification**
* Everything recorded passes -> **Eligible**
* A CGPA has no official conversion, so it is treated as 9.5-10 x CGPA; borderline cases become Needs Verification.

### Recommendation score (0-100)

Base 58 (Eligible) or 32 (Needs Verification), minus 4 per missing field; plus bonuses for category-specific (+10), state-specific (+8), course-specific (+5) and gender-specific (+4) schemes, income margin (up to +8), marks margin (up to +6), deadline within 30 days (+4) and verified data (+5); minus 25 if closed. Not Eligible scores 0.

### Deadlines

Alerts use the real `start_date` and `deadline` values stored in the database. Scholarships with no deadline are shown as "Deadline not published" and cannot trigger alerts.

## Sample dataset - read this

`scholarships.csv` holds 12 entries modelled on National Scholarship Portal, Telangana ePASS, AICTE and UGC schemes, with official portal links. They are **all marked "Sample - Unverified"**: criteria were written from general public descriptions and were **not** checked against the live portals. **Amounts and deadlines are intentionally blank.** Before real use:

1. Open each scheme on its official site and check the criteria.
2. Log in as admin, edit the scholarship, fill in amount, start date and deadline.
3. Change *Data status* to **Verified** only when every detail has been confirmed.

Unverifiable conditions (for example minority-community membership) go into *Other conditions*, which always produces **Needs Verification**.

To reload the CSV, delete `scholarship_finder.db` (this removes all data) and restart.

## Database tables

`users`, `student_profiles`, `scholarships`, `applications`, `saved_scholarships`, `document_checklists`, `notifications` - with foreign keys (cascade deletes), UNIQUE constraints to prevent duplicates, CHECK constraints for roles and statuses.

## Security notes

* bcrypt password hashing; API key only from `.env` (never shown in the UI or logs)
* parameterised SQL everywhere; all form input validated in `database.py`
* admin pages re-check the role in the database on every render
* scholarship text is HTML-escaped before display
* `.env` and the `.db` file should stay out of version control

## Troubleshooting

* **`streamlit` is not recognised** - activate the virtual environment first (`venv\Scripts\activate`).
* **Gemini errors in the sidebar or chat** - check `GEMINI_API_KEY`, internet access and quota. The app falls back to database answers automatically.
* **Port already in use** - `streamlit run app.py --server.port 8502`.
* **Icons or fonts look different offline** - fonts load from Google Fonts; the app still works without them.
