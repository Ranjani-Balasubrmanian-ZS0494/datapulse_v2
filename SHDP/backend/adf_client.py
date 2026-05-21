"""
adf_client.py
-------------
Fetches pipeline run details and activity-level error logs from Azure Data Factory
using the Azure Service Principal credentials in config.

Called from the ingest router when an Azure Monitor webhook is received,
so the RCA agent gets real run logs instead of just the alert payload.
"""
import json
import logging
from datetime import datetime, timedelta, timezone

import requests as _requests

from config import settings

logger = logging.getLogger(__name__)

_ADF_BASE = "https://management.azure.com"
_ADF_API  = "2018-06-01"


def _rest_token() -> str:
    """Return a short-lived Bearer token for the ADF REST API."""
    from azure.identity import ClientSecretCredential
    cred = ClientSecretCredential(
        tenant_id=settings.AZURE_TENANT_ID,
        client_id=settings.AZURE_CLIENT_ID,
        client_secret=settings.AZURE_CLIENT_SECRET,
    )
    return cred.get_token(f"{_ADF_BASE}/.default").token


def _adf_url(resource: str, name: str) -> str:
    """Build a fully-qualified ADF REST URL for a named resource."""
    return (
        f"{_ADF_BASE}/subscriptions/{settings.AZURE_SUBSCRIPTION_ID}"
        f"/resourceGroups/{settings.AZURE_RESOURCE_GROUP}"
        f"/providers/Microsoft.DataFactory/factories/{settings.AZURE_FACTORY_NAME}"
        f"/{resource}/{name}?api-version={_ADF_API}"
    )


def get_adf_client():
    """
    Return an authenticated DataFactoryManagementClient.
    Raises RuntimeError if credentials are not configured.
    Used by fix_executor for active ADF operations.
    """
    if not settings.has_adf_credentials:
        raise RuntimeError("ADF credentials not configured in .env")
    from azure.identity import ClientSecretCredential
    from azure.mgmt.datafactory import DataFactoryManagementClient

    credential = ClientSecretCredential(
        tenant_id=settings.AZURE_TENANT_ID,
        client_id=settings.AZURE_CLIENT_ID,
        client_secret=settings.AZURE_CLIENT_SECRET,
    )
    return DataFactoryManagementClient(credential, settings.AZURE_SUBSCRIPTION_ID)


def _make_client():
    """Return an authenticated DataFactoryManagementClient, or None if not configured."""
    if not settings.has_adf_credentials:
        return None
    try:
        from azure.identity import ClientSecretCredential
        from azure.mgmt.datafactory import DataFactoryManagementClient

        credential = ClientSecretCredential(
            tenant_id=settings.AZURE_TENANT_ID,
            client_id=settings.AZURE_CLIENT_ID,
            client_secret=settings.AZURE_CLIENT_SECRET,
        )
        return DataFactoryManagementClient(credential, settings.AZURE_SUBSCRIPTION_ID)
    except Exception as exc:
        logger.warning(f"ADF client init failed: {exc}")
        return None


def fetch_sink_table_name(pipeline_name: str) -> str:
    """
    Fetch the sink dataset table name from an ADF pipeline definition.
    Tries REST API first (preserves typeProperties), then Python SDK as fallback.
    Returns "" on any failure so callers can degrade gracefully.
    """
    # ── Attempt 1: REST API (typeProperties always present) ──────────────────
    try:
        pipeline_def = fetch_pipeline_definition(pipeline_name)
        activities   = pipeline_def.get("properties", {}).get("activities", [])
        for act in activities:
            if act.get("type") == "Copy":
                # Collect all candidate dataset reference names:
                # (a) typeProperties.sink.dataset.referenceName  ← preferred, always present in REST
                # (b) outputs[].referenceName                    ← fallback (SDK-style pipelines)
                tp = act.get("typeProperties", {})
                sink_ds_ref = (
                    tp.get("sink", {}).get("dataset", {}).get("referenceName", "")
                )
                output_refs = [
                    o.get("referenceName", "")
                    for o in act.get("outputs", [])
                    if o.get("referenceName")
                ]
                candidate_refs = [r for r in [sink_ds_ref] + output_refs if r]

                for dataset_name in candidate_refs:
                    ds = get_dataset(dataset_name)
                    type_props = ds.get("properties", {}).get("typeProperties", {})
                    # Azure SQL dataset: typeProperties.tableName or typeProperties.table
                    table = (
                        type_props.get("tableName")
                        or type_props.get("table")
                    )
                    if not table:
                        # Some datasets split schema + table into separate fields
                        schema_part = type_props.get("schema", "dbo")
                        table_part  = type_props.get("table", "")
                        if table_part and isinstance(table_part, str):
                            table = f"{schema_part}.{table_part}"
                    if table and isinstance(table, str):
                        logger.info(f"[fetch_sink_table_name] resolved '{table}' via REST for '{pipeline_name}'")
                        return table
                    # tableName can also be a dict like {"value": "dbo.Table", "type": "Expression"}
                    if isinstance(table, dict):
                        val = table.get("value", "")
                        if val:
                            logger.info(f"[fetch_sink_table_name] resolved expression '{val}' via REST")
                            return val
    except Exception as exc:
        logger.warning(f"fetch_sink_table_name (REST) failed for '{pipeline_name}': {exc}")

    # ── Attempt 2: Python SDK (may strip typeProperties but worth trying) ─────
    try:
        adf = get_adf_client()
        pipeline = adf.pipelines.get(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            pipeline_name,
        )
        for activity in pipeline.activities or []:
            if hasattr(activity, "outputs"):
                for output in activity.outputs or []:
                    ref_name = output.reference_name
                    dataset = adf.datasets.get(
                        settings.AZURE_RESOURCE_GROUP,
                        settings.AZURE_FACTORY_NAME,
                        ref_name,
                    )
                    props = getattr(dataset, "type_properties", None)
                    if props:
                        table = (
                            getattr(props, "table_name", None)
                            or getattr(props, "table", None)
                        )
                        if table:
                            logger.info(f"[fetch_sink_table_name] resolved '{table}' via SDK for '{pipeline_name}'")
                            return str(table)
    except Exception as exc:
        logger.warning(f"fetch_sink_table_name (SDK) failed for '{pipeline_name}': {exc}")

    logger.warning(f"[fetch_sink_table_name] could not resolve table for '{pipeline_name}'")
    return ""


