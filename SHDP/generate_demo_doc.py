"""
generate_demo_doc.py
--------------------
Generates DataPulse_Demo_UseCases.docx at c:/mnt/user-data/outputs/
using python-docx.
"""
import os
from docx import Document
from docx.shared import Pt, RGBColor, Inches, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import copy

OUT_PATH = "c:/mnt/user-data/outputs/DataPulse_Demo_UseCases.docx"
os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)

doc = Document()

# ── Page margins (narrower for readability) ───────────────────────────────────
for section in doc.sections:
    section.top_margin    = Cm(2.2)
    section.bottom_margin = Cm(2.2)
    section.left_margin   = Cm(2.5)
    section.right_margin  = Cm(2.5)

# ── Colour palette ────────────────────────────────────────────────────────────
BRAND_BLUE   = RGBColor(0x1F, 0x49, 0x7D)   # dark navy
ACCENT_BLUE  = RGBColor(0x27, 0x80, 0xC8)   # medium blue
ACCENT_GREEN = RGBColor(0x1E, 0x8E, 0x4A)   # success green
ACCENT_RED   = RGBColor(0xC0, 0x39, 0x2B)   # error red
GREY         = RGBColor(0x55, 0x55, 0x55)
WHITE        = RGBColor(0xFF, 0xFF, 0xFF)
LIGHT_GREY   = RGBColor(0xF2, 0xF2, 0xF2)

# ── Helper utilities ──────────────────────────────────────────────────────────

def set_cell_bg(cell, hex_colour: str):
    """Set table cell background colour."""
    tc   = cell._tc
    tcPr = tc.get_or_add_tcPr()
    shd  = OxmlElement("w:shd")
    shd.set(qn("w:val"),   "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"),  hex_colour)
    tcPr.append(shd)


def add_page_break(doc):
    doc.add_page_break()


def heading1(doc, text, colour=BRAND_BLUE):
    p = doc.add_heading(text, level=1)
    run = p.runs[0] if p.runs else p.add_run(text)
    run.font.color.rgb = colour
    run.font.size = Pt(18)
    run.bold = True
    return p


def heading2(doc, text, colour=BRAND_BLUE):
    p = doc.add_heading(text, level=2)
    run = p.runs[0] if p.runs else p.add_run(text)
    run.font.color.rgb = colour
    run.font.size = Pt(14)
    run.bold = True
    return p


def heading3(doc, text, colour=GREY):
    p = doc.add_heading(text, level=3)
    run = p.runs[0] if p.runs else p.add_run(text)
    run.font.color.rgb = colour
    run.font.size = Pt(12)
    run.bold = True
    return p


def body(doc, text, bold=False, italic=False, colour=None):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold   = bold
    run.italic = italic
    run.font.size = Pt(10.5)
    if colour:
        run.font.color.rgb = colour
    return p


def bullet(doc, text, level=0):
    p = doc.add_paragraph(style="List Bullet")
    run = p.add_run(text)
    run.font.size = Pt(10.5)
    p.paragraph_format.left_indent = Inches(0.3 * (level + 1))
    return p


def code_block(doc, text):
    """Monospace grey box for error messages, scripts, JSON."""
    p = doc.add_paragraph()
    p.paragraph_format.left_indent  = Inches(0.3)
    p.paragraph_format.right_indent = Inches(0.3)
    # shade paragraph background via XML
    pPr  = p._p.get_or_add_pPr()
    shd  = OxmlElement("w:shd")
    shd.set(qn("w:val"),   "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"),  "F0F0F0")
    pPr.append(shd)
    run = p.add_run(text)
    run.font.name = "Courier New"
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)
    return p


def divider(doc):
    """Thin horizontal rule."""
    p = doc.add_paragraph()
    pPr = p._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"),   "single")
    bottom.set(qn("w:sz"),    "4")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "AAAAAA")
    pBdr.append(bottom)
    pPr.append(pBdr)
    return p


def label_value(doc, label, value):
    p = doc.add_paragraph()
    r1 = p.add_run(label + ": ")
    r1.bold = True
    r1.font.size = Pt(10.5)
    r2 = p.add_run(value)
    r2.font.size = Pt(10.5)
    return p


def add_table_header_row(table, headers, bg_hex="1F497D"):
    row = table.rows[0]
    for i, hdr in enumerate(headers):
        cell = row.cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        run = p.add_run(hdr)
        run.bold = True
        run.font.color.rgb = WHITE
        run.font.size = Pt(10)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_cell_bg(cell, bg_hex)


def add_table_row(table, values, shade=False):
    row = table.add_row()
    for i, val in enumerate(values):
        cell = row.cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        run = p.add_run(str(val))
        run.font.size = Pt(9.5)
        if shade:
            set_cell_bg(cell, "F7F9FC")
    return row


# ═══════════════════════════════════════════════════════════════════
# COVER PAGE
# ═══════════════════════════════════════════════════════════════════

