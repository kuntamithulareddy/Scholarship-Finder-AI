"""
agents.py - LangGraph multi-agent workflows for Scholarship Finder AI.

Recommendation workflow (StateGraph):
  START -> profile_analysis -> scholarship_search -> eligibility_checker
        -> recommendation -> explanation -> END
  with conditional edges for incomplete profiles, empty databases, no eligible
  scholarships and errors.

Chatbot workflow (StateGraph):
  START -> retrieve_context -> chatbot_agent -> END

Eligibility is decided by deterministic Python rules (scholarship.check_eligibility).
Gemini is used only to write natural-language explanations / answers.
"""
import json
import operator
import os
import re
import uuid
from datetime import date
from functools import lru_cache
from typing import Annotated, Any, Optional, TypedDict

from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

import database as db
from scholarship import (
    ELIGIBLE, FIELD_LABELS, NOT_ELIGIBLE, VERIFY, PASS, FAIL, CHECK,
    basic_explanation, check_eligibility, compute_score, deadline_info, evaluate_all,
    fmt_date, fmt_inr, profile_missing_fields,
)

load_dotenv(db.BASE_DIR / ".env")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")


# --------------------------------------------------------------------------- #
# Gemini helper (never raises; returns (text, error))
# --------------------------------------------------------------------------- #
def _api_key() -> str:
    key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    return "" if key.lower().startswith("your_") else key


def gemini_available() -> bool:
    """True when an API key is configured and the google-genai SDK is installed."""
    if not _api_key():
        return False
    try:
        from google import genai  # noqa: F401
        return True
    except Exception:
        return False


def gemini_generate(prompt: str, system: Optional[str] = None, temperature: float = 0.2,
                    max_output_tokens: int = 2048, json_mode: bool = False) -> tuple:
    """Call Gemini. Returns (text, None) on success or (None, short_error_message) on any failure."""
    if not _api_key():
        return None, "GEMINI_API_KEY is not configured."
    try:
        from google import genai
        from google.genai import types
    except Exception:
        return None, "The google-genai package is not installed."
    try:
        client = genai.Client(api_key=_api_key(), http_options=types.HttpOptions(timeout=45_000))
        cfg = types.GenerateContentConfig(
            system_instruction=system, temperature=temperature, max_output_tokens=max_output_tokens,
            response_mime_type="application/json" if json_mode else None,
        )
        resp = client.models.generate_content(model=GEMINI_MODEL, contents=prompt, config=cfg)
        text = (resp.text or "").strip()
        if not text:
            return None, "Gemini returned an empty response."
        return text, None
    except Exception as exc:  # network, quota, auth, safety ...
        msg = str(exc).replace(_api_key(), "***")
        return None, f"Gemini request failed: {msg[:200]}"


# =========================================================================== #
# RECOMMENDATION WORKFLOW
# =========================================================================== #
class RecommendationState(TypedDict, total=False):
    user_id: int
    include_closed: bool
    use_llm: bool
    profile: Optional[dict]
    missing_fields: list
    optional_missing: list
    blocking: bool
    scholarships: list
    candidates: list
    results: list
    ranked: list
    not_eligible: list
    status: str            # ok | incomplete_profile | no_scholarships | no_matches | error
    message: str
    llm_used: bool
    trace: Annotated[list, operator.add]
    errors: Annotated[list, operator.add]


def _fail(node: str, exc: Exception) -> dict:
    return {"status": "error", "message": f"The {node} step failed. Please try again.",
            "errors": [f"{node}: {exc}"], "trace": [f"{node}: failed"]}


def profile_analysis_agent(state: RecommendationState) -> dict:
    """Agent 1 - load and validate the student profile, list missing information."""
    try:
        profile = state.get("profile") or db.get_profile(state["user_id"])
        missing = profile_missing_fields(profile)
        issues: list = []
        if profile:
            try:
                db.validate_profile(profile)
            except db.ValidationError as exc:
                issues.append(str(exc))
        optional_missing = [] if profile and profile.get("gender") else ["gender"]
        blocking = bool(missing) or bool(issues)
        update: dict = {"profile": profile, "missing_fields": missing,
                        "optional_missing": optional_missing, "blocking": blocking}
        if blocking:
            labels = [FIELD_LABELS.get(f, f) for f in missing]
            parts = []
            if not profile:
                parts.append("You have not saved a student profile yet.")
            if labels:
                parts.append("Missing: " + ", ".join(labels) + ".")
            parts.extend(issues)
            update["status"] = "incomplete_profile"
            update["message"] = " ".join(parts)
            update["trace"] = ["Profile Analysis Agent: profile is incomplete or invalid - workflow stopped."]
        else:
            note = " Optional field not provided: gender." if optional_missing else ""
            update["trace"] = [f"Profile Analysis Agent: profile is complete and valid.{note}"]
        return update
    except Exception as exc:
        return _fail("profile analysis", exc)