def fetch_pipeline_definition(pipeline_name: str) -> dict:
    """
    Fetch full pipeline JSON via ADF REST API.
    The Python SDK strips typeProperties during as_dict() — REST API returns complete JSON.
    """
    try:
        token = _rest_token()
        resp  = _requests.get(
            _adf_url("pipelines", pipeline_name),
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()

        activities = result.get("properties", {}).get("activities", [])
        logger.info(f"[fetch_pipeline] '{pipeline_name}' — {len(activities)} activities found")
        for act in activities:
            logger.info(
                f"[fetch_pipeline] activity name={act.get('name')!r} type={act.get('type')!r}"
            )
        return result
    except Exception as exc:
        logger.error(f"fetch_pipeline_definition failed for '{pipeline_name}': {exc}", exc_info=True)
        return {}


def fetch_dataflow_definition(dataflow_name: str) -> dict:
    """Fetch full dataflow JSON via ADF REST API."""
    try:
        token = _rest_token()
        resp  = _requests.get(
            _adf_url("dataflows", dataflow_name),
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()
        logger.info(f"[fetch_dataflow] FULL JSON: {json.dumps(result, default=str)[:3000]}")
        return result
    except Exception as exc:
        logger.error(f"fetch_dataflow_definition failed for '{dataflow_name}': {exc}", exc_info=True)
        return {}


def get_dataset(dataset_name: str) -> dict:
    """
    Fetch a dataset definition via ADF REST API.
    Returns the full JSON body or {} on failure.
    """
    try:
        token = _rest_token()
        resp  = _requests.get(
            _adf_url("datasets", dataset_name),
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()
        logger.info(f"[get_dataset] '{dataset_name}' fetched successfully")
        return result
    except Exception as exc:
        logger.error(f"get_dataset failed for '{dataset_name}': {exc}", exc_info=True)
        return {}


def put_pipeline(pipeline_name: str, body: dict) -> bool:
    """
    PUT a pipeline definition back to ADF REST API.
    Caller must strip 'etag' from body before calling.
    Returns True on success, False on failure.
    """
    try:
        token = _rest_token()
        resp = _requests.put(
            _adf_url("pipelines", pipeline_name),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type":  "application/json",
            },
            json=body,
            timeout=30,
        )
        resp.raise_for_status()
        logger.info(f"[put_pipeline] '{pipeline_name}' updated successfully")
        return True
    except Exception as exc:
        logger.error(f"put_pipeline failed for '{pipeline_name}': {exc}", exc_info=True)
        return False


def get_linked_service(linked_service_name: str) -> dict:
    """
    Fetch a linked service definition via ADF REST API.
    Used to extract storage account name / endpoint for blob-level fixes.
    Returns full JSON or {} on failure.
    """
    try:
        token = _rest_token()
        resp = _requests.get(
            _adf_url("linkedservices", linked_service_name),
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        resp.raise_for_status()
        result = resp.json()
        logger.info(f"[get_linked_service] '{linked_service_name}' fetched successfully")
        return result
    except Exception as exc:
        logger.error(f"get_linked_service failed for '{linked_service_name}': {exc}", exc_info=True)
        return {}


def extract_storage_account_name(linked_service_def: dict) -> str:
    """
    Extract the storage account name from a linked service definition.

    Handles two common ADF Blob/ADLS linked service formats:
      1. serviceEndpoint: "https://<account>.blob.core.windows.net/"
      2. connectionString:  "DefaultEndpointsProtocol=https;AccountName=<account>;..."
    Returns "" if neither pattern matches.
    """
    import re
    props = linked_service_def.get("properties", {}).get("typeProperties", {})

    endpoint = props.get("serviceEndpoint", "") or props.get("url", "")
    if endpoint:
        m = re.search(r"https?://([^.]+)\.blob\.core\.windows\.net", endpoint)
        if m:
            return m.group(1)
        m = re.search(r"https?://([^.]+)\.dfs\.core\.windows\.net", endpoint)
        if m:
            return m.group(1)

    conn_str = props.get("connectionString", "")
    if isinstance(conn_str, dict):
        conn_str = conn_str.get("value", "")
    if conn_str:
        m = re.search(r"AccountName=([^;]+)", conn_str, re.IGNORECASE)
        if m:
            return m.group(1)

    return ""


def get_blob_source_info(pipeline_name: str) -> dict:
    """
    Resolve pipeline → source dataset → linked service → blob coordinates.

    Returns dict with keys:
      storage_account, container, file_path, linked_service_name
    Returns {} on any failure so callers can degrade gracefully.
    """
    try:
        pipeline = fetch_pipeline_definition(pipeline_name)
        if not pipeline:
            return {}

        activities = pipeline.get("properties", {}).get("activities", [])
        source_dataset_name = None
        for act in activities:
            if act.get("type") == "Copy":
                inputs = act.get("inputs", [])
                if inputs:
                    source_dataset_name = inputs[0].get("referenceName")
                    break

        if not source_dataset_name:
            logger.warning(f"[get_blob_source_info] no Copy activity source found in '{pipeline_name}'")
            return {}

        dataset = get_dataset(source_dataset_name)
        if not dataset:
            return {}

        props      = dataset.get("properties", {})
        type_props = props.get("typeProperties", {})
        location   = type_props.get("location", {})

        container = (
            location.get("container")
            or location.get("fileSystem")
            or ""
        )
        file_path = (
            location.get("fileName")
            or location.get("folderPath", "")
        )

        ls_name = props.get("linkedServiceName", {}).get("referenceName", "")
        if not ls_name:
            logger.warning(f"[get_blob_source_info] no linked service on dataset '{source_dataset_name}'")
            return {}

        ls = get_linked_service(ls_name)
        storage_account = extract_storage_account_name(ls)

        logger.info(
            f"[get_blob_source_info] pipeline='{pipeline_name}' → "
            f"dataset='{source_dataset_name}' → ls='{ls_name}' → "
            f"account='{storage_account}' container='{container}' file='{file_path}'"
        )
        return {
            "storage_account":    storage_account,
            "container":          container,
            "file_path":          file_path,
            "linked_service_name": ls_name,
        }
    except Exception as exc:
        logger.warning(f"get_blob_source_info failed for '{pipeline_name}': {exc}")
        return {}


def put_dataset(dataset_name: str, body: dict) -> bool:
    """
    PUT a dataset definition back to ADF REST API.
    The caller must strip 'etag' from body before calling.
    Returns True on success, False on failure.
    """
    try:
        token = _rest_token()
        resp  = _requests.put(
            _adf_url("datasets", dataset_name),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type":  "application/json",
            },
            json=body,
            timeout=30,
        )
        resp.raise_for_status()
        logger.info(f"[put_dataset] '{dataset_name}' updated successfully")
        return True
    except Exception as exc:
        logger.error(f"put_dataset failed for '{dataset_name}': {exc}", exc_info=True)
        return False


def update_dataflow_definition(dataflow_name: str, dataflow_def: dict) -> bool:
    """Update a dataflow definition via ADF REST API (PUT)."""
    try:
        token = _rest_token()
        resp  = _requests.put(
            _adf_url("dataflows", dataflow_name),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type":  "application/json",
            },
            json=dataflow_def,
            timeout=30,
        )
        resp.raise_for_status()
        logger.info(f"[update_dataflow] '{dataflow_name}' updated successfully")
        return True
    except Exception as exc:
        logger.error(f"update_dataflow_definition failed for '{dataflow_name}': {exc}", exc_info=True)
        return False


def get_dataflow_name_from_pipeline(pipeline_def: dict) -> str:
    """
    Extract the dataflow name from a pipeline definition returned by fetch_pipeline_definition().
    Matches any activity type that references a dataflow.
    """
    try:
        activities = pipeline_def.get("properties", {}).get("activities", [])
        logger.info(f"[get_dataflow_name] scanning {len(activities)} activities")

        for activity in activities:
            act_type = activity.get("type", "")
            act_name = activity.get("name", "")

            if "dataflow" in act_type.lower() or "data_flow" in act_type.lower():
                logger.info(
                    f"[get_dataflow_name] found dataflow activity: name={act_name!r} type={act_type!r}"
                )
                type_props = activity.get("typeProperties", {})
                df_ref = (
                    type_props.get("dataflow")
                    or type_props.get("dataFlow")
                    or type_props.get("data_flow")
                    or {}
                )
                name = (
                    df_ref.get("referenceName")
                    or df_ref.get("reference_name")
                    or ""
                )
                if name:
                    logger.info(f"[get_dataflow_name] resolved dataflow name: {name!r}")
                    return name
                logger.warning(
                    f"[get_dataflow_name] dataflow activity found but no referenceName. "
                    f"typeProperties={type_props}"
                )

        logger.warning(
            f"[get_dataflow_name] no dataflow activity found in {len(activities)} activities. "
            f"Types: {[a.get('type') for a in activities]}"
        )
    except Exception as exc:
        logger.error(f"get_dataflow_name_from_pipeline failed: {exc}", exc_info=True)
    return ""


def revert_dataflow_to_valid_state(dataflow_name: str = "Bigbang_df") -> None:
    """
    One-time fix: revert any invalid sized-string types (e.g. string(2))
    back to plain 'string' in ADF DSL scriptLines.

    Run once after a bad patch, then remove the call.
    """
    import re as _re

    df_def = fetch_dataflow_definition(dataflow_name)
    if not df_def:
        logger.error(f"[revert] could not fetch '{dataflow_name}'")
        return

    type_props   = df_def.get("properties", {}).get("typeProperties", {})
    script_lines = type_props.get("scriptLines", [])

    new_lines = []
    changed   = 0
    for line in script_lines:
        fixed = _re.sub(r'\bstring\(\d+\)', 'string', line)
        if fixed != line:
            changed += 1
            logger.info(f"[revert]   {line!r} → {fixed!r}")
        new_lines.append(fixed)

    if not changed:
        logger.info(f"[revert] '{dataflow_name}' — nothing to revert, already clean")
        return

    type_props["scriptLines"] = new_lines
    df_def.pop("etag", None)

    if update_dataflow_definition(dataflow_name, df_def):
        logger.info(f"[revert] '{dataflow_name}' reverted ({changed} lines fixed)")
    else:
        logger.error(f"[revert] PUT failed for '{dataflow_name}'")


_NUMERIC_DSL_TYPES = {
    'short', 'integer', 'int', 'long', 'float', 'double',
    'decimal', 'byte', 'integral', 'number', 'fractional',
}


def _target_dsl_type(current_type: str) -> str:
    """Map any source type to the correct ADF DSL target type.

    ADF DSL does NOT support sized strings like string(2) or nvarchar(50).
    Valid scalar types: integer short long double float decimal boolean
                        timestamp date byte binary string any
    For all type mismatches the safe fix is plain 'string'.
    """
    base = current_type.lower().split("(")[0].strip()
    return "string"   # always widen to plain string — no size in ADF DSL


def patch_dataflow_column_type(dataflow_name: str, column_name: str, new_size: str) -> bool:
    """
    Generic patch for any ADF dataflow column type mismatch.

    Finds every scriptLine containing `column_name as <any_type>`
    and replaces the type with the correct ADF DSL type (always plain 'string').
    ADF DSL does NOT support sized types like string(2) — size is enforced
    at the SQL sink level, not inside the dataflow script.

    Works for ANY column name, ANY current type (short, integer, string,
    decimal(10,2), etc.) — nothing is hardcoded.
    """
    import re as _re
    try:
        df_dict = fetch_dataflow_definition(dataflow_name)
        if not df_dict:
            logger.error(f"[patch_dataflow] could not fetch dataflow '{dataflow_name}'")
            return False

        type_props   = df_dict.get("properties", {}).get("typeProperties", {})
        script_lines = type_props.get("scriptLines", [])

        if not script_lines:
            logger.error(
                f"[patch_dataflow] no scriptLines in dataflow '{dataflow_name}'. "
                f"typeProperties keys: {list(type_props.keys())}"
            )
            return False

        logger.info(
            f"[patch_dataflow] scanning {len(script_lines)} scriptLines "
            f"for column='{column_name}' (new_size hint={new_size})"
        )

        # Generic regex — captures "column_name as " then matches ANY type token
        # \w+(?:\([^)]*\))? covers: short, string, string(1), decimal(10,2), …
        pattern = _re.compile(
            rf'(\b{_re.escape(column_name)}\b\s+as\s+)'
            rf'(\w+(?:\([^)]*\))?)'
        )

        patched   = False
        new_lines = []
        for line in script_lines:
            if column_name in line:
                m = pattern.search(line)
                if m:
                    current_type = m.group(2)
                    target_type  = _target_dsl_type(current_type)
                    if current_type == target_type:
                        # Already correct DSL type — no change needed
                        logger.info(
                            f"[patch_dataflow] '{column_name}' already '{target_type}' — no change"
                        )
                        new_lines.append(line)
                        continue
                    new_line = pattern.sub(rf'\g<1>{target_type}', line)
                    patched = True
                    logger.info(f"[patch_dataflow] patched line:")
                    logger.info(f"[patch_dataflow]   before: {line!r}")
                    logger.info(f"[patch_dataflow]   after:  {new_line!r}")
                    new_lines.append(new_line)
                    continue
            new_lines.append(line)

        if not patched:
            matching = [ln for ln in script_lines if column_name in ln]
            logger.error(
                f"[patch_dataflow] column '{column_name}' not found in any scriptLine "
                f"matching 'column as <type>'"
            )
            logger.info(
                f"[patch_dataflow] lines containing '{column_name}': {matching}"
            )
            return False

        type_props["scriptLines"] = new_lines

        # Remove etag — causes 412 Precondition Failed if left in
        df_dict.pop("etag", None)

        success = update_dataflow_definition(dataflow_name, df_dict)
        if success:
            logger.info(
                f"[patch_dataflow] dataflow '{dataflow_name}' updated in ADF successfully"
            )
        return success

    except Exception as exc:
        logger.error(f"patch_dataflow_column_type failed: {exc}", exc_info=True)
        return False


def patch_dataset_encoding(dataset_name: str, new_encoding: str) -> bool:
    """
    Change the encodingName on an ADF dataset.

    Steps:
      1. GET /datasets/{dataset_name}?api-version=2018-06-01  — read current state
      2. Log the before encodingName
      3. Strip 'etag' from response body
      4. Set body['properties']['typeProperties']['encodingName'] = new_encoding
      5. PUT with If-Match: * header (unconditional overwrite)
      6. Verify by doing a second GET and confirming the value changed
      7. Log before → after

    Typical call: patch_dataset_encoding('international_csv_ds', 'Windows-1252')
    """
    try:
        token = _rest_token()
        url = _adf_url("datasets", dataset_name)
        get_headers = {"Authorization": f"Bearer {token}"}
        put_headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type":  "application/json",
            "If-Match":      "*",        # unconditional overwrite — required by ADF for PUT
        }

        logger.info(f"[patch_dataset_encoding] GET {url}")

        # ── Step 1: fetch current dataset definition ──────────────────────────
        resp = _requests.get(url, headers=get_headers, timeout=30)
        resp.raise_for_status()
        body = resp.json()

        # ── Step 2: read before value ─────────────────────────────────────────
        type_props   = body.get("properties", {}).get("typeProperties", {})
        before_value = type_props.get("encodingName", "<not set>")
        logger.info(
            f"[patch_dataset_encoding] '{dataset_name}' "
            f"encodingName BEFORE: '{before_value}'"
        )

        if before_value == new_encoding:
            logger.info(
                f"[patch_dataset_encoding] '{dataset_name}' already set to "
                f"'{new_encoding}' — skipping PUT (still triggering pipeline)"
            )
            return True

        # ── Step 3: strip etag and patch ──────────────────────────────────────
        body.pop("etag", None)

        # Navigate the real typeProperties dict in-place
        props = body.setdefault("properties", {})
        tp    = props.setdefault("typeProperties", {})
        tp["encodingName"] = new_encoding

        logger.info(
            f"[patch_dataset_encoding] PUT {url} — "
            f"setting encodingName '{before_value}' → '{new_encoding}'"
        )

        # ── Step 4: PUT back ───────────────────────────────────────────────────
        put_resp = _requests.put(url, headers=put_headers, json=body, timeout=30)
        logger.info(
            f"[patch_dataset_encoding] PUT response: "
            f"HTTP {put_resp.status_code}"
        )
        if put_resp.status_code not in (200, 201):
            logger.error(
                f"[patch_dataset_encoding] Unexpected status {put_resp.status_code}: "
                f"{put_resp.text[:300]}"
            )
            put_resp.raise_for_status()

        # ── Step 5: verify the change persisted ───────────────────────────────
        verify_resp = _requests.get(url, headers=get_headers, timeout=30)
        verify_resp.raise_for_status()
        verify_body  = verify_resp.json()
        after_value  = (
            verify_body.get("properties", {})
                       .get("typeProperties", {})
                       .get("encodingName", "<not set>")
        )
        logger.info(
            f"[patch_dataset_encoding] VERIFIED '{dataset_name}' "
            f"encodingName AFTER: '{after_value}'"
        )

        if after_value != new_encoding:
            logger.error(
                f"[patch_dataset_encoding] PUT appeared to succeed (HTTP {put_resp.status_code}) "
                f"but verification GET shows encodingName is still '{after_value}', "
                f"not '{new_encoding}'. ADF may have ignored the change."
            )
            return False

        logger.info(
            f"[patch_dataset_encoding] SUCCESS — '{dataset_name}' "
            f"encodingName confirmed '{before_value}' → '{after_value}'"
        )
        return True

    except Exception as exc:
        logger.error(f"patch_dataset_encoding failed for '{dataset_name}': {exc}", exc_info=True)
        return False