# Spacer
for _ in range(6):
    doc.add_paragraph()

# Title
p_title = doc.add_paragraph()
p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = p_title.add_run("DataPulse")
run.bold = True
run.font.size = Pt(36)
run.font.color.rgb = BRAND_BLUE

p_title2 = doc.add_paragraph()
p_title2.alignment = WD_ALIGN_PARAGRAPH.CENTER
run2 = p_title2.add_run("Demo Use Case Reference")
run2.bold = True
run2.font.size = Pt(28)
run2.font.color.rgb = BRAND_BLUE

doc.add_paragraph()

# Subtitle
p_sub = doc.add_paragraph()
p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
run_sub = p_sub.add_run("4 ADF Pipeline Failure Scenarios & Automated Fixes")
run_sub.italic = True
run_sub.font.size = Pt(14)
run_sub.font.color.rgb = ACCENT_BLUE

doc.add_paragraph()
divider(doc)
doc.add_paragraph()

# Date & classification
p_date = doc.add_paragraph()
p_date.alignment = WD_ALIGN_PARAGRAPH.CENTER
run_d = p_date.add_run("April 17, 2026")
run_d.font.size = Pt(12)
run_d.font.color.rgb = GREY

p_class = doc.add_paragraph()
p_class.alignment = WD_ALIGN_PARAGRAPH.CENTER
run_c = p_class.add_run("Internal Use — Demo Material")
run_c.bold = True
run_c.font.size = Pt(11)
run_c.font.color.rgb = ACCENT_RED

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# PAGE 2 — INTRODUCTION
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Introduction")
divider(doc)

body(doc,
    "DataPulse is a self-healing Azure Data Factory (ADF) pipeline monitor that combines "
    "real-time failure detection with a four-agent AI chain to diagnose root causes, propose "
    "targeted fixes, obtain human approval, and execute automated remediation — all within "
    "a single integrated platform. The system is designed to reduce mean time to resolution "
    "(MTTR) for ADF pipeline failures from hours of manual log triage to under two minutes "
    "of supervised automation."
)

body(doc,
    "At its core, DataPulse operates a continuous event loop. When an ADF pipeline fails, "
    "Azure Monitor fires an alert webhook to the DataPulse /ingest endpoint. The Signal "
    "Fusion layer deduplicates concurrent alerts, assigns a severity priority, and enriches "
    "the event with live run details pulled from the ADF REST API (activity-level error "
    "messages, run IDs, duration). The enriched incident is then handed to a four-agent "
    "reasoning chain:"
)

bullet(doc, "RCA Agent — performs root cause analysis. It reads the error message, "
       "correlates it against dataflow scripts and dataset configurations, and produces "
       "a structured hypothesis with a confidence score and error category.")
bullet(doc, "Playbook Agent — maps the RCA output to a known fix strategy "
       "(e.g., date_format_patch, encoding_patch, schema_patch) and generates a "
       "human-readable fix proposal including a dry-run safety assessment.")
bullet(doc, "Human-in-the-Loop (HIL) — the fix proposal is surfaced to an operator "
       "via the DataPulse web UI. The operator can approve, reject, or request "
       "clarification before any change is made to ADF.")
bullet(doc, "Fix Executor — on approval, executes the fix by calling the ADF REST "
       "API directly (GET → modify → PUT back, strip etag, If-Match: *), then "
       "triggers a new pipeline run and polls until Succeeded or Failed.")

body(doc,
    "This document covers four concrete use cases that are demonstrated in the live demo. "
    "Use Cases 1 and 2 are historical examples (already resolved) included for context. "
    "Use Cases 3 and 4 — the Employee Onboarding date-format mismatch and the International "
    "Customers encoding mismatch — are the primary live demo scenarios and receive the most "
    "detailed treatment."
)

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# PAGE 3 — SUMMARY TABLE
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Use Case Summary")
divider(doc)

body(doc, "All four scenarios are deliberately injected failures. Each isolates one realistic "
     "class of ADF data pipeline bug.", italic=True, colour=GREY)
doc.add_paragraph()

cols = ["#", "Pipeline", "Real-world context", "Failure category", "Fix strategy", "Outcome"]
tbl  = doc.add_table(rows=1, cols=len(cols))
tbl.style = "Table Grid"

# Set column widths
widths = [Cm(0.7), Cm(3.6), Cm(4.2), Cm(3.0), Cm(3.2), Cm(2.2)]
for i, w in enumerate(widths):
    for cell in tbl.columns[i].cells:
        cell.width = w

add_table_header_row(tbl, cols)

