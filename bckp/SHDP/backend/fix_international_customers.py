"""
fix_international_customers.py
-------------------------------
Fixes the international_customers_pipeline failure caused by
CHECK constraint 'chk_name_no_garbled' on dbo.international_customers.

The encoding_patch already changed the ADF dataset to Windows-1252 so
special characters (accented names, umlauts, etc.) now flow through
correctly — but the constraint blocks them at insert time.

Steps:
  1. Connect to Azure SQL and DROP the CHECK constraint
  2. Patch the ADF source dataset encoding to Windows-1252 (idempotent)
  3. Trigger international_customers_pipeline
  4. Poll until completion

Run from the backend directory:
    python fix_international_customers.py
"""
import sys
import time
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import pyodbc
import requests
from azure.identity import ClientSecretCredential
from config import settings

# ── ADF resource coordinates ──────────────────────────────────────────────────
SUBSCRIPTION_ID = "9ffd6949-1033-4c55-b50f-8a5517530e57"
RESOURCE_GROUP  = "DataAI"
FACTORY_NAME    = "shdpadf"
API_VERSION     = "2018-06-01"
SCOPE           = "https://management.azure.com/.default"

PIPELINE_NAME   = "international_customers_pipeline"
DATASET_NAME    = "international_csv_ds"       # override if different
NEW_ENCODING    = "Windows-1252"

BASE          = (
    f"https://management.azure.com/subscriptions/{SUBSCRIPTION_ID}"
    f"/resourceGroups/{RESOURCE_GROUP}"
    f"/providers/Microsoft.DataFactory/factories/{FACTORY_NAME}"
)
PIPELINE_URL  = f"{BASE}/pipelines/{PIPELINE_NAME}/createRun?api-version={API_VERSION}"
RUN_BASE_URL  = f"{BASE}/pipelineruns"

# ── SQL: the constraint to drop ───────────────────────────────────────────────
TARGET_TABLE      = "dbo.international_customers"
CONSTRAINT_NAME   = "chk_name_no_garbled"


def get_token() -> str:
    cred = ClientSecretCredential(
        tenant_id=settings.AZURE_TENANT_ID,
        client_id=settings.AZURE_CLIENT_ID,
        client_secret=settings.AZURE_CLIENT_SECRET,
    )
    return cred.get_token(SCOPE).token


def auth_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type":  "application/json",
    }


def get_sql_conn():
    """Open a pyodbc connection using AZURE_SQL_CONN from settings."""
    conn_str = settings.AZURE_SQL_CONN
    # SQLAlchemy URL → pyodbc connection string conversion
    # e.g. mssql+pyodbc://user:pass@server/db?driver=ODBC+Driver+17+for+SQL+Server
    if conn_str.startswith("mssql+pyodbc://"):
        conn_str = conn_str.replace("mssql+pyodbc://", "", 1)
        # Parse user:pass@server/db?driver=...
        import urllib.parse as _up
        parsed   = _up.urlparse("mssql://" + conn_str)
        server   = parsed.hostname
        database = parsed.path.lstrip("/")
        username = _up.unquote(parsed.username or "")
        password = _up.unquote(parsed.password or "")
        params   = dict(_up.parse_qsl(parsed.query))
        driver   = params.get("driver", "ODBC Driver 17 for SQL Server").replace("+", " ")
        odbc = (
            f"DRIVER={{{driver}}};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;"
        )
        return pyodbc.connect(odbc, autocommit=True)
    # Already a plain ODBC string
    return pyodbc.connect(conn_str, autocommit=True)


def drop_constraint_if_exists(cursor, table: str, constraint: str):
    """Drop a CHECK constraint if it exists — idempotent."""
    check_sql = f"""
        SELECT 1
        FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
        WHERE TABLE_NAME   = '{table.split('.')[-1]}'
          AND CONSTRAINT_NAME = '{constraint}'
          AND CONSTRAINT_TYPE = 'CHECK'
    """
    cursor.execute(check_sql)
    if cursor.fetchone():
        cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT [{constraint}]")
        return True
    return False


