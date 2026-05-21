"""
build_demo_scenarios.py

Creates two new demo scenarios end-to-end:
  1. product_price_pipeline    — fails on string-to-decimal type conversion
  2. sales_report_pipeline     — fails due to empty upstream inventory table
     (depends on inventory_refresh_pipeline having run first)

Run: python build_demo_scenarios.py

Prerequisites in your .env (already present for DataPulse):
  AZURE_SUBSCRIPTION_ID
  AZURE_RESOURCE_GROUP
  AZURE_FACTORY_NAME
  AZURE_TENANT_ID
  AZURE_CLIENT_ID
  AZURE_CLIENT_SECRET
  AZURE_SQL_CONN           (pyodbc SQLAlchemy URL)
  AZURE_STORAGE_ACCOUNT    (e.g. 'trustage') - ADD IF MISSING
  AZURE_STORAGE_CONTAINER  (e.g. 'Test')     - ADD IF MISSING

Flags:
  --skip-upload    skip CSV upload (use if you already have files on blob)
  --skip-sql       skip SQL table creation
  --scenarios      comma-separated: price,dependency  (default: both)
"""

import argparse
import os
import sys
from pathlib import Path

# --- .env loading ---
try:
    from dotenv import load_dotenv
except ImportError:
    print("ERROR: python-dotenv not installed. Run: pip install python-dotenv")
    sys.exit(1)

# Try to find .env in common locations
env_candidates = [
    Path.cwd() / ".env",
    Path.cwd() / "backend" / ".env",
    Path.cwd().parent / ".env",
    Path(__file__).parent / ".env",
]
env_file = next((p for p in env_candidates if p.exists()), None)
if not env_file:
    print("ERROR: could not find .env file.")
    print("Looked in:")
    for p in env_candidates:
        print(f"  - {p}")
    print("\nPlace .env in the current directory or pass its location via --env.")
    sys.exit(1)

load_dotenv(env_file)
print(f"✓ Loaded env from {env_file}")

# --- required deps ---
REQUIRED = ["requests", "pyodbc", "sqlalchemy", "azure-identity", "azure-storage-blob"]
missing = []
for mod in REQUIRED:
    try:
        __import__(mod.replace("-", "_").replace("azure_identity", "azure.identity").replace("azure_storage_blob", "azure.storage.blob"))
    except ImportError:
        missing.append(mod)
if missing:
    print(f"ERROR: Missing packages: {', '.join(missing)}")
    print(f"Run: pip install {' '.join(missing)}")
    sys.exit(1)

import requests
from sqlalchemy import create_engine, text
from azure.identity import ClientSecretCredential
from azure.storage.blob import BlobServiceClient

# --- config ---
class Cfg:
    subscription_id   = os.getenv("AZURE_SUBSCRIPTION_ID")
    resource_group    = os.getenv("AZURE_RESOURCE_GROUP")
    factory_name      = os.getenv("AZURE_FACTORY_NAME")
    tenant_id         = os.getenv("AZURE_TENANT_ID")
    client_id         = os.getenv("AZURE_CLIENT_ID")
    client_secret     = os.getenv("AZURE_CLIENT_SECRET")
    sql_conn          = os.getenv("AZURE_SQL_CONN")
    storage_account   = os.getenv("AZURE_STORAGE_ACCOUNT", "trustage")
    storage_container = os.getenv("AZURE_STORAGE_CONTAINER", "Test")
    blob_linked_svc   = os.getenv("ADF_BLOB_LINKED_SERVICE", "test_ls")
    sql_linked_svc    = os.getenv("ADF_SQL_LINKED_SERVICE", "datapulse_db")

    @classmethod
    def validate(cls):
        required = [
            "subscription_id", "resource_group", "factory_name",
            "tenant_id", "client_id", "client_secret", "sql_conn",
        ]
        missing = [k for k in required if not getattr(cls, k)]
        if missing:
            print(f"ERROR: Missing env vars: {missing}")
            sys.exit(1)
        print(f"✓ Factory:        {cls.factory_name} (rg: {cls.resource_group})")
        print(f"✓ Storage acct:   {cls.storage_account} / container: {cls.storage_container}")
        print(f"✓ Blob linked:    {cls.blob_linked_svc}")
        print(f"✓ SQL linked:     {cls.sql_linked_svc}")