rows_data = [
    ("1",
     "student_marks_pipeline",
     "Ingests student exam scores from CSV into SQL for grade reporting.",
     "Schema drift",
     "schema_patch",
     "Resolved ✓"),
    ("2",
     "employee_delimiter_pipeline",
     "Loads HR employee records; upstream system switched CSV delimiter from comma to pipe.",
     "CSV parse failure",
     "delimiter_patch",
     "Resolved ✓"),
    ("3",
     "employee_onboarding_pipeline",
     "Nightly new-hire ingestion from HR system; US-format dates misread as day/month.",
     "Date format mismatch",
     "date_format_patch",
     "Resolved ✓"),
    ("4",
     "international_customers_pipeline",
     "Customer records from Spain, France, Germany; accented names fail on encoding mismatch.",
     "Character encoding",
     "encoding_patch",
     "Resolved ✓"),
]

for i, row_vals in enumerate(rows_data):
    add_table_row(tbl, row_vals, shade=(i % 2 == 1))

doc.add_paragraph()
body(doc, "Note: Use Cases 1 and 2 are previously resolved historical examples. "
     "Use Cases 3 and 4 are the primary live demo scenarios.", italic=True, colour=GREY)

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# USE CASE 1 — STUDENT MARKS  (historical)
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Use Case 1 — Student Marks Pipeline")

p_note = doc.add_paragraph()
r = p_note.add_run("Previously resolved — shown here for completeness")
r.bold = True
r.font.color.rgb = ACCENT_RED
r.font.size = Pt(10.5)

divider(doc)

heading2(doc, "1. Pipeline Overview")
label_value(doc, "Pipeline name", "student_marks_pipeline")
label_value(doc, "Business purpose",
    "Ingests end-of-term student exam scores from CSV exports (generated by the "
    "learning management system) into the SQL reporting database for grade calculation "
    "and transcript generation.")
label_value(doc, "Source", "Azure Blob CSV — columns: student_id, subject_code, score, grade, exam_date")
label_value(doc, "Target table", "datapulse_db.dbo.student_marks")

heading2(doc, "2. How the Pipeline Was Built")
body(doc,
    "The source dataset pointed to a flat CSV with five fixed columns. The ADF Copy "
    "activity used a direct column mapping with no transformations — student_id, "
    "subject_code, score, grade, and exam_date were mapped one-to-one to the SQL sink. "
    "The pipeline ran on a weekly schedule triggered after each exam cycle.")

heading2(doc, "3. Why It Fails (the deliberate trap)")
body(doc,
    "The academic system added a new column — remarks — mid-semester without notifying "
    "the data team. Because the Copy activity had validateSchema: true and strict column "
    "mapping, the presence of an unmapped source column caused the activity to fail "
    "immediately with a schema drift error. This is a very common real-world scenario: "
    "upstream schema changes that are not communicated downstream.")

heading2(doc, "4. What the Error Looks Like")
code_block(doc,
    "StatusCode: UserErrorInvalidColumnMapping\n"
    'Message: "Column \'remarks\' in the source dataset has no mapping in the '
    'sink dataset. Update the column mapping or enable schema drift."\n'
    "Activity: CopyStudentMarks (Copy activity)\n"
    "Status: Failed")

heading2(doc, "5. How DataPulse Fixes It")
body(doc, "RCA Agent hypothesis (summarised):", bold=True)
body(doc,
    '"The pipeline failed because a new column remarks was introduced in the source CSV '
    'but the Copy activity has strict column mapping with validateSchema: true. '
    'Enabling allowSchemaDrift and removing the strict mapping will allow the pipeline '
    'to pass through unexpected columns without failing."')
bullet(doc, "Confidence: 94% — schema_drift category")
bullet(doc, "Strategy: schema_patch — enables allowSchemaDrift on the Copy activity")
bullet(doc, "Fix Executor: GET pipeline def → set allowSchemaDrift: true → PUT back → trigger → Succeeded")

heading2(doc, "6. Demo Talking Points")
bullet(doc, "Classic schema-drift failure. Upstream system added a column, nobody told the data team.")
bullet(doc, "DataPulse identifies it's a mapping constraint, not a data quality issue. Different root cause, different fix.")
bullet(doc, "One API call to enable schema drift, pipeline reruns, all rows land successfully.")

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# USE CASE 2 — EMPLOYEE DELIMITER  (historical)
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Use Case 2 — Employee Delimiter Pipeline")

p_note2 = doc.add_paragraph()
r2 = p_note2.add_run("Previously resolved — shown here for completeness")
r2.bold = True
r2.font.color.rgb = ACCENT_RED
r2.font.size = Pt(10.5)

divider(doc)

heading2(doc, "1. Pipeline Overview")
label_value(doc, "Pipeline name", "employee_delimiter_pipeline")
label_value(doc, "Business purpose",
    "Ingests employee master data — personal details, department assignments, "
    "and contract type — from HR system CSV exports into the employee directory SQL table.")
label_value(doc, "Source", "Azure Blob CSV — columns: emp_id, full_name, department, contract_type, start_date")
label_value(doc, "Target table", "datapulse_db.dbo.employee_directory")

