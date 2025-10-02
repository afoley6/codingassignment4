# pipeline_standings.py
import openai
from openai import OpenAI
import os
import json
import re
import hashlib
from datetime import datetime, timezone

import requests
import pandas as pd
import bs4
from supabase import create_client, Client

# -----------------------------
# Config (matches your style)
# -----------------------------
scrape_url = "https://www.espn.com/racing/standings"
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Your given OpenAI settings (keep secrets out of code in real use)
endpoint = "https://cdong1--azure-proxy-web-app.modal.run"
api_key = "supersecretkey"
deployment_name = "gpt-4o"

# Supabase (use env vars in practice)
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://qerahbmrfawadyzglzuv.supabase.co")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InFlcmFoYm1yZmF3YWR5emdsenV2Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3NTYzMDU1MTEsImV4cCI6MjA3MTg4MTUxMX0.SeFSDHOuKN07FtWURS8HTck6n7gclEnf1qipaWdIm5k")
SUPABASE_TABLE = os.getenv("SUPABASE_TABLE", "nascar_cup_standings")

# JSON schema we want back from the LLM
SCHEMA_KEYS = [
    "id", "rank", "driver", "team", "points", "wins", "top5s", "top10s",
    "title", "summary", "source_url", "extracted_at"
]

# Columns that actually exist in the table
TABLE_COLUMNS = SCHEMA_KEYS + ["updated_at"]

SYSTEM_PROMPT = """You are a careful data extraction agent.
Return STRICT JSON ONLY: a JSON ARRAY of objects with EXACTLY these keys and NO others:
id, rank, driver, team, points, wins, top5s, top10s, title, summary, source_url, extracted_at

Rules:
- Output ONLY valid JSON (no markdown/prose/comments).
- If a field is unknown, use "" (empty string).
- One object per driver row in the standings.
- 'id' must be a slug like rank-driver (lowercase, spaces→dashes).
"""

# at top of file
from pathlib import Path

DATA_DIR = Path("data")
RAW_BLOB = DATA_DIR / "raw_blob.txt"

def scrape_blob(url: str) -> tuple[str, str]:
    response = requests.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    soup = bs4.BeautifulSoup(response.text, "lxml")
    main = soup.find("main") or soup
    text = " ".join(main.get_text(separator=" ", strip=True).split())
    extracted_at = datetime.now(timezone.utc).isoformat()

    # NEW: save to disk
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RAW_BLOB.write_text(
        f"[SOURCE_URL]: {url}\n[EXTRACTED_AT]: {extracted_at}\n\n{text}",
        encoding="utf-8"
    )

    return extracted_at, text

def call_llm(client: OpenAI, source_url: str, extracted_at: str, page_text: str) -> list[dict]:
    user_prompt = f"""[SOURCE_URL]: {source_url}
[EXTRACTED_AT]: {extracted_at}

[PAGE_TEXT]:
{page_text}"""

    resp = client.chat.completions.create(
        model=deployment_name,
        temperature=0,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt}
        ]
    )
    raw = (resp.choices[0].message.content or "").strip()

    # --- strip code fences if the model returned ```json ... ``` ---
    if raw.startswith("```"):
        # remove the opening fence (``` or ```json)
        first_newline = raw.find("\n")
        if first_newline != -1 and raw[:first_newline].lower().startswith("```"):
            raw = raw[first_newline+1:]
        # remove trailing ```
        if raw.endswith("```"):
            raw = raw[:-3]
        raw = raw.strip()

    # sanity check
    if not raw or (not raw.startswith("[") and not raw.startswith("{")):
        raise ValueError(f"Model did not return JSON. First 300 chars:\n{raw[:300]}")

    # parse
    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError("Expected a JSON array from the model.")

    # enforce *only* the schema keys
    cleaned = []
    for row in data:
        cleaned.append({k: (row.get(k, "") if row.get(k) is not None else "") for k in SCHEMA_KEYS})
    return cleaned

def to_dataframe(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)

    CANON = {
    "top5": "top5s",
    "top10": "top10s",
    "Top 5s": "top5s",
    "Top 10s": "top10s",
    "poles": None,   # explicitly DROP 'poles'
    }
    extra_cols = [c for c in df.columns if c not in SCHEMA_KEYS]
    for col in extra_cols:
        new = CANON.get(col, None)
        if new is None:
        # drop unknown column entirely
            df.drop(columns=[col], inplace=True)
        else:
        # move data into canonical column if it's missing
            if new in df and df[new].astype(str).str.len().gt(0).any():
            # prefer existing canonical data; drop the duplicate
                df.drop(columns=[col], inplace=True)
            else:
                df[new] = df[col].astype(str)
                df.drop(columns=[col], inplace=True)

    def fallback_id(r):
        base = f"{r.get('rank','')}-{r.get('driver','')}"
        slug = re.sub(r"[^a-z0-9\-]+", "", base.lower().replace(" ", "-"))
        if not slug:
            slug = hashlib.sha1(json.dumps(r, sort_keys=True).encode()).hexdigest()[:16]
        return slug

    # ensure all expected cols exist
    for col in SCHEMA_KEYS:
        if col not in df:
            df[col] = ""
        df[col] = df[col].fillna("").astype(str)

    # ensure id
    if df["id"].eq("").any():
        df.loc[df["id"].eq(""), "id"] = df[df["id"].eq("")].apply(fallback_id, axis=1)

    from datetime import datetime, timezone
    df["updated_at"] = datetime.now(timezone.utc).isoformat()
    return df

def upsert_supabase(df: pd.DataFrame):
    # keep only known table columns
    df = df[[c for c in df.columns if c in TABLE_COLUMNS]]

    supabase = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)
    allowed = set(TABLE_COLUMNS)
    records = [{k: v for k, v in r.items() if k in allowed} for r in df.to_dict(orient="records")]

    # extra safety: remove common stray fields explicitly
    for r in records:
        r.pop("poles", None)
        r.pop("top5", None)
        r.pop("top10", None)

    # debug once (comment out after it works)
    payload_keys = sorted({k for r in records for k in r.keys()})
    print("payload keys going to Supabase:", payload_keys)

    res = supabase.table(SUPABASE_TABLE).upsert(records, on_conflict="id").execute()
    if getattr(res, "error", None):
        raise RuntimeError(res.error)

def main():
    # 1) scrape
    extracted_at, blob = scrape_blob(scrape_url)

    # 2) openai client (your exact setup)
    client = OpenAI(base_url=endpoint, api_key=api_key)

    # 3) LLM → JSON
    rows = call_llm(client, scrape_url, extracted_at, blob)

    # 4) JSON → DataFrame
    df = to_dataframe(rows)
    print("Preview:")
    print(df.head())

    # 5) Upsert → Supabase
    upsert_supabase(df)
    print(f"Inserted/updated {len(df)} rows into {SUPABASE_TABLE}.")

if __name__ == "__main__":
    main()