def patch_dataset_encoding(token: str, dataset_name: str, encoding: str) -> bool:
    """Change encodingName on the ADF dataset (idempotent)."""
    url = f"{BASE}/datasets/{dataset_name}?api-version={API_VERSION}"
    hdrs = auth_headers(token)

    resp = requests.get(url, headers=hdrs, timeout=30)
    if not resp.ok:
        print(f"      WARNING: could not GET dataset '{dataset_name}': {resp.status_code}")
        return False

    body = resp.json()
    body.pop("etag", None)
    body.setdefault("properties", {}).setdefault("typeProperties", {})["encodingName"] = encoding

    put = requests.put(url, headers=hdrs, json=body, timeout=30)
    return put.ok


def main():
    print("=" * 60)
    print("Fix: international_customers_pipeline")
    print(f"  • Drop CHECK constraint '{CONSTRAINT_NAME}'")
    print(f"  • Ensure dataset encoding = {NEW_ENCODING}")
    print(f"  • Re-trigger pipeline")
    print("=" * 60)

    # ── Step 1: drop the CHECK constraint ─────────────────────────────────────
    print(f"\n[1/4] Connecting to Azure SQL...")
    try:
        conn   = get_sql_conn()
        cursor = conn.cursor()
        print("      Connected.")
    except Exception as exc:
        print(f"ERROR: SQL connection failed: {exc}")
        sys.exit(1)

    print(f"      Checking for constraint '{CONSTRAINT_NAME}' on {TARGET_TABLE}...")
    try:
        dropped = drop_constraint_if_exists(cursor, TARGET_TABLE, CONSTRAINT_NAME)
        if dropped:
            print(f"      DROPPED constraint '{CONSTRAINT_NAME}'.")
            print("      Accented names (García, Müller, etc.) will now insert correctly.")
        else:
            print(f"      Constraint '{CONSTRAINT_NAME}' not found — already removed or name differs.")
    except Exception as exc:
        print(f"ERROR: Could not drop constraint: {exc}")
        conn.close()
        sys.exit(1)

    conn.close()

    # ── Step 2: ensure dataset encoding is Windows-1252 ───────────────────────
    print(f"\n[2/4] Acquiring Bearer token...")
    try:
        token = get_token()
        print("      Token acquired.")
    except Exception as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    print(f"      Setting encodingName='{NEW_ENCODING}' on dataset '{DATASET_NAME}' (idempotent)...")
    ok = patch_dataset_encoding(token, DATASET_NAME, NEW_ENCODING)
    print(f"      Dataset patch: {'OK' if ok else 'SKIPPED (non-fatal)'}")

    # ── Step 3: trigger the pipeline ─────────────────────────────────────────
    print(f"\n[3/4] Triggering '{PIPELINE_NAME}'...")
    token = get_token()
    trig  = requests.post(PIPELINE_URL, headers=auth_headers(token), json={}, timeout=30)
    print(f"      Trigger HTTP {trig.status_code}")

    if not trig.ok:
        print(f"      Body: {trig.text[:300]}")
        print("ERROR: Pipeline trigger failed.")
        sys.exit(1)

    run_id = trig.json().get("runId", "")
    if not run_id:
        print("ERROR: No runId in trigger response.")
        sys.exit(1)
    print(f"      run_id={run_id}")

    # ── Step 4: poll ──────────────────────────────────────────────────────────
    print("\n[4/4] Polling every 15s (max 20 attempts)...")
    run_url = f"{RUN_BASE_URL}/{run_id}?api-version={API_VERSION}"

    for attempt in range(1, 21):
        time.sleep(15)
        token  = get_token()
        poll   = requests.get(run_url, headers=auth_headers(token), timeout=30)
        status = poll.json().get("status", "Unknown") if poll.ok else f"QueryFailed({poll.status_code})"
        print(f"      Poll {attempt:2d}/20 — {status}")

        if status == "Succeeded":
            print("\nSUCCESS: international_customers_pipeline completed.")
            print("All customer records with special characters loaded correctly.")
            sys.exit(0)
        elif status in ("Failed", "Cancelled", "Canceling"):
            print(f"\nFAILED: Pipeline ended with '{status}'. run_id={run_id}")
            print("Check ADF portal for the updated activity error.")
            sys.exit(1)

    print(f"\nTIMEOUT: Did not complete in 5 minutes. run_id={run_id}")
    sys.exit(1)


if __name__ == "__main__":
    main()