heading2(doc, "2. How the Pipeline Was Built")
body(doc,
    "Source dataset was configured with columnDelimiter: ',' (comma). The pipeline used "
    "a Copy activity with direct mapping. No dataflow transformations were needed as the "
    "data was already clean. Ran on the first of each month.")

heading2(doc, "3. Why It Fails (the deliberate trap)")
body(doc,
    "The HR team migrated their export tool and the new version produces pipe-delimited "
    "files (|) without updating the ADF dataset configuration. Because the source still "
    "declares comma as the delimiter, each row is read as a single unparsed string — "
    "all five columns collapse into column 1, leaving columns 2–5 null. The SQL NOT NULL "
    "constraint on department then triggers a failure. This is an extremely common "
    "integration failure in organisations where the data team does not own the source system.")

heading2(doc, "4. What the Error Looks Like")
code_block(doc,
    "StatusCode: UserErrorColumnCountMismatch\n"
    'Message: "The column count of the source (1) does not match the expected '
    'column count (5). The delimiter may be incorrect."\n'
    "Activity: CopyEmployeeDirectory\n"
    "Status: Failed")

heading2(doc, "5. How DataPulse Fixes It")
body(doc, "RCA Agent hypothesis (summarised):", bold=True)
body(doc,
    '"Column count mismatch (1 vs. 5 expected) is the canonical signature of a delimiter '
    'mismatch. The source file uses pipe (|) but the dataset declares comma (,). '
    'Patching columnDelimiter to | on the source dataset will restore correct parsing."')
bullet(doc, "Confidence: 91% — csv_parse category")
bullet(doc, "Strategy: delimiter_patch — updates columnDelimiter on the source dataset")
bullet(doc, "Fix Executor: GET dataset def → set columnDelimiter to '|' → strip etag → PUT → trigger → Succeeded")

heading2(doc, "6. Demo Talking Points")
bullet(doc, "Single-character change in ADF dataset config. One bad field, entire pipeline down.")
bullet(doc, "RCA agent recognises column count 1/5 as the delimiter signature — very high specificity.")
bullet(doc, "Fix is reversible and non-destructive. DataPulse makes the patch, keeps an audit trail.")

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# USE CASE 3 — EMPLOYEE ONBOARDING  (MAIN DEMO)
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Use Case 3 — Employee Onboarding Pipeline")

p_main = doc.add_paragraph()
r_main = p_main.add_run("PRIMARY LIVE DEMO SCENARIO")
r_main.bold = True
r_main.font.color.rgb = ACCENT_GREEN
r_main.font.size = Pt(10.5)

divider(doc)

heading2(doc, "1. Pipeline Overview")
label_value(doc, "Pipeline name", "employee_onboarding_pipeline")
label_value(doc, "Dataflow name",  "employee_onboarding_df")
label_value(doc, "Business purpose",
    "Nightly ingestion of new-hire records from the HR system CSV export into the "
    "datapulse_db SQL database. The data feeds the onboarding dashboard used by "
    "HR Business Partners to track probation end dates and department allocations.")
label_value(doc, "Schedule", "Nightly — 02:00 UTC")
label_value(doc, "Source", "Azure Blob CSV (employee_onboarding_csv_ds) — employee_onboarding.csv")
label_value(doc, "Target table", "datapulse_db.dbo.employee_onboarding")

doc.add_paragraph()
body(doc, "Sample source CSV rows:", bold=True)
code_block(doc,
    "emp_id,emp_name,department,joining_date,probation_end\n"
    "E001,Sarah Johnson,Engineering,04/15/2026,07/15/2026\n"
    "E002,Michael Chen,Marketing,03/22/2026,06/22/2026\n"
    "E003,Priya Sharma,Finance,05/01/2026,08/01/2026\n"
    "E004,James Wilson,Engineering,04/30/2026,07/30/2026\n"
    "E005,Emma Davis,HR,05/10/2026,08/10/2026"
)

body(doc, "Target SQL schema:", bold=True)
code_block(doc,
    "CREATE TABLE dbo.employee_onboarding (\n"
    "    emp_id       VARCHAR(20)  NOT NULL PRIMARY KEY,\n"
    "    emp_name     VARCHAR(100) NOT NULL,\n"
    "    department   VARCHAR(50)  NOT NULL,\n"
    "    joining_date DATE         NOT NULL,\n"
    "    probation_end DATE        NOT NULL\n"
    ");"
)

heading2(doc, "2. How the Pipeline Was Built")
body(doc,
    "The pipeline uses a single-activity MappingDataFlow (employee_onboarding_df). "
    "The dataflow reads the source CSV (source1), passes rows through a Derived Column "
    "transformation (dateConversion), then writes to the SQL sink (sink1).")