def replace_dataflow_script(dataflow_name: str, new_script: str) -> bool:
    """
    Replace the scriptLines of an ADF dataflow with new_script.

    Steps:
      1. GET /dataflows/{dataflow_name}?api-version=2018-06-01
      2. Remove 'etag' from response body
      3. Replace body['properties']['typeProperties']['scriptLines']
         with new_script split into a list of lines
      4. PUT updated body back to ADF
      5. Return True on success
    """
    try:
        token = _rest_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type":  "application/json",
        }
        url = _adf_url("dataflows", dataflow_name)

        resp = _requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        body = resp.json()

        body.pop("etag", None)
        script_lines = new_script.splitlines()
        body.setdefault("properties", {}).setdefault("typeProperties", {})["scriptLines"] = script_lines

        put_resp = _requests.put(url, headers=headers, json=body, timeout=30)
        put_resp.raise_for_status()

        logger.info(
            f"[replace_dataflow_script] '{dataflow_name}' updated "
            f"({len(script_lines)} lines written)"
        )
        return True
    except Exception as exc:
        logger.error(f"replace_dataflow_script failed for '{dataflow_name}': {exc}", exc_info=True)
        return False


def patch_dataflow_sink_truncate(dataflow_name: str) -> bool:
    """
    Patch an ADF dataflow to add truncate:true to the sink so the target
    table is cleared before each insert, preventing PRIMARY KEY violations
    on re-runs.

    Replaces scriptLines with the full corrected script that includes
    'truncate:true,' in the sink block. The full replacement avoids any
    risk of partial edits on a previously-corrupted script.

    Returns True on success, False on failure.
    """
    SCRIPT_LINES_WITH_TRUNCATE = [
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
    try:
        token = _rest_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type":  "application/json",
        }
        url = _adf_url("dataflows", dataflow_name)

        resp = _requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        body = resp.json()

        body.pop("etag", None)
        body.setdefault("properties", {}).setdefault("typeProperties", {})["scriptLines"] = SCRIPT_LINES_WITH_TRUNCATE

        put_resp = _requests.put(url, headers=headers, json=body, timeout=30)
        put_resp.raise_for_status()

        logger.info(
            f"[patch_dataflow_sink_truncate] '{dataflow_name}' patched — "
            f"truncate:true added to sink ({len(SCRIPT_LINES_WITH_TRUNCATE)} lines written)"
        )
        return True
    except Exception as exc:
        logger.error(f"patch_dataflow_sink_truncate failed for '{dataflow_name}': {exc}", exc_info=True)
        return False