# ============================================================
# Azure Bearer token helper
# ============================================================
_credential = None
def get_bearer():
    global _credential
    if _credential is None:
        _credential = ClientSecretCredential(Cfg.tenant_id, Cfg.client_id, Cfg.client_secret)
    token = _credential.get_token("https://management.azure.com/.default")
    return token.token


ADF_BASE = (
    "https://management.azure.com/subscriptions/{sub}/resourceGroups/{rg}"
    "/providers/Microsoft.DataFactory/factories/{factory}"
).format(sub=Cfg.subscription_id or "", rg=Cfg.resource_group or "", factory=Cfg.factory_name or "")
API_VER = "api-version=2018-06-01"


def adf_put(resource_type: str, name: str, body: dict):
    """PUT a dataset / pipeline / dataflow / linkedservice to ADF."""
    url = f"{ADF_BASE}/{resource_type}/{name}?{API_VER}"
    headers = {
        "Authorization": f"Bearer {get_bearer()}",
        "Content-Type": "application/json",
    }
    # Strip etag if present
    body = {k: v for k, v in body.items() if k != "etag"}
    r = requests.put(url, headers=headers, json=body)
    if r.status_code not in (200, 201):
        print(f"  ✗ PUT {resource_type}/{name} → HTTP {r.status_code}")
        print(f"    {r.text[:400]}")
        r.raise_for_status()
    print(f"  ✓ PUT {resource_type}/{name}")


# ============================================================
# SQL helper
# ============================================================
def run_sql(sql: str, description: str):
    engine = create_engine(Cfg.sql_conn)
    with engine.begin() as conn:
        for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
            conn.execute(text(stmt))
    print(f"  ✓ {description}")


# ============================================================
# Blob helper
# ============================================================
def upload_csv(filename: str, content: str):
    credential = ClientSecretCredential(Cfg.tenant_id, Cfg.client_id, Cfg.client_secret)
    account_url = f"https://{Cfg.storage_account}.blob.core.windows.net"
    svc = BlobServiceClient(account_url=account_url, credential=credential)
    blob = svc.get_blob_client(container=Cfg.storage_container, blob=filename)
    blob.upload_blob(content.encode("utf-8"), overwrite=True)
    print(f"  ✓ Uploaded {Cfg.storage_container}/{filename} ({len(content)} bytes)")


# ============================================================
# SCENARIO 1: product_price_pipeline (string → decimal type mismatch)
# ============================================================
SCN1_CSV_NAME = "product_prices.csv"
SCN1_CSV = (
    "product_id,product_name,price\n"
    "P001,Wireless Headphones,$149.99\n"
    "P002,Smart Watch,$299.99\n"
    "P003,Coffee Maker,$89.99\n"
    "P004,Yoga Mat,$34.99\n"
    "P005,Desk Lamp,$59.99\n"
)

SCN1_SQL_SETUP = """
DROP TABLE IF EXISTS dbo.product_prices;
CREATE TABLE dbo.product_prices (
    product_id    NVARCHAR(10)   NOT NULL PRIMARY KEY,
    product_name  NVARCHAR(100)  NOT NULL,
    price         DECIMAL(10,2)  NOT NULL
);
"""


def scn1_source_dataset():
    return {
        "name": "product_prices_csv_ds",
        "properties": {
            "linkedServiceName": {"referenceName": Cfg.blob_linked_svc, "type": "LinkedServiceReference"},
            "type": "DelimitedText",
            "typeProperties": {
                "location": {
                    "type": "AzureBlobStorageLocation",
                    "container": Cfg.storage_container,
                    "fileName": SCN1_CSV_NAME,
                },
                "columnDelimiter": ",",
                "escapeChar": "\\",
                "firstRowAsHeader": True,
                "quoteChar": "\"",
            },
            "schema": [
                {"name": "product_id", "type": "String"},
                {"name": "product_name", "type": "String"},
                {"name": "price", "type": "String"},
            ],
        },
    }