body(doc, "Key dataflow scriptLines (abridged):", bold=True)
code_block(doc,
    "source(output(\n"
    "          emp_id as string,\n"
    "          emp_name as string,\n"
    "          department as string,\n"
    "          joining_date as string,\n"
    "          probation_end as string\n"
    "     ), allowSchemaDrift: true, validateSchema: false) ~> source1\n"
    "\n"
    "source1 derive(\n"
    "     joining_date  = toDate(trim(joining_date),  'dd/MM/yyyy'),\n"
    "     probation_end = toDate(trim(probation_end), 'dd/MM/yyyy')\n"
    ") ~> dateConversion\n"
    "\n"
    "dateConversion sink(..., truncate:true, mapColumn(\n"
    "     emp_id, emp_name, department, joining_date, probation_end\n"
    ")) ~> sink1"
)

bullet(doc, "Source dataset (employee_csv_ds): Blob CSV, comma-delimited, UTF-8, first row as header.")
bullet(doc, "Sink dataset (employee_sql_ds): Azure SQL — table dbo.employee_onboarding, truncate before insert.")
bullet(doc, "Date columns are read as string from CSV and cast to date inside the dataflow.")
bullet(doc, "The NOT NULL constraint on joining_date and probation_end is enforced at the SQL level.")

heading2(doc, "3. Why It Fails (the deliberate trap)")
body(doc,
    "The source CSV uses US-format dates: MM/dd/yyyy (e.g., 04/15/2026 = April 15, 2026). "
    "The dataflow's toDate call is hard-coded with the format pattern 'dd/MM/yyyy' — "
    "the European/international convention. When ADF applies toDate('04/15/2026', 'dd/MM/yyyy') "
    "it tries to parse day=04, month=15. Month 15 does not exist, so ADF's expression "
    "engine silently returns NULL rather than raising an immediate exception.")

body(doc,
    "This is a realistic failure mode: format strings are often copy-pasted from existing "
    "pipelines or documentation without being verified against the actual source. "
    "The bug is invisible until runtime because there is no static type checking on "
    "ADF DSL format patterns.")

heading2(doc, "4. What the Error Looks Like")
body(doc,
    "The pipeline does not fail at the transformation step — it fails downstream at the "
    "SQL sink when a NOT NULL column receives a NULL value. The surface error is a "
    "constraint violation, masking the upstream root cause:", bold=False)

doc.add_paragraph()
code_block(doc,
    "StatusCode: DFExecutorUserError\n"
    "Message: \"Job failed due to reason: at Sink 'sink1': Cannot insert the value NULL\n"
    "into column 'joining_date', table 'datapulse_db.dbo.employee_onboarding';\n"
    "column does not allow nulls. INSERT fails.\"\n"
    "\n"
    "Activity: Data flow1 (ExecuteDataFlow)\n"
    "Pipeline: employee_onboarding_pipeline\n"
    "Status: Failed"
)

body(doc,
    "A junior engineer reading this error would likely attempt null_handling_patch — "
    "adding a COALESCE or default value. That would silence the SQL error but write "
    "bad dates (or blanks) into the database, corrupting the onboarding records. "
    "DataPulse's RCA agent traces the NULL back to its source: the silent toDate() "
    "parse failure in the dataflow.")

doc.add_paragraph()
body(doc, "What Azure Monitor sends to /ingest:", bold=True)
code_block(doc,
    '{\n'
    '  "pipeline_name": "employee_onboarding_pipeline",\n'
    '  "run_id": "abc123...",\n'
    '  "status": "Failed",\n'
    '  "error_message": "Cannot insert the value NULL into column \'joining_date\'...",\n'
    '  "error_code": "DFExecutorUserError",\n'
    '  "platform_hint": "ADF"\n'
    '}'
)

heading2(doc, "5. How DataPulse Fixes It")

body(doc, "RCA Agent hypothesis:", bold=True)
p_quote = doc.add_paragraph()
p_quote.paragraph_format.left_indent = Inches(0.4)
r_q = p_quote.add_run(
    '"The pipeline failed at sink1 because the upstream dataflow transformation '
    "toDate(trim(joining_date), 'dd/MM/yyyy') returned NULL for at least one row, "
    'and that NULL was then inserted into datapulse_db.dbo.employee_onboarding.joining_date, '
    "which is NOT NULL. This is a silent upstream parse failure caused by a format-string "
    "mismatch: the source CSV uses MM/dd/yyyy (US format) but the dataflow specifies "
    "dd/MM/yyyy (European format). The correct fix is to change the format pattern in "
    "the dataflow, not to add null handling at the sink.\""
)
r_q.italic = True
r_q.font.size = Pt(10.5)
r_q.font.color.rgb = GREY

doc.add_paragraph()
bullet(doc, "Confidence: 98%")
bullet(doc, "Error category: data_quality")
bullet(doc, "Proposed strategy: date_format_patch")
bullet(doc, "Dry-run assessment: safe — dataflow PUT is non-destructive; pipeline uses truncate:true so no duplicate rows")

doc.add_paragraph()
body(doc, "Fix Executor — step-by-step:", bold=True)