def trigger_pipeline_run(pipeline_name: str, parameters: dict | None = None) -> str:
    """
    Trigger an ADF pipeline run via the SDK.
    Returns the run_id string, or raises on failure.
    """
    adf = get_adf_client()
    run = adf.pipelines.create_run(
        settings.AZURE_RESOURCE_GROUP,
        settings.AZURE_FACTORY_NAME,
        pipeline_name,
        **({"parameters": parameters} if parameters else {}),
    )
    logger.info(f"[trigger_pipeline_run] '{pipeline_name}' triggered — run_id={run.run_id}")
    return run.run_id


def get_pipeline_run_status(run_id: str) -> str:
    """
    Return the current status of an ADF pipeline run.
    Possible values: Queued, InProgress, Succeeded, Failed, Canceling, Cancelled
    Returns "Unknown" on any error.
    """
    try:
        token = _rest_token()
        url = (
            f"{_ADF_BASE}/subscriptions/{settings.AZURE_SUBSCRIPTION_ID}"
            f"/resourceGroups/{settings.AZURE_RESOURCE_GROUP}"
            f"/providers/Microsoft.DataFactory/factories/{settings.AZURE_FACTORY_NAME}"
            f"/pipelineruns/{run_id}?api-version={_ADF_API}"
        )
        resp = _requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
        resp.raise_for_status()
        return resp.json().get("status", "Unknown")
    except Exception as exc:
        logger.warning(f"get_pipeline_run_status failed for run_id={run_id}: {exc}")
        return "Unknown"


