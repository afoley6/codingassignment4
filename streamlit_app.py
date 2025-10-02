import os
import pandas as pd
import streamlit as st
from supabase import create_client, Client

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")
SUPABASE_TABLE = os.getenv("SUPABASE_TABLE", "nascar_cup_standings")

st.set_page_config(page_title="NASCAR Cup Standings", layout="wide")
st.title("🏁 NASCAR Cup Standings")

@st.cache_data(ttl=60)
def fetch():
    sb: Client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)
    res = sb.table(SUPABASE_TABLE).select("*").order("updated_at", desc=True).limit(500).execute()
    return pd.DataFrame(res.data or [])

df = fetch()

if df.empty:
    st.info("No data yet. Run standings.py to load Supabase.")
else:
    # coerce numerics for charts
    for c in ["points", "wins", "top5s", "top10s", "rank"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    st.subheader("Latest Records")
    cols = [c for c in ["rank","driver","team","points","wins","top5s","top10s","extracted_at","updated_at"] if c in df.columns]
    st.dataframe(df[cols], use_container_width=True, height=480)

    st.subheader("Points (Top 15)")
    top_points = df.sort_values("points", ascending=False).head(15).set_index("driver")["points"]
    st.bar_chart(top_points)

    st.subheader("Wins (Top 15)")
    top_wins = df.sort_values("wins", ascending=False).head(15).set_index("driver")["wins"]
    st.bar_chart(top_wins)

    st.caption("Data source scraped -> structured by LLM -> stored in Supabase.")