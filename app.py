"""
Streamlit frontend for the Expense Tracker.
Talks to the FastAPI backend over HTTP - it never touches the database or
OpenAI directly (that's the whole point of the split: frontend never sees
your API key).

Run with:
    streamlit run app.py
Make sure the backend is already running first:
    uvicorn main:app --reload
"""
import streamlit as st
import requests
import pandas as pd
import matplotlib.pyplot as plt

BACKEND_URL = "http://127.0.0.1:8000"

st.set_page_config(page_title="Expense Tracker", layout="wide")
st.title("💸 Natural Language Expense Tracker")

tab_add, tab_history, tab_charts = st.tabs(["Add Expense", "History", "Charts"])

# ============ TAB 1: Add Expense ============
with tab_add:
    st.subheader("Type an expense")

    # Frontend guardrail: limit input length client-side too, not just backend
    text_input = st.text_area(
        "e.g. 'spent 450 on lunch with friends today'",
        max_chars=500,
        key="text_input"
    )

    if st.button("Parse & Save", key="text_submit"):
        if not text_input.strip():
            st.warning("Please type something first.")
        else:
            with st.spinner("Parsing your expense..."):
                try:
                    response = requests.post(
                        f"{BACKEND_URL}/expenses/text",
                        json={"text": text_input},
                        timeout=30
                    )
                    if response.status_code == 200:
                        result = response.json()
                        st.success(f"Saved! (id {result['id']})")
                        st.json(result["entry"])
                    else:
                        # Guardrail rejection or parsing failure from the backend
                        st.error(f"Could not save: {response.json().get('detail', 'unknown error')}")
                except requests.exceptions.ConnectionError:
                    st.error("Can't reach the backend. Is `uvicorn main:app --reload` running?")
                except requests.exceptions.Timeout:
                    st.error("Request timed out. Try again.")

    st.divider()
    st.subheader("Or speak an expense")

    audio_file = st.file_uploader("Upload a voice recording (.mp3, .wav, .m4a)", type=["mp3", "wav", "m4a"])

    if audio_file is not None:
        if st.button("Transcribe & Save", key="voice_submit"):
            with st.spinner("Transcribing and parsing..."):
                try:
                    files = {"audio": (audio_file.name, audio_file.getvalue())}
                    response = requests.post(f"{BACKEND_URL}/expenses/voice", files=files, timeout=60)
                    if response.status_code == 200:
                        result = response.json()
                        st.info(f"Heard: \"{result['transcribed_text']}\"")
                        st.success(f"Saved! (id {result['id']})")
                        st.json(result["entry"])
                    else:
                        st.error(f"Could not save: {response.json().get('detail', 'unknown error')}")
                except requests.exceptions.ConnectionError:
                    st.error("Can't reach the backend. Is `uvicorn main:app --reload` running?")

# ============ TAB 2: History ============
with tab_history:
    st.subheader("Recent expenses")
    limit = st.slider("How many to show", min_value=10, max_value=500, value=50)

    try:
        response = requests.get(f"{BACKEND_URL}/expenses", params={"limit": limit}, timeout=10)
        if response.status_code == 200:
            rows = response.json()
            if rows:
                df = pd.DataFrame(rows)
                st.dataframe(df, use_container_width=True)
            else:
                st.info("No expenses saved yet - add one in the first tab.")
        else:
            st.error("Failed to load expenses.")
    except requests.exceptions.ConnectionError:
        st.error("Can't reach the backend. Is `uvicorn main:app --reload` running?")

# ============ TAB 3: Charts ============
with tab_charts:
    st.subheader("Spending breakdown")

    try:
        response = requests.get(f"{BACKEND_URL}/expenses/summary", timeout=10)
        if response.status_code == 200:
            summary = response.json()

            col1, col2 = st.columns(2)

            with col1:
                st.markdown("**By category**")
                if summary["by_category"]:
                    cat_df = pd.DataFrame(summary["by_category"])
                    fig, ax = plt.subplots()
                    ax.pie(cat_df["total"], labels=cat_df["category"], autopct="%1.1f%%")
                    st.pyplot(fig)
                else:
                    st.info("No data yet.")

            with col2:
                st.markdown("**By month**")
                if summary["by_month"]:
                    month_df = pd.DataFrame(summary["by_month"])
                    fig2, ax2 = plt.subplots()
                    ax2.bar(month_df["month"], month_df["total"])
                    plt.xticks(rotation=45)
                    st.pyplot(fig2)
                else:
                    st.info("No data yet.")

            st.markdown("**Daily trend**")
            if summary["by_day"]:
                day_df = pd.DataFrame(summary["by_day"])
                day_df["date"] = pd.to_datetime(day_df["date"])
                fig3, ax3 = plt.subplots(figsize=(10, 4))
                ax3.plot(day_df["date"], day_df["total"], marker="o")
                plt.xticks(rotation=45)
                st.pyplot(fig3)
            else:
                st.info("No data yet.")
        else:
            st.error("Failed to load summary.")
    except requests.exceptions.ConnectionError:
        st.error("Can't reach the backend. Is `uvicorn main:app --reload` running?")
