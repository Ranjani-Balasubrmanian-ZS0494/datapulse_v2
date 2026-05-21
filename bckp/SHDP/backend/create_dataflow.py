"""
create_dataflow.py
------------------
Recreates the employee_onboarding_df dataflow in ADF via REST API PUT.

Usage (from backend/ directory):
    python create_dataflow.py

Steps:
  1. Acquire Bearer token via ClientSecretCredential (reads .env via config.py)
  2. PUT the full dataflow body to ADF (If-Match: * for unconditional create/overwrite)
  3. Confirm HTTP 200 / 201
  4. Verify employee_onboarding_pipeline exists and references employee_onboarding_df
"""
import sys
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import requests
from azure.identity import ClientSecretCredential
from config import settings

# ── Resource coordinates (read from .env via config.py) ──────────────────────
SUBSCRIPTION_ID = settings.AZURE_SUBSCRIPTION_ID
RESOURCE_GROUP  = settings.AZURE_RESOURCE_GROUP
FACTORY_NAME    = settings.AZURE_FACTORY_NAME
API_VERSION     = "2018-06-01"
SCOPE           = "https://management.azure.com/.default"

DATAFLOW_NAME  = "employee_onboarding_df"
PIPELINE_NAME  = "employee_onboarding_pipeline"

BASE = (
    f"https://management.azure.com/subscriptions/{SUBSCRIPTION_ID}"
    f"/resourceGroups/{RESOURCE_GROUP}"
    f"/providers/Microsoft.DataFactory/factories/{FACTORY_NAME}"
)
DATAFLOW_URL  = f"{BASE}/dataflows/{DATAFLOW_NAME}?api-version={API_VERSION}"
PIPELINE_URL  = f"{BASE}/pipelines/{PIPELINE_NAME}?api-version={API_VERSION}"

# ── Dataflow body to PUT ──────────────────────────────────────────────────────
DATAFLOW_BODY = {
    "name": "employee_onboarding_df",
    "properties": {
        "type": "MappingDataFlow",
        "typeProperties": {
            "sources": [
                {
                    "dataset": {
                        "referenceName": "employee_csv_ds",
                        "type": "DatasetReference",
                    },
                    "name": "source1",
                }
            ],
            "sinks": [
                {
                    "dataset": {
                        "referenceName": "employee_sql_ds",
                        "type": "DatasetReference",
                    },
                    "name": "sink1",
                }
            ],
            "transformations": [
                {
                    "name": "dateConversion",
                }
            ],
            "scriptLines": [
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
                "source1 derive(joining_date = toDate(trim(joining_date), 'dd/MM/yyyy'),",
                "          probation_end = toDate(trim(probation_end), 'dd/MM/yyyy')) ~> dateConversion",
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
            ],
        },
    },
}


def get_token() -> str:
    cred = ClientSecretCredential(
        tenant_id=settings.AZURE_TENANT_ID,
        client_id=settings.AZURE_CLIENT_ID,
        client_secret=settings.AZURE_CLIENT_SECRET,
    )
    return cred.get_token(SCOPE).token


def main():
    print("=" * 60)
    print("Create / Restore: employee_onboarding_df")
    print("=" * 60)

    # ── Guard: credentials must be present ───────────────────────────────────
    if not settings.has_adf_credentials:
        print("ERROR: ADF credentials missing in .env. "
              "Set AZURE_CLIENT_ID, AZURE_CLIENT_SECRET, AZURE_TENANT_ID, "
              "AZURE_SUBSCRIPTION_ID, AZURE_RESOURCE_GROUP, AZURE_FACTORY_NAME.")
        sys.exit(1)

    # ── Step 1: acquire token ─────────────────────────────────────────────────
    print("\n[1/3] Acquiring Bearer token...")
    try:
        token = get_token()
        print("      OK — token acquired.")
    except Exception as exc:
        print(f"ERROR acquiring token: {exc}")
        sys.exit(1)

    # ── Step 2: PUT dataflow (If-Match: * = unconditional create/overwrite) ───
    print(f"\n[2/3] PUT dataflow '{DATAFLOW_NAME}'...")
    print(f"      URL: {DATAFLOW_URL}")

    # Strip etag from body just in case (not present in a fresh create, but safe)
    body = dict(DATAFLOW_BODY)
    body.pop("etag", None)

    put_resp = requests.put(
        DATAFLOW_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type":  "application/json",
            "If-Match":      "*",          # unconditional overwrite / create
        },
        json=body,
        timeout=30,
    )
    print(f"      HTTP {put_resp.status_code}")

    if put_resp.status_code not in (200, 201):
        print(f"ERROR: PUT failed.\n{put_resp.text[:600]}")
        sys.exit(1)

    result = put_resp.json()
    created_name = result.get("name", "<unknown>")
    created_type = result.get("properties", {}).get("type", "<unknown>")
    print(f"      Dataflow created — name={created_name!r}  type={created_type!r}")
    print("      200 OK / 201 Created confirmed.")

    # ── Step 3: verify employee_onboarding_pipeline references the dataflow ───
    print(f"\n[3/3] Verifying pipeline '{PIPELINE_NAME}'...")
    token = get_token()   # refresh
    pipe_resp = requests.get(
        PIPELINE_URL,
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    print(f"      GET pipeline HTTP {pipe_resp.status_code}")

    if not pipe_resp.ok:
        print(f"WARNING: Could not fetch pipeline — {pipe_resp.text[:300]}")
        print("         The dataflow was created successfully; verify the pipeline manually.")
        sys.exit(0)

    pipeline_def = pipe_resp.json()
    activities   = pipeline_def.get("properties", {}).get("activities", [])
    print(f"      Pipeline exists — {len(activities)} activit{'y' if len(activities) == 1 else 'ies'} found.")

    dataflow_refs = []
    for act in activities:
        act_type = act.get("type", "")
        if "dataflow" in act_type.lower() or "data_flow" in act_type.lower():
            type_props = act.get("typeProperties", {})
            df_ref = (
                type_props.get("dataflow")
                or type_props.get("dataFlow")
                or type_props.get("data_flow")
                or {}
            )
            ref_name = df_ref.get("referenceName") or df_ref.get("reference_name") or ""
            dataflow_refs.append({
                "activity": act.get("name"),
                "type":     act_type,
                "dataflow": ref_name,
            })

    if not dataflow_refs:
        print(f"WARNING: No dataflow activity found in '{PIPELINE_NAME}'.")
        print(f"         Activity types present: {[a.get('type') for a in activities]}")
    else:
        for ref in dataflow_refs:
            match = ref["dataflow"] == DATAFLOW_NAME
            status = "MATCH" if match else "MISMATCH"
            print(f"      [{status}] activity={ref['activity']!r}  "
                  f"type={ref['type']!r}  dataflow={ref['dataflow']!r}")
            if not match:
                print(f"         Expected {DATAFLOW_NAME!r}, got {ref['dataflow']!r}")

        all_match = all(r["dataflow"] == DATAFLOW_NAME for r in dataflow_refs)
        if all_match:
            print(f"\nSUCCESS: '{PIPELINE_NAME}' correctly references '{DATAFLOW_NAME}'.")
        else:
            print(f"\nWARNING: Pipeline reference mismatch — review ADF portal.")

    print("\nDone.")


if __name__ == "__main__":
    main()