def scn1_sink_dataset():
    return {
        "name": "product_prices_sql_ds",
        "properties": {
            "linkedServiceName": {"referenceName": Cfg.sql_linked_svc, "type": "LinkedServiceReference"},
            "type": "AzureSqlTable",
            "schema": [
                {"name": "product_id", "type": "nvarchar"},
                {"name": "product_name", "type": "nvarchar"},
                {"name": "price", "type": "decimal", "precision": 10, "scale": 2},
            ],
            "typeProperties": {"schema": "dbo", "table": "product_prices"},
        },
    }


def scn1_pipeline():
    return {
        "name": "product_price_pipeline",
        "properties": {
            "activities": [{
                "name": "copy_product_prices",
                "type": "Copy",
                "policy": {
                    "timeout": "0.12:00:00",
                    "retry": 0,
                    "retryIntervalInSeconds": 30,
                    "secureOutput": False,
                    "secureInput": False,
                },
                "typeProperties": {
                    "source": {
                        "type": "DelimitedTextSource",
                        "storeSettings": {"type": "AzureBlobStorageReadSettings", "recursive": True},
                        "formatSettings": {"type": "DelimitedTextReadSettings"},
                    },
                    "sink": {
                        "type": "AzureSqlSink",
                        "preCopyScript": "TRUNCATE TABLE dbo.product_prices",
                        "writeBehavior": "insert",
                    },
                    "enableStaging": False,
                    "translator": {
                        "type": "TabularTranslator",
                        "mappings": [
                            {"source": {"name": "product_id", "type": "String"},
                             "sink": {"name": "product_id", "type": "String", "physicalType": "nvarchar"}},
                            {"source": {"name": "product_name", "type": "String"},
                             "sink": {"name": "product_name", "type": "String", "physicalType": "nvarchar"}},
                            {"source": {"name": "price", "type": "String"},
                             "sink": {"name": "price", "type": "Decimal", "physicalType": "decimal",
                                      "scale": 2, "precision": 10}},
                        ],
                        "typeConversion": True,
                        "typeConversionSettings": {
                            "allowDataTruncation": True,
                            "treatBooleanAsNumber": False,
                        },
                    },
                },
                "inputs": [{"referenceName": "product_prices_csv_ds", "type": "DatasetReference"}],
                "outputs": [{"referenceName": "product_prices_sql_ds", "type": "DatasetReference"}],
            }],
            "annotations": [],
        },
    }


# ============================================================
# SCENARIO 2: dependency — sales_report depends on inventory_refresh
# ============================================================
SCN2_INVENTORY_CSV_NAME = "inventory_refresh.csv"
SCN2_INVENTORY_CSV = (
    "sku,warehouse,quantity\n"
    "SKU-001,WH-EAST,120\n"
    "SKU-002,WH-WEST,85\n"
    "SKU-003,WH-EAST,200\n"
    "SKU-004,WH-NORTH,45\n"
    "SKU-005,WH-SOUTH,310\n"
)

SCN2_SQL_SETUP = """
DROP TABLE IF EXISTS dbo.sales_report;
DROP TABLE IF EXISTS dbo.inventory;

CREATE TABLE dbo.inventory (
    sku        NVARCHAR(20)  NOT NULL PRIMARY KEY,
    warehouse  NVARCHAR(20)  NOT NULL,
    quantity   INT           NOT NULL
);

CREATE TABLE dbo.sales_report (
    sku                NVARCHAR(20)   NOT NULL,
    warehouse          NVARCHAR(20)   NOT NULL,
    current_quantity   INT            NOT NULL,
    report_generated   DATETIME       NOT NULL DEFAULT GETUTCDATE()
);

-- Create a stored procedure that the sales report calls.
-- It fails explicitly if inventory is empty, giving DataPulse
-- a clear RCA signal.
GO

IF OBJECT_ID('dbo.sp_generate_sales_report', 'P') IS NOT NULL
    DROP PROCEDURE dbo.sp_generate_sales_report;
GO

CREATE PROCEDURE dbo.sp_generate_sales_report
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM dbo.inventory)
    BEGIN
        RAISERROR(
            'Upstream dependency not satisfied: dbo.inventory is empty. Run inventory_refresh_pipeline first.',
            16, 1
        );
        RETURN;
    END
    INSERT INTO dbo.sales_report (sku, warehouse, current_quantity)
    SELECT sku, warehouse, quantity FROM dbo.inventory;
END;
GO
"""