steps = [
    "GET /dataflows/employee_onboarding_df via ADF REST API (management.azure.com, api-version=2018-06-01). "
    "Retrieves full scriptLines array.",
    "Scan scriptLines for the toDate format pattern 'dd/MM/yyyy'. Identify all matching lines "
    "(joining_date and probation_end derive calls).",
    "Replace each occurrence: 'dd/MM/yyyy' → 'MM/dd/yyyy'.",
    "Pop the etag field from the response body (ADF returns 412 Precondition Failed if etag is present).",
    "PUT the modified dataflow body back to ADF with headers: Authorization: Bearer <token>, "
    "Content-Type: application/json, If-Match: * (unconditional overwrite).",
    "POST to /pipelines/employee_onboarding_pipeline/createRun — triggers a new pipeline run.",
    "Poll GET /pipelineruns/{run_id} every 15 seconds, up to 20 attempts (5 minutes).",
    "On status = Succeeded: mark incident RESOLVED. All 5 rows land in SQL with correct dates "
    "(e.g., joining_date = 2026-04-15, not NULL).",
]
for i, step in enumerate(steps, 1):
    p = doc.add_paragraph(style="List Number")
    p.paragraph_format.left_indent = Inches(0.4)
    run = p.add_run(step)
    run.font.size = Pt(10.5)

doc.add_paragraph()
body(doc, "Post-fix validation:", bold=True)
code_block(doc,
    "Pipeline run status: Succeeded\n"
    "Rows written to dbo.employee_onboarding: 5\n"
    "joining_date sample: 2026-04-15 (E001 Sarah Johnson) ✓\n"
    "probation_end sample: 2026-07-15 (E001 Sarah Johnson) ✓\n"
    "NULL violations: 0"
)

heading2(doc, "6. Demo Talking Points")
bullet(doc,
    "\"Watch — the pipeline fails with a cryptic SQL NULL error. A human engineer "
    "would spend 30 minutes figuring out the real cause.\"")
bullet(doc,
    "\"DataPulse pulls the dataflow script, spots the toDate call with the wrong format, "
    "traces the NULL back to the upstream parse failure. 98% confidence.\"")
bullet(doc,
    "\"I approve. The Fix Executor patches the dataflow via ADF REST API, reruns "
    "the pipeline, polls for success.\"")
bullet(doc,
    "\"60 seconds later — green. All 5 employees in SQL with correct joining dates. "
    "Zero manual log triage.\"")

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# USE CASE 4 — INTERNATIONAL CUSTOMERS  (second main demo)
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Use Case 4 — International Customers Pipeline")

p_main4 = doc.add_paragraph()
r_main4 = p_main4.add_run("SECOND LIVE DEMO SCENARIO")
r_main4.bold = True
r_main4.font.color.rgb = ACCENT_GREEN
r_main4.font.size = Pt(10.5)

divider(doc)

heading2(doc, "1. Pipeline Overview")
label_value(doc, "Pipeline name", "international_customers_pipeline")
label_value(doc, "Business purpose",
    "Loads customer records from international regional offices (Spain, France, Germany) "
    "into the centralised SQL reporting database. Customer names frequently contain "
    "non-ASCII accented characters — José, Núñez, François, Müller — that are standard "
    "in those locales. The table feeds the customer analytics and CRM reporting dashboards.")
label_value(doc, "Source",
    "Azure Blob CSV (international_csv_ds) — UTF-8 encoded. "
    "Columns: customer_id, customer_name, city, country")
label_value(doc, "Target table", "datapulse_db.dbo.international_customers (NVARCHAR columns)")

doc.add_paragraph()
body(doc, "Sample source CSV rows:", bold=True)
code_block(doc,
    "customer_id,customer_name,city,country\n"
    "CUST001,José García,Madrid,Spain\n"
    "CUST002,Sofía Núñez,Barcelona,Spain\n"
    "CUST003,François Dubois,Paris,France\n"
    "CUST004,Hans Müller,Munich,Germany\n"
    "CUST005,Élise Morel,Lyon,France"
)

body(doc, "Target SQL schema:", bold=True)
code_block(doc,
    "CREATE TABLE dbo.international_customers (\n"
    "    customer_id   VARCHAR(20)   NOT NULL PRIMARY KEY,\n"
    "    customer_name NVARCHAR(150) NOT NULL,\n"
    "    city          NVARCHAR(100) NOT NULL,\n"
    "    country       VARCHAR(50)   NOT NULL,\n"
    "    CONSTRAINT chk_name_no_garbled\n"
    "        CHECK (customer_name NOT LIKE '%Ã%' AND customer_name NOT LIKE '%Â%')\n"
    ");"
)