def fetch_run_details(
    run_id: str,
    resource_group: str | None = None,
    factory_name: str | None = None,
) -> dict:
    """
    Fetch the pipeline run and all activity runs for `run_id` from ADF.

    Returns a dict with enriched fields that are merged into the ingest payload
    before the agent chain runs. Returns {} on any failure so the chain still works.
    """
    if not run_id:
        return {}

    client = _make_client()
    if not client:
        logger.info("ADF credentials not configured — skipping run enrichment.")
        return {}

    rg      = resource_group or settings.AZURE_RESOURCE_GROUP
    factory = factory_name   or settings.AZURE_FACTORY_NAME

    try:
        # 1. Pipeline run summary
        run = client.pipeline_runs.get(rg, factory, run_id)
        logger.info(f"ADF: fetched run {run_id} — status={run.status}")

        # 2. Activity runs — query last 24 h window to cover the run
        from azure.mgmt.datafactory.models import RunFilterParameters

        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after=now - timedelta(hours=24),
            last_updated_before=now,
        )
        activity_result = client.activity_runs.query_by_pipeline_run(
            rg, factory, run_id, filter_params
        )

        failed_activities = []
        for act in (activity_result.value or []):
            if act.status == "Failed":
                err = act.error or {}
                failed_activities.append({
                    "activity_name": act.activity_name,
                    "activity_type": act.activity_type,
                    "error_code":    err.get("errorCode"),
                    "error_message": err.get("message"),
                    "duration_ms":   act.duration_in_ms,
                })

        # 3. Build enriched payload
        enriched: dict = {
            "pipeline_name": run.pipeline_name or None,
            "run_id":        run.run_id,
            "platform_hint": "ADF",
            "adf_run_status":   run.status,
            "adf_duration_ms":  run.duration_in_ms,
            "adf_failed_activities": failed_activities,
        }

        # Promote the first failed activity's error as the primary error fields
        if failed_activities:
            primary = failed_activities[0]
            if primary.get("error_message"):
                enriched["error_message"] = primary["error_message"]
            if primary.get("error_code"):
                enriched["error_code"] = primary["error_code"]
            # Full activity log as a JSON string for the RCA agent
            enriched["log_snippet"] = json.dumps(failed_activities, indent=2)

        logger.info(
            f"ADF enrichment complete — pipeline={enriched.get('pipeline_name')}, "
            f"failed_activities={len(failed_activities)}"
        )
        return enriched

    except Exception as exc:
        logger.warning(f"ADF run enrichment failed for run_id={run_id}: {exc}")
        return {}