def scn2_inventory_source_ds():
    return {
        "name": "inventory_csv_ds",
        "properties": {
            "linkedServiceName": {"referenceName": Cfg.blob_linked_svc, "type": "LinkedServiceReference"},
            "type": "DelimitedText",
            "typeProperties": {
                "location": {
                    "type": "AzureBlobStorageLocation",
                    "container": Cfg.storage_container,
                    "fileName": SCN2_INVENTORY_CSV_NAME,
                },
                "columnDelimiter": ",",
                "escapeChar": "\\",
                "firstRowAsHeader": True,
                "quoteChar": "\"",
            },
            "schema": [
                {"name": "sku", "type": "String"},
                {"name": "warehouse", "type": "String"},
                {"name": "quantity", "type": "String"},
            ],
        },
    }


def scn2_inventory_sink_ds():
    return {
        "name": "inventory_sql_ds",
        "properties": {
            "linkedServiceName": {"referenceName": Cfg.sql_linked_svc, "type": "LinkedServiceReference"},
            "type": "AzureSqlTable",
            "schema": [],
            "typeProperties": {"schema": "dbo", "table": "inventory"},
        },
    }


def scn2_inventory_refresh_pipeline():
    return {
        "name": "inventory_refresh_pipeline",
        "properties": {
            "activities": [{
                "name": "copy_inventory",
                "type": "Copy",
                "policy": {"timeout": "0.12:00:00", "retry": 0, "retryIntervalInSeconds": 30},
                "typeProperties": {
                    "source": {
                        "type": "DelimitedTextSource",
                        "storeSettings": {"type": "AzureBlobStorageReadSettings", "recursive": True},
                        "formatSettings": {"type": "DelimitedTextReadSettings"},
                    },
                    "sink": {
                        "type": "AzureSqlSink",
                        "preCopyScript": "TRUNCATE TABLE dbo.inventory",
                        "writeBehavior": "insert",
                    },
                    "enableStaging": False,
                    "translator": {
                        "type": "TabularTranslator",
                        "mappings": [
                            {"source": {"name": "sku", "type": "String"},
                             "sink": {"name": "sku", "type": "String", "physicalType": "nvarchar"}},
                            {"source": {"name": "warehouse", "type": "String"},
                             "sink": {"name": "warehouse", "type": "String", "physicalType": "nvarchar"}},
                            {"source": {"name": "quantity", "type": "String"},
                             "sink": {"name": "quantity", "type": "Int32", "physicalType": "int"}},
                        ],
                        "typeConversion": True,
                        "typeConversionSettings": {"allowDataTruncation": True, "treatBooleanAsNumber": False},
                    },
                },
                "inputs": [{"referenceName": "inventory_csv_ds", "type": "DatasetReference"}],
                "outputs": [{"referenceName": "inventory_sql_ds", "type": "DatasetReference"}],
            }],
            "annotations": [],
        },
    }


def scn2_sales_report_pipeline():
    """
    The downstream pipeline that FAILS because inventory is empty.
    Uses Stored Procedure activity calling sp_generate_sales_report.
    """
    return {
        "name": "sales_report_pipeline",
        "properties": {
            "activities": [{
                "name": "generate_sales_report",
                "type": "SqlServerStoredProcedure",
                "policy": {"timeout": "0.12:00:00", "retry": 0, "retryIntervalInSeconds": 30},
                "typeProperties": {
                    "storedProcedureName": "[dbo].[sp_generate_sales_report]",
                },
                "linkedServiceName": {"referenceName": Cfg.sql_linked_svc, "type": "LinkedServiceReference"},
            }],
            "annotations": [],
        },
    }


