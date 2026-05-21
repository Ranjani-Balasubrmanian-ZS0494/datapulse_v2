# DataPulse Fix Strategies

35 unique fix handlers organised in 8 categories.  
All strategy names are keys in `STRATEGY_HANDLERS` in `backend/fix_executor.py`.

---

## Category 1 — Transient / Runtime

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 1 | `retry` | `_execute_retry` | Re-triggers the ADF pipeline immediately and polls until Succeeded or Failed |
| 2 | `retry_with_delay` | `_execute_retry_with_delay` | Waits `RETRY_DELAY_SECONDS` (default 5 min) then re-triggers |
| 3 | `incremental_retry` | `_execute_incremental_retry` | Exponential backoff retry — doubles the wait on each attempt |

---

## Category 2 — Schema & Data Type

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 4 | `schema_patch` | `_execute_schema_patch` | Patches ADF dataflow column type mapping for type mismatch errors |
| 5 | `missing_column_patch` | `_execute_missing_column_patch` | Adds a missing column to the ADF dataflow script |
| 6 | `null_handling_patch` | `_execute_null_handling_patch` | Injects `coalesce()` into the dataflow script for null-sensitive columns |
| 7 | `date_format_patch` | `_execute_date_format_patch` | Fixes date format mismatch in the ADF dataflow script (e.g. `MM/dd/yyyy` → `yyyy-MM-dd`) |
| 8 | `encoding_patch` | `_execute_encoding_patch` | Updates ADF dataset `encodingName` (e.g. UTF-8 → Windows-1252) to fix character set errors |
| 9 | `data_truncation_fix` | `_execute_data_truncation_fix` | Handles arithmetic overflow — widens the ADF CAST and/or runs `ALTER TABLE` on the target column, then injects a `WHERE` range filter to reject invalid source rows |
| 10 | `source_data_validation_fix` | `_execute_source_data_validation_fix` | Rejects / skips invalid out-of-range source rows and adds a `CHECK` constraint on the target table to enforce the business range |

**Aliases for `source_data_validation_fix`:**
`source_validation_fix`, `upstream_data_validation_fix`, `invalid_source_data_fix`

---

## Category 3 — Auth & Credentials

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 11 | `credential_rotation` | `_execute_credential_rotation` | Signals that the linked service credential needs rotation, then re-triggers |
| 12 | `linked_service_reauth` | `_execute_linked_service_reauth` | Patches the linked service connection string / re-authenticates |
| 13 | `managed_identity_patch` | `_execute_managed_identity_patch` | Switches the linked service authentication to managed identity |

---

## Category 4 — Connectivity & Network

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 14 | `integration_runtime_restart` | `_execute_ir_restart` | Restarts the self-hosted Integration Runtime node |
| 15 | `connection_timeout_patch` | `_execute_connection_timeout_patch` | Increases the Copy activity connection timeout setting in the pipeline |
| 16 | `source_unavailable_retry` | `_execute_source_unavailable_retry` | Waits `SOURCE_RETRY_DELAY_SECONDS` (default 30 min) for a temporarily unavailable source, then retries |
| 17 | `firewall_bypass_flag` | `_execute_firewall_bypass_flag` | Cannot auto-fix firewall rules — generates step-by-step manual instructions for the operator |

---

## Category 5 — Data Quality

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 18 | `duplicate_key_fix` | `_execute_duplicate_key_fix` | Enables upsert mode on the ADF dataflow sink to handle `PRIMARY KEY` violations on re-runs |
| 19 | `check_constraint_drop` | `_execute_check_constraint_drop` | Drops the blocking SQL `CHECK` constraint on the target table so valid data is no longer rejected |
| 20 | `dataflow_truncate_patch` | `_execute_dataflow_truncate_patch` | Adds `truncate:true` to the ADF dataflow sink block so the target table is cleared before each insert |
| 21 | `empty_source_fix` | `_execute_empty_source_fix` | Adds an `IfCondition` guard activity before the failing activity to skip gracefully when the source has zero rows |
| 22 | `row_count_validation_fix` | `_execute_row_count_validation_fix` | Sets the row count deviation tolerance to 10% so minor count differences do not fail the pipeline |
| 23 | `delimiter_conflict_fix` | `_handle_automated_delimiter_adjustment` | Detects the actual delimiter in the source file and updates the ADF dataset to match |
| 24 | `bit_value_auto_heal` | `_execute_bit_value_auto_heal` | Auto-corrects boolean / bit type mismatches between source and target |
| 25 | `pipeline_fault_tolerance_patch` | `_handle_pipeline_fault_tolerance_patch` | Enables `skipIncompatibleRow` on the Copy activity sink so incompatible rows are skipped instead of aborting the run |