def fetch_latest_failed_run(
    pipeline_name: str,
    resource_group: str | None = None,
    factory_name: str | None = None,
) -> dict:
    """
    Azure Monitor metric alerts have no runId — query ADF for the most recent
    failed run of `pipeline_name` in the last hour and enrich from it.

    Returns {} on any failure so the agent chain still proceeds.
    """
    if not pipeline_name:
        return {}

    client = _make_client()
    if not client:
        logger.info("ADF credentials not configured — skipping latest-run lookup.")
        return {}

    rg      = resource_group or settings.AZURE_RESOURCE_GROUP
    factory = factory_name   or settings.AZURE_FACTORY_NAME

    try:
        from azure.mgmt.datafactory.models import RunFilterParameters, RunQueryFilter, RunQueryOrder, RunQueryOrderBy

        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after=now - timedelta(hours=1),
            last_updated_before=now,
            filters=[
                RunQueryFilter(operand="PipelineName", operator="Equals", values=[pipeline_name]),
                RunQueryFilter(operand="Status",       operator="Equals", values=["Failed"]),
            ],
            order_by=[RunQueryOrderBy(order_by="RunEnd", order=RunQueryOrder.DESC)],
        )
        result = client.pipeline_runs.query_by_factory(rg, factory, filter_params)

        runs = result.value or []
        if not runs:
            logger.warning(
                f"ADF: no failed runs found for pipeline='{pipeline_name}' in last 1h"
            )
            return {}

        latest_run = runs[0]
        logger.info(
            f"ADF: found latest failed run {latest_run.run_id} for pipeline='{pipeline_name}'"
        )
        return fetch_run_details(latest_run.run_id, rg, factory)

    except Exception as exc:
        logger.warning(f"ADF latest-run lookup failed for pipeline='{pipeline_name}': {exc}")
        return {}