def scholarship_search_agent(state: RecommendationState) -> dict:
    """Agent 2 - search the scholarship database for candidates."""
    try:
        every = db.list_scholarships()
        candidates, excluded = [], 0
        for sch in every:
            if not state.get("include_closed") and deadline_info(sch)["state"] == "closed":
                excluded += 1
                continue
            candidates.append(sch)
        note = f" ({excluded} closed scholarship(s) excluded)" if excluded else ""
        return {"scholarships": every, "candidates": candidates,
                "trace": [f"Scholarship Search Agent: {len(candidates)} candidate(s) from {len(every)} in the database{note}."]}
    except Exception as exc:
        return _fail("scholarship search", exc)


def eligibility_checker_agent(state: RecommendationState) -> dict:
    """Agent 3 - apply the deterministic eligibility rules to every candidate."""
    try:
        profile = state.get("profile")
        results = [{"scholarship": s, "result": check_eligibility(profile, s), "deadline": deadline_info(s)}
                   for s in state.get("candidates", [])]
        counts = {ELIGIBLE: 0, VERIFY: 0, NOT_ELIGIBLE: 0}
        for r in results:
            counts[r["result"]["status"]] += 1
        return {"results": results,
                "trace": [f"Eligibility Checker Agent: {counts[ELIGIBLE]} eligible, "
                          f"{counts[VERIFY]} need verification, {counts[NOT_ELIGIBLE]} not eligible."]}
    except Exception as exc:
        return _fail("eligibility check", exc)


def recommendation_agent(state: RecommendationState) -> dict:
    """Agent 4 - score and rank the scholarships the student could apply for."""
    try:
        profile = state.get("profile")
        ranked, not_eligible = [], []
        for r in state.get("results", []):
            item = {**r, "score": compute_score(profile, r["scholarship"], r["result"], r["deadline"]),
                    "explanation": basic_explanation(r["scholarship"], r["result"])}
            (not_eligible if r["result"]["status"] == NOT_ELIGIBLE else ranked).append(item)
        far = date.max.isoformat()
        ranked.sort(key=lambda i: (-i["score"], i["scholarship"].get("deadline") or far, i["scholarship"]["name"]))
        not_eligible.sort(key=lambda i: i["scholarship"]["name"].lower())
        return {"ranked": ranked, "not_eligible": not_eligible,
                "trace": [f"Recommendation Agent: ranked {len(ranked)} scholarship(s) by score."]}
    except Exception as exc:
        return _fail("recommendation", exc)


def _profile_summary(profile: dict) -> str:
    return (f"State: {profile.get('state')}; category: {profile.get('category')}; "
            f"education level: {profile.get('education_level')}; course: {profile.get('current_course')}; "
            f"annual family income: {fmt_inr(profile.get('annual_income'))}; "
            f"marks: {profile.get('marks_value')} ({profile.get('marks_type')}); "
            f"gender: {profile.get('gender') or 'not provided'}")