# ============================================================
# Orchestration
# ============================================================
def build_scenario_1(skip_sql: bool, skip_upload: bool):
    print("\n" + "=" * 60)
    print("SCENARIO 1 — product_price_pipeline (type conversion)")
    print("=" * 60)
    if not skip_sql:
        print("\n[1/4] Create SQL table dbo.product_prices...")
        run_sql(SCN1_SQL_SETUP, "SQL table created")
    else:
        print("\n[1/4] Skipping SQL (flag set)")
    if not skip_upload:
        print(f"\n[2/4] Upload {SCN1_CSV_NAME} to blob...")
        upload_csv(SCN1_CSV_NAME, SCN1_CSV)
    else:
        print("\n[2/4] Skipping upload (flag set)")
    print("\n[3/4] Create ADF datasets...")
    adf_put("datasets", "product_prices_csv_ds", scn1_source_dataset())
    adf_put("datasets", "product_prices_sql_ds", scn1_sink_dataset())
    print("\n[4/4] Create ADF pipeline...")
    adf_put("pipelines", "product_price_pipeline", scn1_pipeline())
    print("\n✅ Scenario 1 ready.")
    print("   Trigger: ADF Studio → product_price_pipeline → Trigger now")
    print("   Expected error: TypeConversionFailure on column 'price' ($ in string)")


def build_scenario_2(skip_sql: bool, skip_upload: bool):
    print("\n" + "=" * 60)
    print("SCENARIO 2 — sales_report_pipeline (dependency failure)")
    print("=" * 60)
    if not skip_sql:
        print("\n[1/4] Create SQL tables + stored procedure...")
        # Split on GO because pyodbc can't handle it
        batches = [b.strip() for b in SCN2_SQL_SETUP.split("GO") if b.strip()]
        for i, b in enumerate(batches, 1):
            run_sql(b, f"Batch {i}/{len(batches)} executed")
    else:
        print("\n[1/4] Skipping SQL (flag set)")
    if not skip_upload:
        print(f"\n[2/4] Upload {SCN2_INVENTORY_CSV_NAME} to blob...")
        upload_csv(SCN2_INVENTORY_CSV_NAME, SCN2_INVENTORY_CSV)
    else:
        print("\n[2/4] Skipping upload (flag set)")
    print("\n[3/4] Create ADF datasets for inventory pipeline...")
    adf_put("datasets", "inventory_csv_ds", scn2_inventory_source_ds())
    adf_put("datasets", "inventory_sql_ds", scn2_inventory_sink_ds())
    print("\n[4/4] Create both ADF pipelines...")
    adf_put("pipelines", "inventory_refresh_pipeline", scn2_inventory_refresh_pipeline())
    adf_put("pipelines", "sales_report_pipeline", scn2_sales_report_pipeline())
    print("\n✅ Scenario 2 ready.")
    print("   IMPORTANT: Do NOT run inventory_refresh_pipeline first!")
    print("   Trigger: ADF Studio → sales_report_pipeline → Trigger now")
    print("   Expected error: RAISERROR 'Upstream dependency not satisfied: dbo.inventory is empty'")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-sql", action="store_true", help="Skip SQL table creation")
    parser.add_argument("--skip-upload", action="store_true", help="Skip CSV upload")
    parser.add_argument("--scenarios", default="price,dependency",
                        help="Comma-separated: price,dependency")
    args = parser.parse_args()

    print("\n" + "=" * 60)
    print("DataPulse demo scenarios builder")
    print("=" * 60)
    Cfg.validate()

    scenarios = [s.strip() for s in args.scenarios.split(",")]
    if "price" in scenarios:
        build_scenario_1(args.skip_sql, args.skip_upload)
    if "dependency" in scenarios:
        build_scenario_2(args.skip_sql, args.skip_upload)

    print("\n" + "=" * 60)
    print("All done. Next steps in ADF Studio:")
    print("=" * 60)
    print("1. Click 'Refresh' to see new pipelines")
    print("2. Verify datasets exist: product_prices_csv_ds, product_prices_sql_ds,")
    print("   inventory_csv_ds, inventory_sql_ds")
    print("3. Trigger each pipeline to verify they fail with the expected error")
    print("4. DataPulse should catch the failure within ~1 min via Azure Monitor")


if __name__ == "__main__":
    main()