def fetch_dataflow_script(dataflow_name: str) -> list:
    """
    Return the scriptLines list from an ADF dataflow definition.
    Uses the existing fetch_dataflow_definition() REST helper.
    Returns [] on any failure so callers can degrade gracefully.
    """
    try:
        df_def = fetch_dataflow_definition(dataflow_name)
        if not df_def:
            logger.warning(f"[fetch_dataflow_script] empty response for '{dataflow_name}'")
            return []
        script_lines = (
            df_def.get("properties", {})
                  .get("typeProperties", {})
                  .get("scriptLines", [])
        )
        logger.info(
            f"[fetch_dataflow_script] '{dataflow_name}' — {len(script_lines)} lines"
        )
        return script_lines
    except Exception as exc:
        logger.warning(f"fetch_dataflow_script failed for '{dataflow_name}': {exc}")
        return []


def poll_recent_failures(lookback_minutes: int = 2) -> list:
    """
    Return all ADF pipeline runs that ended in Failed status within the last
    `lookback_minutes` minutes — across ALL pipelines in the factory.

    Used by the background poller in main.py to catch failures that never
    sent an Azure Monitor webhook to DataPulse.

    Each entry is a lightweight dict: {run_id, pipeline_name}.
    Full enrichment (error_message, activity logs) is done later via
    fetch_run_details() so we don't block the poll loop.

    Returns [] if ADF credentials are missing or on any error.
    """
    client = _make_client()
    if not client:
        return []
    try:
        from azure.mgmt.datafactory.models import (
            RunFilterParameters,
            RunQueryFilter,
            RunQueryOrder,
            RunQueryOrderBy,
        )
        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after  = now - timedelta(minutes=lookback_minutes),
            last_updated_before = now,
            filters=[
                RunQueryFilter(operand="Status", operator="Equals", values=["Failed"]),
            ],
            order_by=[RunQueryOrderBy(order_by="RunEnd", order=RunQueryOrder.DESC)],
        )
        result = client.pipeline_runs.query_by_factory(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            filter_params,
        )
        runs = result.value or []
        logger.info(f"[adf_poller] {len(runs)} failed run(s) in last {lookback_minutes}m")
        return [
            {"run_id": r.run_id, "pipeline_name": r.pipeline_name}
            for r in runs
            if r.run_id and r.pipeline_name
        ]
    except Exception as exc:
        logger.warning(f"[adf_poller] poll_recent_failures failed: {exc}")
        return []