def _parse_json(text: str) -> Optional[dict]:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
                return data if isinstance(data, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def explanation_agent(state: RecommendationState) -> dict:
    """Agent 5 - write friendly explanations. Gemini rewrites facts; rules keep the decisions."""
    try:
        ranked = state.get("ranked", [])
        update: dict = {"status": "ok", "llm_used": False}
        if not (state.get("use_llm") and ranked and gemini_available()):
            reason = "disabled" if not state.get("use_llm") else "unavailable (no API key)"
            update["trace"] = [f"Explanation Agent: rule-based explanations used (Gemini {reason})."]
            return update

        top = ranked[:8]
        facts = []
        for item in top:
            sch, res = item["scholarship"], item["result"]
            facts.append({
                "id": str(sch["id"]), "scholarship": sch["name"], "decision": res["status"],
                "criteria_met": [c["message"] for c in res["checks"] if c["outcome"] == PASS],
                "needs_confirmation": [c["message"] for c in res["checks"] if c["outcome"] == CHECK],
                "deadline": item["deadline"]["label"],
                "data_status": sch.get("data_status"),
            })
        system = ("You write short, friendly scholarship match explanations for Indian students. "
                  "Use ONLY the facts provided. Never change the decision, never invent amounts, dates, "
                  "criteria or links. Address the student as 'you'. 2-3 sentences each. "
                  "Mention what to confirm when 'needs_confirmation' is not empty. "
                  "If data_status is 'Sample - Unverified', add that the details must be checked on the official site.")
        prompt = (f"Student profile: {_profile_summary(state['profile'])}\n\nScholarships (JSON):\n"
                  f"{json.dumps(facts, ensure_ascii=False)}\n\n"
                  "Return ONLY a JSON object that maps each scholarship id (string) to its explanation (string).")
        text, err = gemini_generate(prompt, system=system, json_mode=True)
        if err or not text:
            update["trace"] = [f"Explanation Agent: Gemini unavailable ({err}); rule-based explanations used."]
            return update
        data = _parse_json(text) or {}
        used = 0
        for item in ranked:
            new = data.get(str(item["scholarship"]["id"]))
            if isinstance(new, str) and new.strip():
                item["explanation"] = new.strip()
                used += 1
        update["ranked"] = ranked
        update["llm_used"] = used > 0
        update["trace"] = [f"Explanation Agent: Gemini wrote {used} explanation(s); decisions unchanged."]
        return update
    except Exception as exc:
        return _fail("explanation", exc)


# ---- terminal helper nodes for conditional edges ---------------------------
def incomplete_profile_node(state: RecommendationState) -> dict:
    return {"status": "incomplete_profile", "ranked": [], "not_eligible": []}


def no_scholarships_node(state: RecommendationState) -> dict:
    return {"status": "no_scholarships", "ranked": [], "not_eligible": [],
            "message": "There are no scholarships to search (all are closed or the database is empty). "
                       "Enable 'Include closed scholarships' or ask an admin to add scholarships.",
            "trace": ["Search routing: no candidates - workflow ended."]}


def no_match_node(state: RecommendationState) -> dict:
    """Nothing eligible - still return the not-eligible results with their reasons."""
    profile = state.get("profile")
    not_eligible = []
    for r in state.get("results", []):
        not_eligible.append({**r, "score": 0, "explanation": basic_explanation(r["scholarship"], r["result"])})
    not_eligible.sort(key=lambda i: i["scholarship"]["name"].lower())
    return {"status": "no_matches", "ranked": [], "not_eligible": not_eligible,
            "message": "No scholarship matches your current profile. The reasons are listed below; "
                       "update your profile if anything is out of date.",
            "trace": ["Eligibility routing: nothing eligible - ranking skipped."]}


# ---- routers ---------------------------------------------------------------
def route_after_profile(state: RecommendationState) -> str:
    if state.get("status") == "error":
        return "failed"
    return "incomplete" if state.get("blocking") else "search"


def route_after_search(state: RecommendationState) -> str:
    if state.get("status") == "error":
        return "failed"
    return "empty" if not state.get("candidates") else "eligibility"


def route_after_eligibility(state: RecommendationState) -> str:
    if state.get("status") == "error":
        return "failed"
    if any(r["result"]["status"] != NOT_ELIGIBLE for r in state.get("results", [])):
        return "recommend"
    return "no_match"


def route_after_recommendation(state: RecommendationState) -> str:
    return "failed" if state.get("status") == "error" else "explain"


def build_recommendation_graph():
    g = StateGraph(RecommendationState)
    g.add_node("profile_analysis", profile_analysis_agent)
    g.add_node("scholarship_search", scholarship_search_agent)
    g.add_node("eligibility_checker", eligibility_checker_agent)
    g.add_node("recommendation", recommendation_agent)
    g.add_node("explanation", explanation_agent)
    g.add_node("incomplete_profile", incomplete_profile_node)
    g.add_node("no_scholarships", no_scholarships_node)
    g.add_node("no_match", no_match_node)

    g.add_edge(START, "profile_analysis")
    g.add_conditional_edges("profile_analysis", route_after_profile,
                            {"search": "scholarship_search", "incomplete": "incomplete_profile", "failed": END})
    g.add_conditional_edges("scholarship_search", route_after_search,
                            {"eligibility": "eligibility_checker", "empty": "no_scholarships", "failed": END})
    g.add_conditional_edges("eligibility_checker", route_after_eligibility,
                            {"recommend": "recommendation", "no_match": "no_match", "failed": END})
    g.add_conditional_edges("recommendation", route_after_recommendation,
                            {"explain": "explanation", "failed": END})
    g.add_edge("explanation", END)
    g.add_edge("incomplete_profile", END)
    g.add_edge("no_scholarships", END)
    g.add_edge("no_match", END)
    return g.compile(checkpointer=MemorySaver())


@lru_cache(maxsize=1)
def get_recommendation_graph():
    return build_recommendation_graph()


def run_recommendation(user_id: int, include_closed: bool = False, use_llm: bool = True) -> dict:
    """Run the recommendation workflow for a student and return the final graph state."""
    config = {"configurable": {"thread_id": f"rec-{user_id}-{uuid.uuid4().hex[:8]}"}}
    try:
        out = get_recommendation_graph().invoke(
            {"user_id": user_id, "include_closed": include_closed, "use_llm": use_llm,
             "trace": [], "errors": []}, config)
        return dict(out)
    except Exception as exc:
        return {"status": "error", "message": "The recommendation workflow could not run. Please try again.",
                "errors": [str(exc)], "trace": [], "ranked": [], "not_eligible": []}


# =========================================================================== #
# CHATBOT WORKFLOW
# =========================================================================== #
class ChatState(TypedDict, total=False):
    user_id: int
    question: str
    profile: Optional[dict]
    context: str
    matched: list
    intents: list
    answer: str
    source: str            # gemini | database
    notice: str
    history: Annotated[list, operator.add]


STOP_WORDS = {
    "the", "a", "an", "is", "are", "am", "of", "for", "to", "and", "or", "in", "on", "at", "me", "my", "i",
    "what", "which", "who", "how", "do", "does", "can", "will", "this", "that", "it", "be", "with", "about",
    "scholarship", "scholarships", "scheme", "schemes", "tell", "please", "need", "want", "any", "there",
    "you", "your", "apply", "student", "students", "get", "have", "has", "should", "required", "eligibility",
    "eligible", "documents", "document", "deadline", "date", "last",
}
INTENT_WORDS = {
    "documents": ["document", "certificate", "papers", "checklist", "proof", "upload"],
    "eligibility": ["eligib", "criteria", "qualify", "qualification", "income limit", "minimum marks", "who can"],
    "deadline": ["deadline", "last date", "closing", "closes", "due date", "expire", "when"],
    "apply": ["apply", "application", "procedure", "process", "how to", "steps", "register"],
    "recommend": ["recommend", "suggest", "best", "for me", "which scholarship", "what scholarship",
                  "scholarships can i", "can i get", "eligible for"],
    "list": ["list", "all scholarships", "available", "show scholarships", "what scholarships", "which scholarships"],
}


def detect_intents(question: str) -> list:
    q = question.lower()
    return [name for name, words in INTENT_WORDS.items() if any(w in q for w in words)]


def _tokens(text: str) -> set:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP_WORDS and len(t) >= 2}


