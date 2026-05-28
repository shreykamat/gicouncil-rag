import os
import requests
import streamlit as st

API_BASE = os.environ.get("API_BASE_URL", "http://api:8000/api/v1")

st.set_page_config(
    page_title="GI Council RAG",
    page_icon="📊",
    layout="wide",
)

# ------------------------------------------------------------------
# Session state init
# ------------------------------------------------------------------
if "messages" not in st.session_state:
    st.session_state.messages = []
if "is_thinking" not in st.session_state:
    st.session_state.is_thinking = False

# ------------------------------------------------------------------
# Sidebar
# ------------------------------------------------------------------
with st.sidebar:
    st.title("📊 GI Council RAG")
    st.caption("Ask questions about Indian general insurance data")

    st.divider()
    st.subheader("Data sources")
    st.markdown(
        """
        **Yearbooks** (semantic search)
        - 2019-20 · 2020-21 · 2021-22
        - 2022-23 · 2023-24

        **Monthly reports** (structured DB)
        - Oct 2025 · Nov 2025 · Dec 2025
        - Jan 2026 · Feb 2026
        """
    )

    st.divider()
    st.subheader("Example questions")
    examples = [
        "What was HDFC Ergo's motor premium in January 2026?",
        "Which insurer had the highest health premium growth in FY 2025-26?",
        "Explain the trend in insurance penetration in India.",
        "Compare Star Health vs Niva Bupa grand total premium for Feb 2026.",
        "What does the yearbook say about crop insurance challenges?",
    ]
    for ex in examples:
        if st.button(ex, use_container_width=True, key=ex, disabled=st.session_state.is_thinking):
            st.session_state.pending_question = ex

    st.divider()

    # Ingestion status
    if st.button("🔄 Check ingestion status", use_container_width=True, disabled=st.session_state.is_thinking):
        try:
            r = requests.get(f"{API_BASE}/ingestion/status", timeout=5)
            status = r.json()
            yb = status.get("yearbooks", [])
            pm = status.get("premium_months", [])
            st.success(f"{len(yb)} yearbooks · {len(pm)} monthly reports loaded")
        except Exception as e:
            st.error(f"API unreachable: {e}")

# ------------------------------------------------------------------
# Main chat area
# ------------------------------------------------------------------
st.header("Ask about GI Council data")

# Render chat history from session state
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("citations"):
            with st.expander(f"📎 {len(msg['citations'])} source(s)", expanded=False):
                for c in msg["citations"]:
                    icon = "📖" if c["source_type"] == "yearbook" else "🗄️"
                    st.markdown(f"{icon} **{c['reference']}**")
                    if c.get("snippet"):
                        st.caption(c["snippet"])
        if msg.get("tools"):
            st.caption(f"Tools used: {', '.join(msg['tools'])}")

# ------------------------------------------------------------------
# Process a question that is in flight
# ------------------------------------------------------------------
if st.session_state.is_thinking and "processing" in st.session_state:
    question = st.session_state.processing

    with st.chat_message("assistant"):
        with st.spinner("Thinking…"):
            try:
                resp = requests.post(
                    f"{API_BASE}/query",
                    json={"question": question},
                    timeout=120,
                )
                resp.raise_for_status()
                data = resp.json()

                answer = data["answer"]
                citations = data.get("citations", [])
                tools = data.get("tool_calls_made", [])

                st.markdown(answer)

                if citations:
                    with st.expander(f"📎 {len(citations)} source(s)", expanded=False):
                        for c in citations:
                            icon = "📖" if c["source_type"] == "yearbook" else "🗄️"
                            st.markdown(f"{icon} **{c['reference']}**")
                            if c.get("snippet"):
                                st.caption(c["snippet"])

                if tools:
                    st.caption(f"Tools used: {', '.join(tools)}")

                st.session_state.messages.append({
                    "role": "assistant",
                    "content": answer,
                    "citations": citations,
                    "tools": tools,
                })

            except requests.exceptions.Timeout:
                err = "Request timed out. The query may be complex — please try again."
                st.error(err)
                st.session_state.messages.append({"role": "assistant", "content": err})
            except requests.exceptions.HTTPError as e:
                try:
                    detail = e.response.json().get("detail", str(e))
                except Exception:
                    detail = str(e)
                st.error(detail)
                st.session_state.messages.append({"role": "assistant", "content": detail})
            except Exception as e:
                err = f"Error: {e}"
                st.error(err)
                st.session_state.messages.append({"role": "assistant", "content": err})
            finally:
                st.session_state.is_thinking = False
                st.session_state.pop("processing", None)

    # Re-enable the UI after processing
    st.rerun()

# ------------------------------------------------------------------
# Chat input — always visible, disabled while thinking
# ------------------------------------------------------------------
user_input = st.chat_input(
    "Ask a question about Indian general insurance…",
    disabled=st.session_state.is_thinking,
)

# Pick up question from sidebar button OR chat input
new_question = None
if "pending_question" in st.session_state:
    new_question = st.session_state.pop("pending_question")
elif user_input:
    new_question = user_input

if new_question:
    # Add user message to chat immediately
    st.session_state.messages.append({"role": "user", "content": new_question})
    # Store and trigger thinking mode
    st.session_state.processing = new_question
    st.session_state.is_thinking = True
    st.rerun()

# ------------------------------------------------------------------
# Clear chat
# ------------------------------------------------------------------
if st.session_state.messages and not st.session_state.is_thinking:
    if st.button("🗑️ Clear chat", key="clear"):
        st.session_state.messages = []
        st.rerun()