def fetch_activity_dataflow_name(run_id: str, activity_name: str | None = None) -> str | None:
    """
    For a given pipeline run, find the ExecuteDataFlow activity and return
    the dataflow referenceName from its input.

    Queries activity runs for run_id, matches on activity_name if provided,
    filters for type == 'ExecuteDataFlow', and reads:
      act.input["dataflow"]["referenceName"]

    Returns None if no matching ExecuteDataFlow activity is found or on error.
    """
    client = _make_client()
    if not client:
        return None
    try:
        from azure.mgmt.datafactory.models import RunFilterParameters

        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after=now - timedelta(hours=24),
            last_updated_before=now,
        )
        result = client.activity_runs.query_by_pipeline_run(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            run_id,
            filter_params,
        )
        all_acts = result.value or []
        logger.info(
            f"[fetch_activity_dataflow_name] run={run_id} — "
            f"{len(all_acts)} activity runs returned"
        )
        for act in all_acts:
            logger.info(
                f"[fetch_activity_dataflow_name]   activity='{act.activity_name}' "
                f"type='{act.activity_type}' status='{act.status}'"
            )
            # Only consider failed/cancelled activities — a succeeded ExecuteDataFlow
            # is not the one we want to patch
            if act.status not in ("Failed", "Cancelled"):
                continue
            if activity_name and act.activity_name != activity_name:
                continue
            if (act.activity_type or "").lower() != "executedataflow":
                continue
            inp = act.input or {}
            if isinstance(inp, dict):
                df_ref = inp.get("dataflow", {})
                name = df_ref.get("referenceName") if isinstance(df_ref, dict) else None
                if name:
                    logger.info(
                        f"[fetch_activity_dataflow_name] run={run_id} "
                        f"activity='{act.activity_name}' → dataflow='{name}'"
                    )
                    return name
                logger.warning(
                    f"[fetch_activity_dataflow_name] ExecuteDataFlow activity "
                    f"'{act.activity_name}' found but input has no dataflow.referenceName. "
                    f"input keys: {list(inp.keys())}"
                )
        logger.warning(
            f"[fetch_activity_dataflow_name] no failed ExecuteDataFlow activity found "
            f"in run_id={run_id} (checked {len(all_acts)} activities)"
        )
        return None
    except Exception as exc:
        logger.warning(f"fetch_activity_dataflow_name failed for run_id={run_id}: {exc}")
        return None

    except Exception as exc:
        logger.warning(f"ADF latest-run lookup failed for pipeline='{pipeline_name}': {exc}")
        return {}