def match_scholarships(question: str, scholarships: list, limit: int = 3) -> list:
    """Keyword retrieval of the scholarships a question refers to."""
    q_tokens, q_lower = _tokens(question), question.lower()
    scored = []
    for sch in scholarships:
        name_tokens = _tokens(sch["name"])
        score = 3.0 * len(q_tokens & name_tokens)
        score += 1.0 * len(q_tokens & _tokens(sch["provider"]))
        score += 0.3 * len(q_tokens & _tokens(sch.get("description") or ""))
        if sch["name"].lower() in q_lower:
            score += 10
        if score > 0:
            scored.append((score, sch))
    scored.sort(key=lambda t: (-t[0], t[1]["name"]))
    if not scored:
        return []
    best = scored[0][0]
    return [s for sc, s in scored[:limit] if sc >= max(1.0, best * 0.5)]


def _facts(item: dict, with_student: bool) -> str:
    s, dl = item["scholarship"], item["deadline"]
    na = "Not specified in database"
    lines = [
        f"[ID {s['id']}] {s['name']}",
        f"Provider: {s['provider']}",
        f"Data status: {s.get('data_status')}" + (f" ({s['source_note']})" if s.get("source_note") else ""),
        f"Description: {s.get('description') or na}",
        f"Education levels: {s.get('education_levels') or 'Any'} | Course groups: {s.get('courses') or 'Any'}",
        f"Categories: {s.get('categories') or 'All'} | States: {s.get('states') or 'All'} | Gender: {s.get('gender') or 'Any'}",
        f"Minimum marks: {str(s['min_marks']) + '%' if s.get('min_marks') is not None else na}",
        f"Maximum family income: {fmt_inr(s['max_income']) if s.get('max_income') is not None else na}",
        f"Other conditions: {s.get('other_conditions') or 'None recorded'}",
        f"Benefits / amount: {s.get('amount_text') or na}",
        f"Application start: {fmt_date(s.get('start_date')) if s.get('start_date') else na}",
        f"Application deadline: {fmt_date(s.get('deadline')) if s.get('deadline') else na} ({dl['label']})",
        f"Required documents: {s.get('documents') or na}",
        f"Official URL: {s['official_url']}",
    ]
    if with_student:
        res = item["result"]
        detail = " ".join(c["message"] for c in res["checks"])
        lines.append(f"Student-specific eligibility result: {res['status']}. {detail}")
    return "\n".join(lines)