heading2(doc, "2. How the Pipeline Was Built")
body(doc,
    "The pipeline uses a Copy activity reading from the Azure Blob CSV dataset "
    "(international_csv_ds) and writing to the SQL sink. The CSV files are produced "
    "by the regional CRM exports in UTF-8 encoding. The ADF dataset was originally "
    "configured correctly, but during a routine dataset reconfiguration the encodingName "
    "property was inadvertently changed to 'Windows-1252' (a legacy Western European "
    "encoding used by older Office tools).")

bullet(doc, "Source dataset: international_csv_ds — Blob CSV, comma-delimited.")
bullet(doc, "encodingName on dataset: Windows-1252 (incorrect — should be UTF-8).")
bullet(doc, "Sink: dbo.international_customers with NVARCHAR columns and a CHECK constraint "
       "that rejects mojibake artifacts (Ã, Â sequences).")
bullet(doc, "No dataflow — pure Copy activity.")

heading2(doc, "3. Why It Fails (the deliberate trap)")
body(doc,
    "UTF-8 encodes characters like é (U+00E9) as the two-byte sequence 0xC3 0xA9. "
    "When ADF reads those bytes using the Windows-1252 codepage, it interprets "
    "0xC3 as 'Ã' and 0xA9 as '©', producing 'JosÃ©' instead of 'José'. This "
    "corrupted output (mojibake) then hits the CHECK constraint chk_name_no_garbled "
    "which explicitly blocks strings containing 'Ã', causing the insert to fail.")

body(doc,
    "This is a pervasive real-world problem wherever data flows between systems with "
    "different default encodings. It is especially common in organisations that have "
    "migrated from on-premises systems (often Windows-1252) to cloud-native UTF-8 "
    "storage. The error message points at the constraint, not the encoding — "
    "making the true root cause non-obvious.")

heading2(doc, "4. What the Error Looks Like")
code_block(doc,
    "StatusCode: DFExecutorUserError\n"
    'Message: "Failed to read source file. Encoding error: cannot decode byte 0xc3\n'
    "in position 12: invalid continuation byte. The file encoding may not match\n"
    'the dataset encodingName configuration."\n'
    "\n"
    "  — OR, if silent decode produces mojibake —\n"
    "\n"
    'Message: "The INSERT statement conflicted with the CHECK constraint\n'
    "'chk_name_no_garbled'. The conflict occurred in database 'datapulse_db',\n"
    "table 'dbo.international_customers', column 'customer_name'.\"\n"
    "\n"
    "Activity: CopyInternationalCustomers (Copy activity)\n"
    "Pipeline: international_customers_pipeline\n"
    "Status: Failed"
)

body(doc,
    "The byte 0xC3 is the first byte of a two-byte UTF-8 sequence. Windows-1252 does "
    "not recognise continuation bytes, so it either raises a decode error outright or "
    "replaces each byte with its Windows-1252 equivalent, producing garbled output. "
    "The CHECK constraint acts as a safety net — but without it, corrupted names would "
    "silently enter the database.")

heading2(doc, "5. How DataPulse Fixes It")

body(doc, "RCA Agent hypothesis:", bold=True)
p_quote4 = doc.add_paragraph()
p_quote4.paragraph_format.left_indent = Inches(0.4)
r_q4 = p_quote4.add_run(
    '"The source file is UTF-8 encoded (evidenced by the 0xC3 byte sequence, which is '
    "the UTF-8 high-byte for two-byte accented characters common in Spanish, French, "
    "and German). The dataset typeProperties.encodingName is configured as Windows-1252, "
    "causing byte decoding to fail on rows containing accented characters. "
    "The fix is to update encodingName on the source dataset to UTF-8. "
    'This is a safe, non-destructive configuration change."'
)
r_q4.italic = True
r_q4.font.size = Pt(10.5)
r_q4.font.color.rgb = GREY

doc.add_paragraph()
bullet(doc, "Confidence: 95%")
bullet(doc, "Error category: encoding_mismatch")
bullet(doc, "Proposed strategy: encoding_patch")
bullet(doc, "Dry-run assessment: safe — dataset PUT is non-destructive; no data modified until pipeline reruns")

doc.add_paragraph()
body(doc, "Fix Executor — step-by-step:", bold=True)

steps4 = [
    "GET /datasets/international_csv_ds via ADF REST API. Reads current dataset JSON including "
    "typeProperties.encodingName (currently 'Windows-1252').",
    "Log before-value: encodingName = 'Windows-1252'.",
    "Pop etag from response body.",
    "Set body['properties']['typeProperties']['encodingName'] = 'UTF-8'.",
    "PUT modified dataset body back to ADF with If-Match: * header (unconditional overwrite). "
    "Confirm HTTP 200.",
    "GET dataset again to verify: confirm encodingName is now 'UTF-8' (post-PUT verification).",
    "POST to /pipelines/international_customers_pipeline/createRun — triggers new run.",
    "Poll GET /pipelineruns/{run_id} every 15 seconds, up to 20 attempts.",
    "On status = Succeeded: all customer rows load correctly. José, Núñez, François, Müller — "
    "all names intact, CHECK constraint passes, incident marked RESOLVED.",
]
for i, step in enumerate(steps4, 1):
    p = doc.add_paragraph(style="List Number")
    p.paragraph_format.left_indent = Inches(0.4)
    run = p.add_run(step)
    run.font.size = Pt(10.5)

