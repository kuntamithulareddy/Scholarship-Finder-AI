"""
chatbot.py - Conversational scholarship assistant (Streamlit page + LangGraph runner).

The workflow itself (retrieve_context -> chatbot_agent) is defined in agents.py.
Conversation history is kept per chat thread by the LangGraph MemorySaver
checkpointer and mirrored in st.session_state for display.
"""
import uuid

import streamlit as st

import database as db
from agents import gemini_available, get_chatbot_graph

MAX_QUESTION_CHARS = 800

SUGGESTIONS = [
    "Which scholarships am I eligible for?",
    "What documents do I need for the Post Matric Scholarship for SC Students?",
    "What is the income limit for the AICTE Pragati scholarship?",
    "Tell me about Telangana ePASS scholarships",
]


def ask(user_id: int, question: str, thread_id: str) -> dict:
    """Send one question through the chatbot graph. Never raises."""
    question = (question or "").strip()[:MAX_QUESTION_CHARS]
    config = {"configurable": {"thread_id": thread_id}}
    try:
        out = get_chatbot_graph().invoke({"user_id": user_id, "question": question}, config)
        return {"answer": out.get("answer", ""), "source": out.get("source", "database"),
                "notice": out.get("notice", "")}
    except Exception as exc:
        return {"answer": "Sorry, I could not process that question. Please try again.",
                "source": "error", "notice": f"Internal error: {exc}"}


def _reset_chat(user_id: int) -> None:
    st.session_state["chat_thread"] = f"chat-{user_id}-{uuid.uuid4().hex[:8]}"
    st.session_state["chat_messages"] = []


def render_chatbot_page(user: dict) -> None:
    st.markdown("## AI Scholarship Chatbot")
    st.caption("Ask about eligibility, documents, deadlines or how to apply. Answers use the scholarship database "
               "and say so when something is not known.")
    if "chat_thread" not in st.session_state or st.session_state.get("chat_user") != user["id"]:
        _reset_chat(user["id"])
        st.session_state["chat_user"] = user["id"]

    top = st.columns([4, 1])
    if gemini_available():
        top[0].caption("Gemini is connected. Facts always come from the database.")
    else:
        top[0].caption("Gemini is not configured, so answers come straight from the database. "
                       "Add GEMINI_API_KEY to your .env file for conversational answers.")
    if top[1].button("New chat", icon=":material/refresh:", width="stretch"):
        _reset_chat(user["id"])
        st.rerun()

    if not db.get_profile(user["id"]):
        st.info("Complete your profile to get personal eligibility answers and recommendations.")

    messages = st.session_state["chat_messages"]
    if not messages:
        st.markdown("**Try asking:**")
        cols = st.columns(2)
        for i, text in enumerate(SUGGESTIONS):
            if cols[i % 2].button(text, key=f"sugg_{i}", width="stretch"):
                st.session_state["chat_pending"] = text
                st.rerun()

    for m in messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("notice"):
                st.caption(m["notice"])

    typed = st.chat_input("Ask a scholarship question", max_chars=MAX_QUESTION_CHARS)
    question = typed or st.session_state.pop("chat_pending", None)
    if question:
        messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            with st.spinner("Checking the scholarship database..."):
                reply = ask(user["id"], question, st.session_state["chat_thread"])
            st.markdown(reply["answer"])
            if reply["notice"]:
                st.caption(reply["notice"])
        messages.append({"role": "assistant", "content": reply["answer"], "notice": reply["notice"]})