def retrieve_context_node(state: ChatState) -> dict:
    """Retrieve verified database facts relevant to the question."""
    question = (state.get("question") or "").strip()
    profile = db.get_profile(state["user_id"]) if state.get("user_id") else None
    scholarships = db.list_scholarships()
    intents = detect_intents(question)
    matched_sch = match_scholarships(question, scholarships)

    items = []
    for s in matched_sch:
        items.append({"scholarship": s, "result": check_eligibility(profile, s), "deadline": deadline_info(s)})

    extra_items = []
    if profile and ("recommend" in intents or "list" in intents) and not matched_sch:
        evaluated = [e for e in evaluate_all(profile, scholarships) if e["result"]["status"] != NOT_ELIGIBLE]
        evaluated.sort(key=lambda e: -e["score"])
        extra_items = evaluated[:5]

    blocks = []
    if profile:
        blocks.append("STUDENT PROFILE (from the app database): " + _profile_summary(profile))
    else:
        blocks.append("STUDENT PROFILE: not completed yet, so no personal eligibility results are available.")
    blocks.append(f"DATABASE COVERAGE: {len(scholarships)} scholarships: "
                  + "; ".join(s["name"] for s in scholarships[:30]))
    if items:
        blocks.append("RELEVANT SCHOLARSHIPS:\n\n" + "\n\n".join(_facts(i, bool(profile)) for i in items))
    if extra_items:
        blocks.append("TOP MATCHES FOR THIS STUDENT (rule-based, best first):\n\n"
                      + "\n\n".join(_facts(i, True) + f"\nScore: {i['score']}/100" for i in extra_items))
    if not items and not extra_items:
        blocks.append("No specific scholarship in the database matched the question.")

    return {"question": question, "profile": profile, "intents": intents,
            "matched": items + extra_items, "context": "\n\n".join(blocks)}


def route_after_retrieve(state: ChatState) -> str:
    return "empty" if not state.get("question") else "answer"


def empty_question_node(state: ChatState) -> dict:
    return {"answer": "Please type a question about scholarships, eligibility, documents or deadlines.",
            "source": "database"}