**Aliases for `check_constraint_drop`:**
`drop_check_constraint`, `check_constraint_fix`, `sql_check_constraint_fix`

**Aliases for `dataflow_truncate_patch`:**
`primary_key_truncate_fix`, `truncate_and_reload`, `truncate_sink_and_reload`

**Aliases for `pipeline_fault_tolerance_patch`:**
`embedded_delimiter_in_data`, `unquoted_delimiter_in_value`, `skip_incompatible_rows`,
`skip_bad_records_and_continue_load`, `skip_bad_records`, `fault_tolerance_and_rerun`,
`enable_skip_incompatible_and_rerun`, `continue_on_error`, `skip_overflow_rows_and_load_rest`,
`fault_tolerant_staging_and_reject_bad_rows`, `fault_tolerant_load`,
`skip_incompatible_and_stage_rejects`, `reject_bad_rows_and_continue`,
`tolerant_load_with_reject_capture`

---

## Category 6 — Configuration

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 26 | `parameter_fix` | `_execute_parameter_fix` | Patches pipeline parameter values that are incorrectly set |
| 27 | `trigger_reconfiguration` | `_execute_trigger_reconfiguration` | Creates a one-time manual trigger run for the pipeline and monitors it |
| 28 | `activity_timeout_patch` | `_execute_activity_timeout_patch` | Increases the Copy or DataFlow activity timeout to prevent time-out failures on large datasets |
| 29 | `dependency_fix` | `_execute_dependency_fix` | Reorders or repairs the activity dependency chain so upstream activities complete before downstream ones start |

---

## Category 7 — Resource & Capacity

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 30 | `compute_scale_up` | `_execute_compute_scale_up` | Scales up the Integration Runtime compute (memory / core count) for resource-constrained runs |
| 31 | `storage_quota_fix` | `_execute_storage_quota_fix` | Cannot auto-fix storage quota limits — generates manual instructions to increase quota or free space |

---

## Category 8 — Advanced / V3

| # | Strategy | Handler | What it does |
|---|---|---|---|
| 32 | `bit_value_escalate` | `_execute_bit_value_escalate` | Escalates a bit-value conflict that cannot be auto-healed to manual operator review |
| 33 | `source_level_fix` | `_execute_source_level_fix` | Applies a correction directly to the source data before re-ingestion |
| 34 | `correct_and_rerun` | `_execute_correct_and_rerun` | Corrects bad data values in the source table and re-triggers the pipeline |
| 35 | `batch_error_consolidation` | `_execute_batch_error_consolidation` | Consolidates multiple batch-level errors into a single fix action and re-triggers |

---

## Summary

| Category | Count | Auto-fixable | Manual fallback |
|---|---|---|---|
| Transient / Runtime | 3 | Yes | — |
| Schema & Data Type | 7 | Yes | — |
| Auth & Credentials | 3 | Yes | — |
| Connectivity & Network | 4 | 3 | `firewall_bypass_flag` |
| Data Quality | 8 | Yes | — |
| Configuration | 4 | Yes | — |
| Resource & Capacity | 2 | 1 | `storage_quota_fix` |
| Advanced / V3 | 4 | 3 | `bit_value_escalate` |
| **Total** | **35** | **32** | **3** |

> **Note:** The `STRATEGY_HANDLERS` dispatch table contains ~60+ keys in total because many strategies
> accept multiple alias names (the AI can phrase the same fix strategy differently across incidents).
> All aliases resolve to the same underlying handler function.