doc.add_paragraph()
body(doc, "Post-fix validation:", bold=True)
code_block(doc,
    "Pipeline run status: Succeeded\n"
    "Rows written to dbo.international_customers: 5\n"
    "customer_name sample: 'José García' (CUST001) ✓\n"
    "customer_name sample: 'François Dubois' (CUST003) ✓\n"
    "customer_name sample: 'Hans Müller' (CUST004) ✓\n"
    "CHECK constraint violations: 0\n"
    "Encoding errors: 0"
)

heading2(doc, "6. Demo Talking Points")
bullet(doc,
    "\"Now a completely different failure mode — encoding. Real companies hit this "
    "constantly with international data.\"")
bullet(doc,
    "\"Source is UTF-8, dataset's configured as Windows-1252. Multi-byte characters "
    "can't decode. Pipeline dies at the first accented name.\"")
bullet(doc,
    "\"DataPulse identifies the encoding mismatch, proposes encoding_patch at 95% "
    "confidence. Approve.\"")
bullet(doc,
    "\"Handler updates encodingName to UTF-8 via ADF REST API, reruns. All customer "
    "names intact — José, Núñez, Müller, François. Zero data corruption.\"")

add_page_break(doc)


# ═══════════════════════════════════════════════════════════════════
# APPENDIX — FIX STRATEGY LIBRARY
# ═══════════════════════════════════════════════════════════════════

heading1(doc, "Appendix — Fix Strategy Library (Relevant Excerpts)")
divider(doc)

body(doc,
    "The following fix strategies are used across the four use cases in this document. "
    "DataPulse's Playbook Agent selects the appropriate strategy based on the RCA "
    "Agent's error category and confidence score.", italic=True, colour=GREY)

doc.add_paragraph()

strategies = [
    ("schema_patch",
     "data_quality / schema_drift",
     "Enables allowSchemaDrift on a Copy or DataFlow activity so unexpected source columns "
     "are passed through without causing a mapping failure. Used when upstream schema "
     "evolves without notice."),
    ("delimiter_patch",
     "csv_parse",
     "Updates the columnDelimiter property on the source ADF dataset. Applied when the "
     "upstream CSV export tool changes its delimiter character (e.g., comma → pipe) without "
     "coordinating with the data team."),
    ("date_format_patch",
     "data_quality",
     "Modifies the format string inside a toDate() or toTimestamp() call in a MappingDataFlow "
     "scriptLine. Applied when the source date format (e.g., MM/dd/yyyy) does not match the "
     "format hard-coded in the dataflow (e.g., dd/MM/yyyy), causing silent NULL returns."),
    ("encoding_patch",
     "encoding_mismatch",
     "Changes the encodingName property on the ADF source dataset (e.g., Windows-1252 → UTF-8). "
     "Applied when the source file's actual byte encoding differs from what the dataset declares, "
     "causing decode failures or mojibake corruption on multi-byte characters."),
]

tbl2  = doc.add_table(rows=1, cols=3)
tbl2.style = "Table Grid"
tbl2.columns[0].width = Cm(3.8)
tbl2.columns[1].width = Cm(3.5)
tbl2.columns[2].width = Cm(9.5)

add_table_header_row(tbl2, ["Strategy", "Error category", "Description"])

for i, (name, cat, desc) in enumerate(strategies):
    row = tbl2.add_row()
    # Strategy name
    row.cells[0].text = ""
    r_n = row.cells[0].paragraphs[0].add_run(name)
    r_n.bold = True
    r_n.font.name = "Courier New"
    r_n.font.size = Pt(9.5)
    # Category
    row.cells[1].text = ""
    r_c = row.cells[1].paragraphs[0].add_run(cat)
    r_c.font.size = Pt(9.5)
    r_c.italic = True
    # Description
    row.cells[2].text = ""
    r_d = row.cells[2].paragraphs[0].add_run(desc)
    r_d.font.size = Pt(9.5)
    if i % 2 == 1:
        for cell in row.cells:
            set_cell_bg(cell, "F7F9FC")

doc.add_paragraph()
body(doc,
    "All strategy handlers operate via the ADF REST API (management.azure.com, api-version=2018-06-01) "
    "using ClientSecretCredential (Service Principal). Every PUT operation strips the etag field "
    "and sends If-Match: * to perform an unconditional overwrite. Fix operations are logged to the "
    "DataPulse audit trail and the originating incident is updated with the resolution details.",
    colour=GREY)


# ── Save ─────────────────────────────────────────────────────────────────────
doc.save(OUT_PATH)
print(f"Saved: {OUT_PATH}")