def _fallback_answer(state: ChatState) -> str:
    """Database-only answer used when Gemini is unavailable. Contains no invented content."""
    intents, items = state.get("intents", []), state.get("matched", [])
    profile = state.get("profile")
    all_names = [s["name"] for s in db.list_scholarships()]
    if not items:
        if profile is None and ("recommend" in intents or "list" in intents):
            return ("Complete your student profile so I can recommend scholarships. "
                    "Meanwhile, the database has: " + "; ".join(all_names[:15]) + ".")
        return ("I could not find a scholarship matching that in the database. "
                "Scholarships I know about: " + "; ".join(all_names[:15]) + ". "
                "Try naming one of them.")
    if all("score" in i for i in items):  # recommendation / list request: compact ranked list
        lines = ["Here are your best matches from the database (decided by fixed rules, best first):"]
        for i in items:
            s = i["scholarship"]
            lines.append(f"- **{s['name']}** - {i['result']['status']}, score {i['score']}/100. "
                         f"{i['deadline']['label']}. {s['official_url']}")
        lines.append("Ask about any of them to see criteria, documents or dates. "
                     "Sample entries are unverified - confirm on the official site.")
        return "\n".join(lines)
    out = []
    for item in items[:3]:
        s, dl, res = item["scholarship"], item["deadline"], item["result"]
        na = "not specified in the database"
        block = [f"### {s['name']}", f"*{s['provider']}*"]
        specific = [i for i in intents if i in ("documents", "eligibility", "deadline", "apply")]
        if not specific or "eligibility" in specific:
            crit = [
                f"Education levels: {s.get('education_levels') or 'any'}",
                f"Categories: {s.get('categories') or 'all'}; states: {s.get('states') or 'all'}",
                f"Minimum marks: {str(s['min_marks']) + '%' if s.get('min_marks') is not None else na}",
                f"Maximum family income: {fmt_inr(s['max_income']) if s.get('max_income') is not None else na}",
            ]
            if s.get("other_conditions"):
                crit.append(f"Other conditions: {s['other_conditions']}")
            block.append("**Eligibility criteria**\n" + "\n".join(f"- {c}" for c in crit))
            if profile:
                block.append(f"**For you:** {res['status']}. " + " ".join(c["message"] for c in res["checks"]))
        if not specific or "documents" in specific or "apply" in specific:
            docs = db.split_list(s.get("documents"), ";")
            block.append("**Required documents**\n" + ("\n".join(f"- {d}" for d in docs) if docs else "- Not specified in the database"))
        if not specific or "deadline" in specific:
            block.append(f"**Dates:** start {fmt_date(s.get('start_date')) if s.get('start_date') else na}; "
                         f"deadline {fmt_date(s.get('deadline')) if s.get('deadline') else na} ({dl['label']}).")
        if not specific or "apply" in specific:
            block.append("**How to apply:** apply on the official website below. In general, register on the portal, "
                         "fill in the form, upload the documents listed above and submit before the deadline. "
                         "Exact steps are not stored in the database - follow the official instructions.")
        block.append(f"**Official link:** {s['official_url']}")
        if s.get("data_status") != db.DATA_STATUS_VERIFIED:
            block.append("_Sample data - not verified. Confirm everything on the official site._")
        out.append("\n\n".join(block))
    return "\n\n---\n\n".join(out)


CHAT_SYSTEM = """You are the assistant inside Scholarship Finder AI, helping Indian students with scholarships.
Rules you must follow:
1. Use ONLY the facts in DATABASE CONTEXT below. Never invent scholarship names, amounts, deadlines, eligibility rules, documents or links.
2. If something is not in the context, say clearly that the database does not have it and point to the scholarship's official URL.
3. Eligibility verdicts for this student come from the 'Student-specific eligibility result' lines. Do not override them.
4. If a scholarship's data status is 'Sample - Unverified', remind the student to confirm details on the official website.
5. For application procedures you may add only brief, general guidance (register on the official portal, fill the form, upload the listed documents, submit before the deadline) and label it as general.
6. If the question is not about scholarships or education funding, politely say you can only help with scholarships.
7. Be concise, friendly and use simple Markdown."""


def chatbot_agent_node(state: ChatState) -> dict:
    """Agent 6 - answer from verified database context; Gemini phrases it, rules/DB supply the facts."""
    question = state["question"]
    history = state.get("history", [])[-8:]
    answer, source, notice = None, "database", ""
    if gemini_available():
        convo = "\n".join(f"{'Student' if h['role'] == 'user' else 'Assistant'}: {h['content']}" for h in history)
        prompt = (f"DATABASE CONTEXT:\n{state.get('context', '')}\n\n"
                  f"CONVERSATION SO FAR:\n{convo or '(none)'}\n\nStudent question: {question}")
        answer, err = gemini_generate(prompt, system=CHAT_SYSTEM, temperature=0.2)
        if answer:
            source = "gemini"
        else:
            notice = f"Gemini is unavailable right now ({err}) - showing the answer from the database instead."
    else:
        notice = "Gemini is not configured (add GEMINI_API_KEY to .env) - showing answers straight from the database."
    if not answer:
        answer = _fallback_answer(state)
    return {"answer": answer, "source": source, "notice": notice,
            "history": [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]}


def build_chatbot_graph():
    g = StateGraph(ChatState)
    g.add_node("retrieve_context", retrieve_context_node)
    g.add_node("chatbot_agent", chatbot_agent_node)
    g.add_node("empty_question", empty_question_node)
    g.add_edge(START, "retrieve_context")
    g.add_conditional_edges("retrieve_context", route_after_retrieve,
                            {"answer": "chatbot_agent", "empty": "empty_question"})
    g.add_edge("chatbot_agent", END)
    g.add_edge("empty_question", END)
    return g.compile(checkpointer=MemorySaver())


@lru_cache(maxsize=1)
def get_chatbot_graph():
    return build_chatbot_graph()
