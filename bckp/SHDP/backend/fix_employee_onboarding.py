"""
fix_employee_onboarding.py
--------------------------
Fixes the employee_onboarding_df dataflow and runs the pipeline.

Handles two problems in sequence:
  1. Corrupted DSL — replaces scriptLines with the corrected script
  2. PRIMARY KEY violation on re-runs — adds truncate:true to the sink
     so dbo.employee_onboarding is cleared before each insert

Run from the backend directory:
    python fix_employee_onboarding.py
"""
import sys
import time
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import requests
from azure.identity import ClientSecretCredential
from config import settings

# ── Resource coordinates ──────────────────────────────────────────────────────
SUBSCRIPTION_ID = "9ffd6949-1033-4c55-b50f-8a5517530e57"
RESOURCE_GROUP  = "DataAI"
FACTORY_NAME    = "shdpadf"
API_VERSION     = "2018-06-01"
SCOPE           = "https://management.azure.com/.default"

DATAFLOW_NAME  = "employee_onboarding_df"
PIPELINE_NAME  = "employee_onboarding_pipeline"

BASE          = (
    f"https://management.azure.com/subscriptions/{SUBSCRIPTION_ID}"
    f"/resourceGroups/{RESOURCE_GROUP}"
    f"/providers/Microsoft.DataFactory/factories/{FACTORY_NAME}"
)
DATAFLOW_URL  = f"{BASE}/dataflows/{DATAFLOW_NAME}?api-version={API_VERSION}"
PIPELINE_URL  = f"{BASE}/pipelines/{PIPELINE_NAME}/createRun?api-version={API_VERSION}"
RUN_BASE_URL  = f"{BASE}/pipelineruns"

# ── Corrected scriptLines — includes truncate:true to clear table before insert ─
SCRIPT_LINES = [
    "source(output(",
    "          emp_id as string,",
    "          emp_name as string,",
    "          department as string,",
    "          joining_date as string,",
    "          probation_end as string",
    "     ),",
    "     allowSchemaDrift: true,",
    "     validateSchema: false,",
    "     ignoreNoFilesFound: false) ~> source1",
    "source1 derive(",
    "     joining_date = toDate(trim(joining_date), 'MM/dd/yyyy'),",
    "     probation_end = toDate(trim(probation_end), 'MM/dd/yyyy')",
    ") ~> dateConversion",
    "dateConversion sink(allowSchemaDrift: true,",
    "     validateSchema: false,",
    "     input(",
    "          emp_id as string,",
    "          emp_name as string,",
    "          department as string,",
    "          joining_date as date,",
    "          probation_end as date",
    "     ),",
    "     deletable:false,",
    "     insertable:true,",
    "     updateable:false,",
    "     upsertable:false,",
    "     truncate:true,",
    "     format: 'table',",
    "     skipDuplicateMapInputs: true,",
    "     skipDuplicateMapOutputs: true,",
    "     errorHandlingOption: 'stopOnFirstError',",
    "     mapColumn(",
    "          emp_id,",
    "          emp_name,",
    "          department,",
    "          joining_date,",
    "          probation_end",
    "     )) ~> sink1",
]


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


def main():
    print("=" * 60)
    print("Fix: employee_onboarding_df")
    print("  • Replaces corrupted DSL")
    print("  • Adds truncate:true (fixes PRIMARY KEY violation on re-runs)")
    print("=" * 60)

    # ── Step 1: acquire token ─────────────────────────────────────────────────
    print("\n[1/4] Acquiring Bearer token...")
    try:
        token = get_token()
        print("      Token acquired.")
    except Exception as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    hdrs = auth_headers(token)

    # ── Step 2: GET current dataflow ──────────────────────────────────────────
    print(f"\n[2/4] GET dataflow '{DATAFLOW_NAME}'...")
    resp = requests.get(DATAFLOW_URL, headers=hdrs, timeout=30)
    print(f"      HTTP {resp.status_code}")
    if not resp.ok:
        print(f"      Response: {resp.text[:400]}")
        print("ERROR: Could not fetch dataflow.")
        sys.exit(1)

    body = resp.json()
    old_lines = body.get("properties", {}).get("typeProperties", {}).get("scriptLines", [])
    print(f"      Fetched — existing scriptLines count: {len(old_lines)}")

    # ── Step 3: patch and PUT ─────────────────────────────────────────────────
    print(f"\n[3/4] Patching scriptLines ({len(SCRIPT_LINES)} lines, truncate:true included)...")
    body.pop("etag", None)
    body.setdefault("properties", {}).setdefault("typeProperties", {})["scriptLines"] = SCRIPT_LINES

    token = get_token()   # refresh before write
    put_resp = requests.put(DATAFLOW_URL, headers=auth_headers(token), json=body, timeout=30)
    print(f"      PUT HTTP {put_resp.status_code}")
    print(f"      PUT body: {put_resp.text[:500]}")

    if not put_resp.ok:
        print("ERROR: PUT failed — dataflow not updated.")
        sys.exit(1)

    print("      Dataflow updated successfully.")
    print("      truncate:true → dbo.employee_onboarding will be cleared before each run.")

    # ── Step 4: trigger the pipeline ─────────────────────────────────────────
    print(f"\n[4/4] Triggering '{PIPELINE_NAME}'...")
    token = get_token()
    trig  = requests.post(PIPELINE_URL, headers=auth_headers(token), json={}, timeout=30)
    print(f"      Trigger HTTP {trig.status_code}")
    print(f"      Trigger body: {trig.text[:300]}")

    if not trig.ok:
        print("ERROR: Pipeline trigger failed.")
        sys.exit(1)

    run_id = trig.json().get("runId", "")
    if not run_id:
        print("ERROR: No runId in trigger response.")
        sys.exit(1)

    print(f"      run_id={run_id}")

    # ── Step 5: poll ──────────────────────────────────────────────────────────
    print("\n      Polling every 15s (max 20 attempts)...")
    run_url = f"{RUN_BASE_URL}/{run_id}?api-version={API_VERSION}"

    for attempt in range(1, 21):
        time.sleep(15)
        token    = get_token()
        poll     = requests.get(run_url, headers=auth_headers(token), timeout=30)
        status   = poll.json().get("status", "Unknown") if poll.ok else f"QueryFailed({poll.status_code})"
        print(f"      Poll {attempt:2d}/20 — {status}")

        if status == "Succeeded":
            print("\nSUCCESS: Pipeline completed. dbo.employee_onboarding loaded cleanly.")
            sys.exit(0)
        elif status in ("Failed", "Cancelled", "Canceling"):
            print(f"\nFAILED: Pipeline ended with '{status}'. Check ADF portal. run_id={run_id}")
            sys.exit(1)

    print(f"\nTIMEOUT: Did not complete in 5 minutes. run_id={run_id}")
    sys.exit(1)


if __name__ == "__main__":
    main()
