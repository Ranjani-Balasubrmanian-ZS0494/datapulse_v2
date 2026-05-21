"""
Generate DataPulse TDD v3.0 as a professionally formatted .docx file.
"""

from docx import Document
from docx.shared import Pt, RGBColor, Inches, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import copy

OUTPUT_PATH = r"c:\Users\Ranjani.bala\Desktop\hackfest\SHDP\DataPulse_TDD_v3_final.docx"

# ── colour palette ────────────────────────────────────────────────────────────
BRAND_BLUE   = RGBColor(0x1F, 0x4E, 0x79)   # dark blue – headings
ACCENT_BLUE  = RGBColor(0x2E, 0x75, 0xB6)   # mid blue  – H2
LIGHT_BLUE   = RGBColor(0xBD, 0xD7, 0xEE)   # table header fill
WHITE        = RGBColor(0xFF, 0xFF, 0xFF)
DARK_GREY    = RGBColor(0x26, 0x26, 0x26)
MID_GREY     = RGBColor(0x59, 0x59, 0x59)
CODE_GREY    = RGBColor(0xF2, 0xF2, 0xF2)


# ── helpers ───────────────────────────────────────────────────────────────────

def set_cell_bg(cell, hex_color: str):
    """Set table-cell background via XML shading."""
    tc   = cell._tc
    tcPr = tc.get_or_add_tcPr()
    shd  = OxmlElement("w:shd")
    shd.set(qn("w:val"),   "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"),  hex_color)
    tcPr.append(shd)


def set_cell_borders(table):
    """Add thin borders to every cell in *table*."""
    for row in table.rows:
        for cell in row.cells:
            tc   = cell._tc
            tcPr = tc.get_or_add_tcPr()
            tcBorders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
                border = OxmlElement(f"w:{side}")
                border.set(qn("w:val"),   "single")
                border.set(qn("w:sz"),    "4")
                border.set(qn("w:space"), "0")
                border.set(qn("w:color"), "BFBFBF")
                tcBorders.append(border)
            tcPr.append(tcBorders)


def add_header_footer(doc):
    """Add 'DataPulse TDD v3.0' header and page-number footer to every section."""
    section = doc.sections[0]

    # ── header ────────────────────────────────────────────────────────────────
    header  = section.header
    hp      = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    hp.clear()
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = hp.add_run("DataPulse  |  Technical Design Document  v3.0")
    run.font.size   = Pt(9)
    run.font.color.rgb = MID_GREY
    run.font.italic = True

    # thin bottom border on header paragraph
    pPr = hp._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"),   "single")
    bottom.set(qn("w:sz"),    "4")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "2E75B6")
    pBdr.append(bottom)
    pPr.append(pBdr)

    # ── footer ────────────────────────────────────────────────────────────────
    footer = section.footer
    fp     = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    fp.clear()
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER

    fp.add_run("DataPulse — Self-Healing Data Pipeline    |    Page ").font.size = Pt(9)

    # PAGE field
    fld = OxmlElement("w:fldChar")
    fld.set(qn("w:fldCharType"), "begin")
    fp._p.append(fld)
    instrText = OxmlElement("w:instrText")
    instrText.text = " PAGE "
    fp._p.append(instrText)
    fld2 = OxmlElement("w:fldChar")
    fld2.set(qn("w:fldCharType"), "end")
    fp._p.append(fld2)

    run2 = fp.add_run("    |    Confidential — Internal Use Only")
    run2.font.size  = Pt(9)
    run2.font.color.rgb = MID_GREY


def style_heading1(para, text):
    para.clear()
    para.style = "Heading 1"
    run = para.add_run(text)
    run.font.color.rgb = WHITE
    run.font.bold      = True
    run.font.size      = Pt(14)
    pPr  = para._p.get_or_add_pPr()
    shd  = OxmlElement("w:shd")
    shd.set(qn("w:val"),   "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"),  "1F4E79")
    pPr.append(shd)
    para.paragraph_format.space_before = Pt(18)
    para.paragraph_format.space_after  = Pt(6)
    para.paragraph_format.left_indent  = Pt(8)


def add_h1(doc, text):
    p = doc.add_paragraph()
    style_heading1(p, text)
    return p


def add_h2(doc, text):
    p = doc.add_paragraph(style="Heading 2")
    p.clear()
    run = p.add_run(text)
    run.font.color.rgb = ACCENT_BLUE
    run.font.bold      = True
    run.font.size      = Pt(12)
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after  = Pt(4)
    return p


def add_h3(doc, text):
    p = doc.add_paragraph(style="Heading 3")
    p.clear()
    run = p.add_run(text)
    run.font.color.rgb = BRAND_BLUE
    run.font.bold      = True
    run.font.size      = Pt(11)
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after  = Pt(2)
    return p


def add_body(doc, text, bold_phrases=None):
    """Add a normal paragraph.  bold_phrases = list of strings to embolden."""
    if bold_phrases:
        p = doc.add_paragraph()
        # naive split – highlight each bold phrase
        remaining = text
        for phrase in bold_phrases:
            idx = remaining.find(phrase)
            if idx == -1:
                continue
            if idx > 0:
                r = p.add_run(remaining[:idx])
                r.font.size = Pt(10)
            r2 = p.add_run(phrase)
            r2.bold = True
            r2.font.size = Pt(10)
            remaining = remaining[idx + len(phrase):]
        if remaining:
            r3 = p.add_run(remaining)
            r3.font.size = Pt(10)
    else:
        p = doc.add_paragraph(text)
        for run in p.runs:
            run.font.size = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    return p


def add_bullet(doc, text, level=0):
    p = doc.add_paragraph(style="List Bullet")
    p.clear()
    run = p.add_run(text)
    run.font.size = Pt(10)
    p.paragraph_format.left_indent  = Inches(0.25 * (level + 1))
    p.paragraph_format.space_after  = Pt(2)
    return p


def add_numbered(doc, text, level=0):
    p = doc.add_paragraph(style="List Number")
    p.clear()
    run = p.add_run(text)
    run.font.size = Pt(10)
    p.paragraph_format.left_indent = Inches(0.25 * (level + 1))
    p.paragraph_format.space_after = Pt(2)
    return p


def add_code_block(doc, lines):
    """Render a list of strings as a shaded monospace block."""
    for line in lines:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent  = Inches(0.4)
        p.paragraph_format.space_before = Pt(1)
        p.paragraph_format.space_after  = Pt(1)
        run = p.add_run(line)
        run.font.name  = "Courier New"
        run.font.size  = Pt(9)
        run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)
        # shaded paragraph background (approximated via highlight — Word does not
        # support paragraph shading natively through python-docx, so we use a
        # workaround via XML)
        pPr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"),   "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"),  "F2F2F2")
        pPr.append(shd)


def add_table(doc, headers, rows, col_widths=None):
    """
    Add a styled table.
    headers : list[str]
    rows    : list[list[str]]
    col_widths : list[float] in inches (optional)
    """
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.LEFT

    # header row
    hdr_row = table.rows[0]
    for i, h in enumerate(headers):
        cell = hdr_row.cells[i]
        set_cell_bg(cell, "1F4E79")
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p    = cell.paragraphs[0]
        p.clear()
        run  = p.add_run(h)
        run.bold           = True
        run.font.color.rgb = WHITE
        run.font.size      = Pt(9)
        p.alignment        = WD_ALIGN_PARAGRAPH.CENTER

    # data rows
    for r_idx, row_data in enumerate(rows):
        row_obj = table.rows[r_idx + 1]
        fill    = "EBF3FB" if r_idx % 2 == 0 else "FFFFFF"
        for c_idx, cell_text in enumerate(row_data):
            cell = row_obj.cells[c_idx]
            set_cell_bg(cell, fill)
            p    = cell.paragraphs[0]
            p.clear()
            run  = p.add_run(str(cell_text))
            run.font.size = Pt(9)

    set_cell_borders(table)

    # column widths
    if col_widths:
        for row_obj in table.rows:
            for c_idx, w in enumerate(col_widths):
                row_obj.cells[c_idx].width = Inches(w)

    doc.add_paragraph()   # spacing after table
    return table


def page_break(doc):
    doc.add_page_break()


# ═══════════════════════════════════════════════════════════════════════════════
# BUILD DOCUMENT
# ═══════════════════════════════════════════════════════════════════════════════

def build_document():
    doc = Document()

    # ── page margins ──────────────────────────────────────────────────────────
    for section in doc.sections:
        section.top_margin    = Cm(2.5)
        section.bottom_margin = Cm(2.5)
        section.left_margin   = Cm(2.8)
        section.right_margin  = Cm(2.8)

    add_header_footer(doc)

    # =========================================================================
    # COVER PAGE
    # =========================================================================
    doc.add_paragraph()
    doc.add_paragraph()
    doc.add_paragraph()

    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title_p.add_run("DataPulse")
    tr.font.size      = Pt(36)
    tr.font.bold      = True
    tr.font.color.rgb = BRAND_BLUE

    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sr = sub_p.add_run("Self-Healing Data Pipeline")
    sr.font.size      = Pt(22)
    sr.font.color.rgb = ACCENT_BLUE

    doc.add_paragraph()

    tdd_p = doc.add_paragraph()
    tdd_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr2 = tdd_p.add_run("Technical Design Document  v3.0")
    tr2.font.size      = Pt(16)
    tr2.font.bold      = True
    tr2.font.color.rgb = DARK_GREY

    doc.add_paragraph()

    meta_rows = [
        ("Date",    "April 2026"),
        ("Version", "3.0.0"),
        ("Status",  "Final"),
    ]
    meta_table = doc.add_table(rows=len(meta_rows), cols=2)
    meta_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, (k, v) in enumerate(meta_rows):
        cells = meta_table.rows[i].cells
        set_cell_bg(cells[0], "1F4E79")
        cells[0].width = Inches(1.5)
        cells[1].width = Inches(2.5)
        kp = cells[0].paragraphs[0]
        kp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        kr = kp.add_run(k)
        kr.bold = True; kr.font.color.rgb = WHITE; kr.font.size = Pt(10)
        vp = cells[1].paragraphs[0]
        vr = vp.add_run(v)
        vr.font.size = Pt(10)
    set_cell_borders(meta_table)

    page_break(doc)

    # =========================================================================
    # TABLE OF CONTENTS  (static list — auto-TOC requires macro invocation)
    # =========================================================================
    add_h1(doc, "Table of Contents")
    toc_entries = [
        ("1",  "Executive Summary"),
        ("2",  "System Architecture"),
        ("3",  "Data Models"),
        ("4",  "API Reference"),
        ("5",  "Agent Design"),
        ("6",  "Fix Executor"),
        ("7",  "Chat HIL System"),
        ("8",  "Experience Store"),
        ("9",  "Data Validation Layer"),
        ("10", "Frontend Architecture"),
        ("11", "Security & Configuration"),
        ("12", "V3 Changes from V2"),
        ("13", "Deployment"),
    ]
    for num, title in toc_entries:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.3)
        p.paragraph_format.space_after = Pt(3)
        r1 = p.add_run(f"Section {num}  —  ")
        r1.font.size      = Pt(10)
        r1.font.color.rgb = MID_GREY
        r2 = p.add_run(title)
        r2.font.size      = Pt(10)
        r2.font.bold      = True
        r2.font.color.rgb = BRAND_BLUE

    page_break(doc)

    # =========================================================================
    # SECTION 1 — EXECUTIVE SUMMARY
    # =========================================================================
    add_h1(doc, "Section 1  —  Executive Summary")
    add_body(doc,
        "DataPulse is an AI-powered, self-healing pipeline monitoring platform built on top of "
        "Azure Data Factory (ADF). When an ADF pipeline fails, DataPulse automatically:"
    )
    steps = [
        "Receives the failure alert via Azure Monitor webhook.",
        "Enriches it with real ADF run logs using the Azure Data Factory REST API.",
        "Runs 4 AI agents in sequence to diagnose and propose a fix.",
        "Presents the diagnosis and proposed fix to an engineer via a Chat HIL (Human-in-the-Loop) interface.",
        "After engineer approval, executes the fix automatically using the ADF REST API.",
        "Validates the fix by polling the new pipeline run.",
        "Learns from every outcome and stores it in an Experience Store for future incidents.",
    ]
    for s in steps:
        add_numbered(doc, s)

    doc.add_paragraph()
    add_h2(doc, "What's New in Version 3.0")
    v3_features = [
        "Pre-Validation Layer — bad rows quarantined before reaching ADF.",
        "Chat HIL System — conversational negotiation replaces binary approve/reject.",
        "Experience Store — past resolutions injected into Agent 2 & 3 prompts.",
        "Fix Rules Engine — recurring patterns auto-approved without HIL.",
        "Cross-Pipeline Correlation — shared source failures grouped automatically.",
        "Automated Delimiter Adjustment — try-all-candidates loop with quoteChar rescue.",
        "Analytics Dashboard — MTTR, error categories, fix strategy success rates.",
    ]
    for f in v3_features:
        add_bullet(doc, f)

    page_break(doc)

    # =========================================================================
    # SECTION 2 — SYSTEM ARCHITECTURE
    # =========================================================================
    add_h1(doc, "Section 2  —  System Architecture")

    add_h2(doc, "2.1  High-Level Architecture Flow")
    flow = [
        "Azure Data Factory",
        "  ↓  pipeline failure",
        "Azure Monitor  (metric alert)",
        "  ↓  POST /ingest",
        "DataPulse FastAPI Backend",
        "  ↓  DataValidator  →  quarantine bad rows",
        "Agent 0 — Pre-Validation",
        "  ↓",
        "Agent 1 — Signal Fusion  (dedup + priority)",
        "  ↓",
        "Agent 2 — Root Cause Analysis",
        "  ↓",
        "Agent 3 — Playbook Selection",
        "  ↓  AWAITING_HIL  ──────────────────────────────┐",
        "                                                  │ Engineer opens Chat HIL",
        "                                                  │ (conversational negotiation)",
        "  ↓  POST /hil/decision {approve}  ◄─────────────┘",
        "Fix Executor  (32 strategies)",
        "  ↓",
        "ADF REST API  (GET/PUT dataset, trigger run)",
        "  ↓",
        "Post-Fix Validation  (poll every 15 s, up to 20 attempts)",
        "  ↓",
        "Experience Store  (save outcome + lessons learned)",
    ]
    add_code_block(doc, flow)

    add_h2(doc, "2.2  Technology Stack")
    tech_headers = ["Layer", "Technology", "Version / Notes"]
    tech_rows = [
        ("Backend Runtime",        "Python",                     "3.14"),
        ("Web Framework",          "FastAPI",                    "0.115"),
        ("ORM",                    "SQLAlchemy",                 "2.0"),
        ("AI Model",               "OpenAI GPT-4o",              "temperature=0.2, response_format=json_object"),
        ("Database",               "Azure SQL Server",           "pyodbc, ODBC Driver 17"),
        ("ADF SDK",                "azure-mgmt-datafactory",     "9.2.0"),
        ("Azure Identity",         "azure-identity",             "1.25.2"),
        ("Frontend Framework",     "React",                      "18"),
        ("Build Tool",             "Vite",                       "5.4"),
        ("Routing",                "React Router",               "v6"),
        ("CSS Framework",          "Tailwind CSS",               "latest"),
        ("Real-Time",              "FastAPI WebSocket",          "starlette"),
        ("HTTP Client",            "httpx",                      "SSL bypass for corporate proxy"),
    ]
    add_table(doc, tech_headers, tech_rows, col_widths=[2.0, 2.2, 2.8])

    add_h2(doc, "2.3  Backend Component List")
    comp_headers = ["Module / File", "Responsibility"]
    comp_rows = [
        ("main.py",                        "FastAPI app, CORS, startup, health check, WebSocket endpoints"),
        ("agents.py",                      "4 AI agents: Signal Fusion, Pre-Validation, RCA, Playbook"),
        ("fix_executor.py",                "Fix strategy dispatch — 32 strategies"),
        ("adf_client.py",                  "ADF REST API: get_dataset, put_dataset, fetch_pipeline_definition, fetch_run_details"),
        ("models.py",                      "SQLAlchemy ORM — 6 tables"),
        ("validator.py",                   "Pre-ingestion data quality validation"),
        ("chat_manager.py",                "Chat HIL session management + GPT-4o reproposal"),
        ("experience_store.py",            "Past resolution learning system"),
        ("fix_rules.py",                   "Auto-fix rule matching engine"),
        ("services/incident_service.py",   "Agent chain orchestration"),
        ("routers/ingest.py",              "POST /ingest webhook receiver"),
        ("routers/incidents.py",           "GET/DELETE incident endpoints"),
        ("routers/hil.py",                 "POST /hil/decision, POST /hil/chat, GET /hil/session"),
        ("routers/notifications.py",       "Notification read/list endpoints"),
        ("routers/rules.py",               "Fix rule CRUD + health endpoint"),
        ("routers/quarantine.py",          "Quarantine row management"),
        ("routers/analytics.py",           "Analytics aggregation endpoints"),
        ("ws_manager.py",                  "WebSocket connection manager"),
    ]
    add_table(doc, comp_headers, comp_rows, col_widths=[2.8, 4.2])

    page_break(doc)

    # =========================================================================
    # SECTION 3 — DATA MODELS
    # =========================================================================
    add_h1(doc, "Section 3  —  Data Models")
    add_body(doc, "DataPulse uses six Azure SQL tables managed via SQLAlchemy 2.0 ORM. "
                  "All primary keys are UUIDs generated server-side.")

    # ── shdp_incidents ────────────────────────────────────────────────────────
    add_h2(doc, "3.1  shdp_incidents  (core incident record)")
    inc_headers = ["Column", "Type", "Description"]
    inc_rows = [
        ("id",                      "UUID PK",      "Unique incident identifier"),
        ("platform_hint",           "VARCHAR",      "Source platform (e.g. azure_data_factory)"),
        ("pipeline_name",           "VARCHAR",      "ADF pipeline that failed"),
        ("run_id",                  "VARCHAR",      "ADF pipeline run ID"),
        ("error_message",           "TEXT",         "Raw error text from ADF"),
        ("error_code",              "VARCHAR",      "ADF error code (e.g. DelimitedTextMoreColumnsThanDefined)"),
        ("status",                  "VARCHAR",      "Lifecycle status (see below)"),
        ("priority",                "VARCHAR",      "P0–P3 assigned by Agent 1"),
        ("summary",                 "TEXT",         "One-line summary from Agent 1"),
        ("rca_hypothesis",          "TEXT",         "Root cause explanation from Agent 2"),
        ("rca_confidence",          "FLOAT",        "Confidence score 0.0–1.0"),
        ("rca_evidence",            "JSON",         "List of evidence strings"),
        ("rca_error_category",      "VARCHAR",      "Category (data_quality / connection_failure / etc.)"),
        ("fix_strategy",            "VARCHAR",      "Snake_case strategy key"),
        ("fix_steps",               "JSON",         "Ordered list of fix steps"),
        ("fix_instructions",        "TEXT",         "Markdown instructions for engineer"),
        ("dry_run_result",          "VARCHAR",      "pass / fail / unknown"),
        ("dry_run_reasoning",       "TEXT",         "Explanation of dry-run assessment"),
        ("engineer_email",          "VARCHAR",      "Approving engineer"),
        ("decision",                "VARCHAR",      "approve / reject"),
        ("decided_at",              "DATETIME",     "Timestamp of HIL decision"),
        ("agent_log",               "JSON",         "Array of audit log entries"),
        ("post_fix_run_id",         "VARCHAR",      "ADF run ID of post-fix pipeline"),
        ("post_fix_result",         "VARCHAR",      "succeeded / failed / timeout"),
        ("affected_row_count",      "INT",          "Rows affected by fix"),
        ("quarantine_ids",          "JSON",         "List of shdp_quarantine IDs"),
        ("source_level_issue",      "BOOL",         "True if cross-pipeline correlation triggered"),
        ("correlated_incident_ids", "JSON",         "IDs of correlated incidents"),
        ("created_at",              "DATETIME",     "Incident creation timestamp"),
        ("updated_at",              "DATETIME",     "Last update timestamp"),
    ]
    add_table(doc, inc_headers, inc_rows, col_widths=[2.2, 1.3, 3.5])

    add_h3(doc, "Incident Status Lifecycle")
    add_code_block(doc, [
        "DETECTING  →  RCA_IN_PROGRESS  →  PLAYBOOK_IN_PROGRESS  →  AWAITING_HIL",
        "                                                                    ↓",
        "                                                               FIXING",
        "                                                          ↙         ↘",
        "                                                    RESOLVED      FAILED",
        "                                                    AWAITING_MANUAL_FIX",
        "                                                    REJECTED",
    ])

    # ── shdp_quarantine ───────────────────────────────────────────────────────
    add_h2(doc, "3.2  shdp_quarantine  (bad rows held pre-pipeline)")
    quar_rows = [
        ("id",              "UUID PK",   "Unique quarantine record ID"),
        ("incident_id",     "UUID FK",   "Parent incident"),
        ("pipeline_name",   "VARCHAR",   "Pipeline that would process the row"),
        ("row_index",       "INT",       "Original row index in the batch"),
        ("raw_value",       "TEXT",      "JSON string of original row"),
        ("issue_type",      "VARCHAR",   "delimiter_conflict | bit_ambiguous | bit_invalid"),
        ("field_name",      "VARCHAR",   "Affected field name"),
        ("suggested_fix",   "TEXT",      "Auto-generated correction suggestion"),
        ("corrected_value", "TEXT",      "Engineer-provided corrected value"),
        ("status",          "VARCHAR",   "pending | corrected | rejected | released"),
        ("created_at",      "DATETIME",  "Record creation timestamp"),
        ("updated_at",      "DATETIME",  "Last update timestamp"),
    ]
    add_table(doc, inc_headers, quar_rows, col_widths=[2.2, 1.3, 3.5])

    # ── shdp_chat_sessions ────────────────────────────────────────────────────
    add_h2(doc, "3.3  shdp_chat_sessions  (Chat HIL conversation state)")
    chat_rows = [
        ("id",               "UUID PK",   "Session identifier"),
        ("incident_id",      "UUID FK",   "Linked incident"),
        ("messages",         "JSON",      "Array of {role, message, proposal, timestamp}"),
        ("initial_proposal", "JSON",      "Agent 3's original proposal"),
        ("latest_proposal",  "JSON",      "Most recent GPT-4o reproposal"),
        ("approval_round",   "INT",       "0 = immediate approve; N = after N messages"),
        ("status",           "VARCHAR",   "active | approved | rejected"),
        ("created_at",       "DATETIME",  "Session creation timestamp"),
        ("closed_at",        "DATETIME",  "Timestamp when session was closed"),
    ]
    add_table(doc, inc_headers, chat_rows, col_widths=[2.2, 1.3, 3.5])

    # ── shdp_experiences ──────────────────────────────────────────────────────
    add_h2(doc, "3.4  shdp_experiences  (past resolution learning)")
    exp_rows = [
        ("id",                   "UUID PK",  "Experience identifier"),
        ("incident_id",          "UUID FK",  "Source incident"),
        ("error_code",           "VARCHAR",  "ADF error code"),
        ("error_category",       "VARCHAR",  "RCA category"),
        ("pipeline_name",        "VARCHAR",  "Pipeline name"),
        ("error_keywords",       "JSON",     "Top-5 keywords extracted from error/RCA"),
        ("initial_proposal",     "JSON",     "Agent 3's original fix proposal"),
        ("initial_confidence",   "FLOAT",    "Confidence at Agent 3 output"),
        ("conversation_summary", "TEXT",     "GPT-4o 2–3 sentence summary of chat"),
        ("final_proposal",       "JSON",     "Final approved proposal"),
        ("final_confidence",     "FLOAT",    "Confidence at approval"),
        ("engineer_decision",    "VARCHAR",  "approve | reject"),
        ("approval_round",       "INT",      "Number of chat rounds before decision"),
        ("outcome",              "VARCHAR",  "succeeded | failed"),
        ("fix_rule_created",     "BOOL",     "Whether a FixRule was generated"),
        ("lessons_learned",      "TEXT",     "Free-text lessons for future agents"),
        ("created_at",           "DATETIME", "Record creation timestamp"),
    ]
    add_table(doc, inc_headers, exp_rows, col_widths=[2.2, 1.3, 3.5])

    # ── shdp_fix_rules ────────────────────────────────────────────────────────
    add_h2(doc, "3.5  shdp_fix_rules  (auto-approve rule definitions)")
    rule_rows = [
        ("id",                   "UUID PK",  "Rule identifier"),
        ("pipeline_name",        "VARCHAR",  "'*' = all pipelines"),
        ("error_category",       "VARCHAR",  "Target error category"),
        ("error_pattern",        "JSON",     "Match conditions dict"),
        ("fix_strategy",         "VARCHAR",  "Strategy to apply"),
        ("fix_parameters",       "JSON",     "Parameters for the strategy"),
        ("confidence_threshold", "FLOAT",    "Minimum RCA confidence required (default 0.7)"),
        ("auto_approve",         "BOOL",     "True = bypass HIL entirely"),
        ("created_by",           "VARCHAR",  "Engineer who created the rule"),
        ("times_applied",        "INT",      "Total times rule was matched"),
        ("times_succeeded",      "INT",      "Times the fix succeeded"),
        ("is_active",            "BOOL",     "Soft-delete flag"),
        ("created_at",           "DATETIME", "Rule creation timestamp"),
        ("updated_at",           "DATETIME", "Last update timestamp"),
    ]
    add_table(doc, inc_headers, rule_rows, col_widths=[2.2, 1.3, 3.5])

    # ── shdp_notifications ────────────────────────────────────────────────────
    add_h2(doc, "3.6  shdp_notifications")
    notif_rows = [
        ("id",          "UUID PK",  "Notification identifier"),
        ("incident_id", "UUID FK",  "Linked incident"),
        ("message",     "TEXT",     "Notification text"),
        ("is_read",     "BOOL",     "Read/unread flag"),
        ("created_at",  "DATETIME", "Creation timestamp"),
    ]
    add_table(doc, inc_headers, notif_rows, col_widths=[2.2, 1.3, 3.5])

    page_break(doc)

    # =========================================================================
    # SECTION 4 — API REFERENCE
    # =========================================================================
    add_h1(doc, "Section 4  —  API Reference")

    api_sections = [
        ("4.1  Ingest", [
            ("POST /ingest", "202", "Universal webhook receiver. Accepts Azure Monitor Common Alert Schema. "
             "Extracts pipeline_name from dimensions[name==\"Name\"]. Ignores \"Resolved\" alerts. "
             "Runs ADF enrichment if Azure Monitor alert. Runs DataValidator if rows/schema in payload. "
             "Returns {status: \"accepted\"} immediately; agent chain runs in background."),
        ]),
        ("4.2  Incidents", [
            ("GET /incidents",        "200", "List all incidents. Optional query param: status"),
            ("GET /incidents/{id}",   "200", "Get single incident with full agent_log"),
            ("DELETE /incidents/{id}","204", "Delete incident and all linked notifications"),
        ]),
        ("4.3  HIL (Human-in-the-Loop)", [
            ("POST /hil/decision", "200",
             "Body: {incident_id, decision (approve|reject), engineer_email, notes}. "
             "On approve: reads latest_proposal from active ChatSession, overrides incident fix_strategy/fix_steps, "
             "triggers fix executor in background. On reject: marks REJECTED, closes ChatSession, saves Experience."),
            ("POST /hil/chat", "200",
             "Body: {incident_id, message, engineer_email}. Validates status=AWAITING_HIL. "
             "Gets or creates ChatSession. Calls ChatManager.repropose() with full context. "
             "Returns: updated_proposal, confidence, what_changed, suggest_fix_rule, agent_message."),
            ("GET /hil/session/{incident_id}", "200", "Returns active ChatSession for incident."),
        ]),
        ("4.4  Quarantine", [
            ("GET /quarantine",            "200", "List quarantined rows. Optional filters: status, incident_id"),
            ("GET /quarantine/{id}",       "200", "Single quarantine record"),
            ("PUT /quarantine/{id}",       "200", "Update corrected_value, set status=corrected"),
            ("POST /quarantine/{id}/release", "200", "Set status=released"),
            ("POST /quarantine/{id}/reject",  "200", "Set status=rejected"),
        ]),
        ("4.5  Fix Rules", [
            ("GET /rules",         "200", "List all active fix rules"),
            ("POST /rules",        "201", "Create rule. Body: {pipeline_name, error_category, error_pattern, "
             "fix_strategy, fix_parameters, confidence_threshold, auto_approve, created_by}"),
            ("PUT /rules/{id}",    "200", "Update rule fields"),
            ("DELETE /rules/{id}", "204", "Soft-delete (is_active=False)"),
            ("GET /rules/{id}/health", "200",
             "Returns {rule_id, times_applied, times_succeeded, success_rate, is_healthy}"),
        ]),
        ("4.6  Analytics", [
            ("GET /analytics/summary",         "200", "{total_incidents, resolved, rejected, auto_fix_ratio, awaiting_hil}"),
            ("GET /analytics/mttr",            "200", "Last N days mean time to resolve (hours)"),
            ("GET /analytics/error-categories","200", "Incident counts grouped by rca_error_category"),
            ("GET /analytics/fix-strategies",  "200", "Success rates per fix_strategy"),
            ("GET /analytics/chat-rounds",     "200", "Distribution of approval_round values"),
            ("GET /analytics/top-pipelines",   "200", "Top 10 pipelines by incident count"),
        ]),
        ("4.7  Notifications", [
            ("GET /notifications",             "200", "Unread notifications (max 20)"),
            ("POST /notifications/{id}/read",  "200", "Mark notification as read"),
        ]),
        ("4.8  Health", [
            ("GET /health", "200",
             "Tests DB (SELECT 1) and OpenAI (ping call). Returns {api, database, openai, status}"),
        ]),
    ]

    api_headers = ["Endpoint", "Status", "Description"]
    for section_title, endpoints in api_sections:
        add_h2(doc, section_title)
        rows = [(ep, code, desc) for ep, code, desc in endpoints]
        add_table(doc, api_headers, rows, col_widths=[2.2, 0.7, 4.1])

    add_h2(doc, "4.9  WebSocket Endpoints")
    ws_headers = ["Endpoint", "Events"]
    ws_rows = [
        ("WS /ws/incidents/{incident_id}",
         "{type: \"incident_update\", incident_id, status, log_entry}  |  "
         "{type: \"chat_update\", incident_id, role, message, proposal, confidence}"),
        ("WS /ws/notifications",
         "{type: \"notification\", unread_count}"),
    ]
    add_table(doc, ws_headers, ws_rows, col_widths=[2.5, 4.5])

    page_break(doc)

    # =========================================================================
    # SECTION 5 — AGENT DESIGN
    # =========================================================================
    add_h1(doc, "Section 5  —  Agent Design")
    add_body(doc,
        "The agent chain is orchestrated by incident_service.py. Agents run sequentially in a background "
        "asyncio task. Every agent appends a structured entry to the incident's agent_log JSON array. "
        "All agents use GPT-4o with temperature=0.2 and response_format=json_object. "
        "Each agent has a pattern-match fallback activated when GPT is unavailable."
    )

    # Agent 0
    add_h2(doc, "Agent 0  —  Pre-Validation Agent")
    agent0_headers = ["Property", "Detail"]
    agent0_rows = [
        ("Trigger",    "Data quality incidents only (error_category=data_quality)"),
        ("Input",      "Incident record + validation_summary dict from DataValidator"),
        ("Output",     "error_classification, grouping_summary, severity (critical/high/medium/low), "
                       "recommended_approach (auto_heal | hil_review | quarantine_all)"),
        ("Fallback",   "Logs error, returns incident unchanged — chain continues"),
    ]
    add_table(doc, agent0_headers, agent0_rows, col_widths=[1.5, 5.5])

    # Agent 1
    add_h2(doc, "Agent 1  —  Signal Fusion")
    add_body(doc, "Runs on every webhook after ingestion. Responsible for deduplication and prioritisation.")
    agent1_headers = ["Property", "Detail"]
    agent1_rows = [
        ("Trigger",               "Every webhook after /ingest"),
        ("Input",                 "Extracted payload fields"),
        ("Deduplication Logic",   "Checks active incidents by pipeline_name+status. If duplicate found, returns existing incident."),
        ("GPT-4o Task",           "Assigns priority P0–P3 and generates one-line summary"),
        ("Fallback",              "Creates incident with priority=P2, summary=\"Signal Fusion failed\""),
        ("Cross-Pipeline Check",  "If 3+ incidents share same error in 10 minutes → source_level_issue=True on all"),
    ]
    add_table(doc, agent1_headers, agent1_rows, col_widths=[2.2, 4.8])

    # Agent 2
    add_h2(doc, "Agent 2  —  Root Cause Analysis")
    add_body(doc, "Performs deep diagnosis using ADF run logs and past experience context.")
    agent2_headers = ["Property", "Detail"]
    agent2_rows = [
        ("Input",               "Incident error fields + ADF activity run logs (if available) + past experience context"),
        ("Output",              "rca_hypothesis, rca_confidence (0.0–1.0), rca_evidence (list), rca_error_category"),
        ("Experience Injection","ExperienceStore.get_lessons_for_agent() output appended to system prompt"),
    ]
    add_table(doc, agent2_headers, agent2_rows, col_widths=[2.2, 4.8])

    add_h3(doc, "Agent 2 Pattern-Match Fallbacks")
    fb2_headers = ["Error Pattern", "Category", "Confidence", "Hypothesis"]
    fb2_rows = [
        ("DelimitedTextMoreColumnsThanDefined", "data_quality",       "0.70", "Delimiter conflict in source file"),
        ("connection / timeout / network",      "connection_failure", "0.65", "Connectivity issue or timeout"),
        ("permission / unauthorized",           "permission_error",   "0.65", "Insufficient permissions or expired credential"),
        ("schema / column / type mismatch",     "schema_mismatch",    "0.65", "Schema drift between source and sink"),
    ]
    add_table(doc, fb2_headers, fb2_rows, col_widths=[2.5, 1.8, 1.2, 2.0])

    # Agent 3
    add_h2(doc, "Agent 3  —  Playbook Selection")
    add_body(doc,
        "Selects a remediation strategy using free-form reasoning. The agent is intentionally NOT given "
        "a fixed list of strategies — it proposes whatever it believes is correct, giving it maximum "
        "flexibility to handle novel failure modes."
    )
    agent3_headers = ["Property", "Detail"]
    agent3_rows = [
        ("Input",      "Incident with full RCA output + past experience context"),
        ("Output",     "fix_strategy (snake_case), fix_steps (list), fix_instructions (markdown), "
                       "dry_run_result, dry_run_reasoning"),
        ("HARD STOP",  "Status set to AWAITING_HIL. Fix Executor is NEVER called directly by the agent chain."),
        ("Chat Init",  "ChatSession created with opening message explaining RCA + proposed fix."),
    ]
    add_table(doc, agent3_headers, agent3_rows, col_widths=[1.8, 5.2])

    add_h3(doc, "Agent 3 Pattern-Match Fallbacks")
    fb3_headers = ["Condition", "Strategy", "Description"]
    fb3_rows = [
        ("data_quality + 'delimiter' in hypothesis", "delimiter_conflict_fix",  "Try-all-candidates delimiter loop"),
        ("data_quality (generic)",                   "correct_and_rerun",        "Fix data quality + rerun pipeline"),
        ("connection_failure",                       "retry",                    "Retry pipeline run"),
        ("permission_error",                         "manual_intervention",      "Escalate to manual fix"),
        ("schema_mismatch",                          "schema_patch",             "Patch schema mapping in ADF"),
    ]
    add_table(doc, fb3_headers, fb3_rows, col_widths=[2.8, 2.0, 2.2])

    page_break(doc)

    # =========================================================================
    # SECTION 6 — FIX EXECUTOR
    # =========================================================================
    add_h1(doc, "Section 6  —  Fix Executor")
    add_body(doc,
        "The Fix Executor dispatches the approved fix strategy to one of 32 handler functions. "
        "Before dispatching, FixRulesEngine.check_rules() runs — a matching auto_approve rule "
        "overrides the strategy and bypasses HIL entirely."
    )

    add_h2(doc, "6.1  32 Fix Strategies — 8 Categories")
    strat_headers = ["Category", "Strategies"]
    strat_rows = [
        ("1 — Transient / Runtime",       "retry, retry_with_delay, incremental_retry"),
        ("2 — Schema & Data Type",        "schema_patch, missing_column_patch, null_handling_patch, date_format_patch, encoding_patch"),
        ("3 — Auth & Credentials",        "credential_rotation, linked_service_reauth, managed_identity_patch"),
        ("4 — Connectivity & Network",    "integration_runtime_restart, connection_timeout_patch, source_unavailable_retry, firewall_bypass_flag"),
        ("5 — Data Quality",              "duplicate_key_fix, data_truncation_fix, empty_source_fix, row_count_validation_fix"),
        ("6 — Configuration",             "parameter_fix, trigger_reconfiguration, activity_timeout_patch, dependency_fix"),
        ("7 — Resource & Capacity",       "compute_scale_up, storage_quota_fix"),
        ("8 — V3 Data Quality + Delimiter",
         "delimiter_conflict_fix, bit_value_auto_heal, bit_value_escalate, source_level_fix, "
         "correct_and_rerun, batch_error_consolidation, automated_delimiter_adjustment"),
    ]
    add_table(doc, strat_headers, strat_rows, col_widths=[2.5, 4.5])

    add_h2(doc, "6.2  Automated Delimiter Adjustment (Key Strategy)")
    add_body(doc,
        "Both 'delimiter_conflict_fix' and 'automated_delimiter_adjustment' route to the same handler. "
        "This is the primary strategy for handling delimited text parsing failures."
    )
    algo_steps = [
        "Step 1:  Log start of delimiter adjustment attempt.",
        "Step 2:  GET pipeline definition via ADF REST API.",
        "Step 3:  Find Copy activities. Extract source dataset via",
        "         activity['typeProperties']['source']['dataset']['referenceName']",
        "         (fallback: activity['inputs'][0]['referenceName']).",
        "Step 4:  GET dataset, read current columnDelimiter.",
        "Step 5:  Build candidate list [comma, pipe, tab, semicolon], skip current.",
        "Step 6:  For each candidate:",
        "           a. GET fresh dataset body",
        "           b. Remove etag field",
        "           c. Set new columnDelimiter",
        "           d. PUT dataset (update ADF)",
        "           e. Trigger pipeline run",
        "           f. Poll every 15 s for up to 10 attempts",
        "           g. If Succeeded → status = RESOLVED, return.",
        "           h. If Failed → try next candidate.",
        "Step 7:  If all candidates fail → quoteChar='\"' rescue attempt",
        "         (handles unquoted values containing the delimiter).",
        "Step 8:  If rescue also fails → revert to original delimiter → AWAITING_MANUAL_FIX.",
    ]
    add_code_block(doc, algo_steps)

    add_h2(doc, "6.3  Missing Column Patch")
    add_body(doc,
        "Handles ADF error format: 'Column \\'X\\' specified in column mapping cannot be found in source'. "
        "Regex pattern: Column\\s+\\'([^\\']+)\\'\\s+specified — with 5 additional fallback patterns. "
        "Action: Adds derivedColumn null() for the missing column in the ADF dataflow scriptLines, "
        "then re-triggers the pipeline."
    )

    add_h2(doc, "6.4  Post-Fix Validation")
    add_body(doc, "Every strategy that triggers a pipeline run calls _poll_and_validate():")
    pv_headers = ["Outcome", "Action", "Fields Updated"]
    pv_rows = [
        ("Succeeded",           "Status → RESOLVED",            "post_fix_run_id, post_fix_result='succeeded'"),
        ("Failed / Cancelled",  "Status → FAILED",              "post_fix_result='failed'"),
        ("Timeout (20 polls)",  "Status → FAILED",              "post_fix_result='timeout'"),
    ]
    add_table(doc, pv_headers, pv_rows, col_widths=[2.0, 2.0, 3.0])
    add_body(doc, "Poll interval: 15 seconds.  Maximum attempts: 20 (5 minutes total).")

    add_h2(doc, "6.5  Fix Rules Pre-check")
    add_body(doc,
        "Before dispatching any strategy, FixRulesEngine.check_rules(incident) runs. "
        "If a matching rule has auto_approve=True, the strategy is overridden with the rule's "
        "fix_strategy and fix_parameters, and execution proceeds immediately — bypassing HIL entirely. "
        "times_applied is incremented on match; times_succeeded is incremented on RESOLVED outcome."
    )

    page_break(doc)

    # =========================================================================
    # SECTION 7 — CHAT HIL SYSTEM
    # =========================================================================
    add_h1(doc, "Section 7  —  Chat HIL System")
    add_body(doc,
        "The Chat HIL (Human-in-the-Loop) system replaces the binary approve/reject flow from v2 "
        "with a full conversational interface. Engineers can interrogate the AI's reasoning, propose "
        "modifications, and arrive at a collaboratively negotiated fix before approving execution."
    )

    add_h2(doc, "7.1  Session Lifecycle")
    lifecycle_headers = ["Phase", "Trigger", "Action"]
    lifecycle_rows = [
        ("Created",  "Agent 3 completes → status=AWAITING_HIL",     "ChatManager.create_session() — stores initial_proposal"),
        ("Opening",  "Session created",                               "Auto-generated message: RCA hypothesis, confidence, proposed fix, dry-run assessment"),
        ("Active",   "Engineer sends POST /hil/chat",                 "ChatManager.repropose() → GPT-4o reproposal → latest_proposal updated"),
        ("Approved", "Engineer sends POST /hil/decision {approve}",   "hil.py reads latest_proposal, overrides incident fix_strategy/fix_steps, triggers Fix Executor"),
        ("Rejected", "Engineer sends POST /hil/decision {reject}",    "ChatManager.close_session(rejected), ExperienceStore.save_experience()"),
    ]
    add_table(doc, lifecycle_headers, lifecycle_rows, col_widths=[1.4, 2.5, 3.1])

    add_h2(doc, "7.2  Reproposal Response Schema")
    add_body(doc, "Every POST /hil/chat returns a structured response:")
    repr_headers = ["Field", "Type", "Description"]
    repr_rows = [
        ("updated_understanding",  "string",  "How the new message changed the AI's diagnosis"),
        ("revised_fix_strategy",   "string",  "Updated strategy key (may be same as before)"),
        ("revised_fix_steps",      "list",    "Updated ordered fix steps"),
        ("updated_confidence",     "float",   "New confidence score 0.0–1.0"),
        ("what_changed",           "string",  "Human-readable diff from previous proposal"),
        ("suggest_fix_rule",       "bool",    "Whether AI recommends creating a FixRule"),
        ("suggested_rule",         "object",  "Pre-filled rule definition if suggest_fix_rule=true"),
        ("agent_message",          "string",  "Conversational reply to engineer's message"),
    ]
    add_table(doc, repr_headers, repr_rows, col_widths=[2.2, 1.0, 3.8])

    add_h2(doc, "7.3  Key Design Decisions")
    decisions = [
        "The Fix Executor always uses latest_proposal (not Agent 3's original) — "
        "engineers' negotiated changes are honoured.",
        "approval_round in Experience is set to the number of chat messages before approval — "
        "zero means the engineer approved without asking any questions.",
        "WebSocket broadcasts chat_update events so the frontend ChatHIL component updates in real-time.",
        "The opening message is stored as the first entry in session.messages with role='assistant'.",
    ]
    for d in decisions:
        add_bullet(doc, d)

    page_break(doc)

    # =========================================================================
    # SECTION 8 — EXPERIENCE STORE
    # =========================================================================
    add_h1(doc, "Section 8  —  Experience Store")
    add_body(doc,
        "The Experience Store closes the learning loop. Every resolved or rejected incident "
        "is persisted as an Experience record. Agents 2 and 3 retrieve relevant past experiences "
        "and inject them as context into their GPT-4o system prompts."
    )

    add_h2(doc, "8.1  Save (after every HIL decision)")
    save_headers = ["Field", "Source"]
    save_rows = [
        ("error_code / error_category / pipeline_name", "Incident record"),
        ("error_keywords",                              "GPT-4o extracts top 5 keywords; regex fallback"),
        ("initial_proposal",                            "Agent 3's original output"),
        ("initial_confidence",                          "Agent 3's original confidence"),
        ("conversation_summary",                        "GPT-4o generates 2–3 sentence summary of chat"),
        ("final_proposal",                              "session.latest_proposal at approval/rejection"),
        ("final_confidence",                            "Confidence in latest_proposal"),
        ("engineer_decision",                           "approve or reject"),
        ("approval_round",                              "Number of chat messages before decision"),
        ("outcome",                                     "succeeded (post-fix validated) or failed"),
        ("lessons_learned",                             "Free-text generated by GPT-4o post-outcome"),
    ]
    add_table(doc, save_headers, save_rows, col_widths=[3.2, 3.8])

    add_h2(doc, "8.2  Retrieval (Agents 2 & 3)")
    add_body(doc, "ExperienceStore.get_lessons_for_agent(incident, db) searches by:")
    search_criteria = [
        "Matching error_category",
        "Same pipeline_name (or '*' wildcard)",
        "Keyword overlap with current incident's error_message + rca_hypothesis",
    ]
    for c in search_criteria:
        add_bullet(doc, c)
    add_body(doc, "Format injected into agent system prompt:")
    add_code_block(doc, [
        "Past experience 1:",
        "  Summary: [conversation_summary]",
        "  Fix used: [final_proposal.fix_strategy]",
        "  Outcome:  [succeeded / failed]",
        "  Lessons:  [lessons_learned]",
    ])

    add_h2(doc, "8.3  Keyword Extraction")
    kw_headers = ["Method", "Detail"]
    kw_rows = [
        ("Primary",  "GPT-4o extracts the top 5 most diagnostic keywords from the chat conversation."),
        ("Fallback", "Regex word-frequency analysis on error_message + rca_hypothesis strings."),
    ]
    add_table(doc, kw_headers, kw_rows, col_widths=[1.5, 5.5])

    page_break(doc)

    # =========================================================================
    # SECTION 9 — DATA VALIDATION LAYER
    # =========================================================================
    add_h1(doc, "Section 9  —  Data Validation Layer")
    add_body(doc,
        "The DataValidator runs at /ingest time, before the agent chain, when the payload "
        "contains raw rows and a schema definition. Bad rows are quarantined; good rows and "
        "auto-healed rows are forwarded to the pipeline."
    )

    add_h2(doc, "9.1  DataValidator.validate_batch(rows, schema, bit_fields)")
    vb_headers = ["Return Field", "Type", "Description"]
    vb_rows = [
        ("good_rows",       "list", "Rows that passed all validations"),
        ("bad_rows",        "list", "Rows quarantined with issue details"),
        ("auto_healed_rows","list", "Rows corrected silently (BIT Scenario B)"),
        ("error_summary",   "dict", "Counts and examples per issue type"),
    ]
    add_table(doc, vb_headers, vb_rows, col_widths=[2.0, 1.0, 4.0])

    add_h2(doc, "9.2  Column Count Validation")
    add_body(doc,
        "If len(row) != len(schema): issue_type='delimiter_conflict' — row is quarantined. "
        "A suggested_fix is generated showing the expected vs. actual column count."
    )

    add_h2(doc, "9.3  BIT Field Validation — 3 Scenarios")
    bit_headers = ["Scenario", "Condition", "Action", "Example"]
    bit_rows = [
        ("A — AMBIGUOUS",  "Multiple valid BIT digits (0 or 1) present",     "Escalate to HIL",           "'10' → digits 0 and 1 both present"),
        ("B — AUTO_HEAL",  "Exactly 1 valid digit + invalid chars present",  "Strip invalid chars silently","'20' → strip '2', keep '0'"),
        ("C — REJECT",     "No valid BIT digits present at all",              "Quarantine row",             "'25' → no 0 or 1 found"),
    ]
    add_table(doc, bit_headers, bit_rows, col_widths=[1.8, 2.5, 1.8, 2.4])

    add_h2(doc, "9.4  Cross-Pipeline Correlation")
    add_body(doc,
        "_check_cross_pipeline_correlation() runs in incident_service.py before Signal Fusion is called. "
        "Algorithm: query all DETECTING/RCA_IN_PROGRESS/AWAITING_HIL incidents created in the last 10 minutes. "
        "If 3 or more share the same error_code or the same error_message prefix (first 60 chars), "
        "all of them are updated: source_level_issue=True, correlated_incident_ids=[...all sibling IDs...]."
    )

    page_break(doc)

    # =========================================================================
    # SECTION 10 — FRONTEND ARCHITECTURE
    # =========================================================================
    add_h1(doc, "Section 10  —  Frontend Architecture")
    add_body(doc,
        "The frontend is a React 18 single-page application built with Vite 5.4. "
        "It communicates with the backend via REST (api.js / httpx) and two WebSocket connections "
        "for real-time updates."
    )

    add_h2(doc, "10.1  Routes")
    route_headers = ["Path", "Component", "Description"]
    route_rows = [
        ("/",               "Redirect → /incidents",  "Root redirect"),
        ("/incidents",      "IncidentList",            "Live list with status badges, priority colours, WebSocket-driven updates"),
        ("/incidents/:id",  "IncidentDetail",          "Full diagnosis + Chat HIL interface"),
        ("/quarantine",     "QuarantineViewer",        "Table of bad rows with inline correct/release/reject"),
        ("/rules",          "RuleManager",             "Fix rules list with toggle, health bar, create form"),
        ("/analytics",      "AnalyticsDashboard",      "Stat cards + bar charts for all analytics endpoints"),
    ]
    add_table(doc, route_headers, route_rows, col_widths=[1.8, 2.0, 3.2])

    add_h2(doc, "10.2  Key Components")
    comp_headers2 = ["Component", "Features"]
    comp_rows2 = [
        ("IncidentList",       "Live list; status badges; priority colour coding; WebSocket incident_update events"),
        ("IncidentDetail",     "RCA panel; Proposed Fix; Chat HIL interface; Agent Log; Audit Trail; Experience Log"),
        ("ChatHIL",            "Conversational interface; ProposalCard with confidence badge + what_changed diff; "
                               "approve/reject on every proposal; RuleSuggestion popup"),
        ("QuarantineViewer",   "Table of quarantined rows; inline correct / release / reject actions"),
        ("RuleManager",        "Fix rules CRUD; auto_approve toggle; health bar showing success rate %; create form"),
        ("AnalyticsDashboard", "Stat cards; bar charts for MTTR, error categories, fix strategies, chat rounds, top pipelines"),
        ("AuditLog",           "Rendered agent_log array; timestamp; agent badge; action; detail text"),
        ("ExperienceLog",      "Past experiences linked to current pipeline"),
    ]
    add_table(doc, comp_headers2, comp_rows2, col_widths=[2.2, 4.8])

    add_h2(doc, "10.3  Real-Time WebSocket Events")
    ws2_headers = ["Socket", "Event Type", "Payload"]
    ws2_rows = [
        ("WS /ws/incidents/{id}", "incident_update", "{incident_id, status, log_entry}"),
        ("WS /ws/incidents/{id}", "chat_update",     "{incident_id, role, message, proposal, confidence}"),
        ("WS /ws/notifications",  "notification",    "{unread_count}"),
    ]
    add_table(doc, ws2_headers, ws2_rows, col_widths=[2.5, 1.8, 2.7])

    add_h2(doc, "10.4  SSL Bypass (Corporate Proxy)")
    add_body(doc,
        "All OpenAI API calls use httpx.Client(verify=False) to avoid SSL certificate verification "
        "failures in corporate proxy environments. urllib3.disable_warnings() suppresses "
        "InsecureRequestWarning in backend logs. This is a known trade-off for corporate environments "
        "and should be replaced with proper certificate configuration when deploying outside proxy networks."
    )

    page_break(doc)

    # =========================================================================
    # SECTION 11 — SECURITY & CONFIGURATION
    # =========================================================================
    add_h1(doc, "Section 11  —  Security & Configuration")

    add_h2(doc, "11.1  Environment Variables (.env)")
    env_headers = ["Variable", "Purpose"]
    env_rows = [
        ("AZURE_SQL_CONN",           "mssql+pyodbc connection string with Encrypt=yes"),
        ("OPENAI_API_KEY",           "GPT-4o API access key"),
        ("AZURE_CLIENT_ID",          "Service principal client ID for ADF"),
        ("AZURE_CLIENT_SECRET",      "Service principal client secret"),
        ("AZURE_TENANT_ID",          "Azure Active Directory tenant ID"),
        ("AZURE_SUBSCRIPTION_ID",    "Azure subscription containing the ADF instance"),
        ("AZURE_RESOURCE_GROUP",     "Resource group containing the ADF instance"),
        ("AZURE_FACTORY_NAME",       "Azure Data Factory instance name"),
        ("DASHBOARD_URL",            "Frontend URL — added to CORS allowed origins"),
        ("FIX_MODE",                 "auto (reserved for future semi-auto mode)"),
    ]
    add_table(doc, env_headers, env_rows, col_widths=[2.5, 4.5])

    add_h2(doc, "11.2  CORS Configuration")
    cors_items = [
        "Allowed Origins: localhost:3000, localhost:5173, localhost:5174, 127.0.0.1:5173, 127.0.0.1:5174, {DASHBOARD_URL}",
        "Allowed Methods: GET, POST, PUT, DELETE, OPTIONS, PATCH",
        "allow_credentials: True",
        "allow_headers: [\"*\"]",
    ]
    for item in cors_items:
        add_bullet(doc, item)

    add_h2(doc, "11.3  Human-in-the-Loop Enforcement")
    add_body(doc,
        "Hard stop at AWAITING_HIL status. No code path in the agent chain calls the Fix Executor. "
        "The only path to execution is an explicit POST /hil/decision {decision: \"approve\"} from "
        "a human engineer. This is enforced architecturally — not just by convention."
    )

    add_h2(doc, "11.4  ADF Service Principal Requirements")
    adf_sp_items = [
        "Required Azure role: Data Factory Contributor (on the ADF instance)",
        "Used for: GET/PUT datasets, GET/PUT dataflows, trigger pipeline runs, query run status, query activity runs",
        "Authentication: azure-identity ClientSecretCredential with tenant, client_id, client_secret",
    ]
    for item in adf_sp_items:
        add_bullet(doc, item)

    add_h2(doc, "11.5  Database Connection Resilience")
    db_headers = ["Parameter", "Value", "Purpose"]
    db_rows = [
        ("pool_pre_ping",   "True",  "Test connection before use to detect stale connections"),
        ("pool_recycle",    "1800",  "Recycle connections every 30 minutes"),
        ("pool_size",       "5",     "Base connection pool size"),
        ("max_overflow",    "10",    "Additional connections allowed beyond pool_size"),
        ("pool_timeout",    "30",    "Seconds to wait for a connection from the pool"),
        ("connect_timeout", "30",    "Seconds for initial connection establishment"),
    ]
    add_table(doc, db_headers, db_rows, col_widths=[2.0, 1.0, 4.0])

    page_break(doc)

    # =========================================================================
    # SECTION 12 — V3 CHANGES FROM V2
    # =========================================================================
    add_h1(doc, "Section 12  —  V3 Changes from V2")
    add_body(doc,
        "This section documents every material change made in DataPulse v3.0 compared to v2.0, "
        "including the problem addressed and the solution implemented."
    )

    changes = [
        (
            "1",
            "Pre-Validation Layer",
            "Bad data rows reaching ADF caused cryptic failures with no clear remediation path.",
            "DataValidator.validate_batch() runs before the agent chain. Bad rows are quarantined in "
            "shdp_quarantine with issue details. Good rows and auto-healed rows are forwarded. "
            "Pre-Validation Agent (Agent 0) then classifies and summarises the data quality issues.",
        ),
        (
            "2",
            "Chat HIL replacing simple Approve/Reject",
            "Engineers had to approve fixes without context, unable to ask questions or refine the proposal.",
            "ChatSession created at AWAITING_HIL. Full GPT-4o conversational loop via POST /hil/chat. "
            "Every message returns a reproposal. Fix Executor uses the final negotiated proposal.",
        ),
        (
            "3",
            "Experience Store",
            "System learned nothing from past resolutions — identical errors repeated the same diagnostic cycle.",
            "Every resolved incident stored as shdp_experiences record. "
            "ExperienceStore.get_lessons_for_agent() retrieves relevant past lessons and injects them "
            "into Agent 2 and Agent 3 system prompts.",
        ),
        (
            "4",
            "Fix Rules Engine",
            "No way to auto-resolve recurring, well-understood error patterns without HIL overhead.",
            "shdp_fix_rules table with FixRulesEngine.check_rules() running before every fix dispatch. "
            "auto_approve=True rules bypass HIL entirely and execute immediately.",
        ),
        (
            "5",
            "Cross-Pipeline Correlation",
            "The same source-level failure was creating separate isolated incidents per pipeline, "
            "leading to duplicated remediation efforts.",
            "_check_cross_pipeline_correlation() flags source_level_issue=True when 3+ incidents share "
            "the same error in a 10-minute window. All correlated incidents are linked via correlated_incident_ids.",
        ),
        (
            "6",
            "Automated Delimiter Adjustment",
            "delimiter_conflict_fix was falling through to AWAITING_MANUAL_FIX with no automatic remediation.",
            "Full try-all-candidates loop: GET dataset → set delimiter → PUT → trigger pipeline → poll. "
            "quoteChar='\"' rescue step added. Reverts to original on total failure.",
        ),
        (
            "7",
            "Missing Column Patch Regex Fix",
            "_execute_missing_column_patch could not extract column name from the actual ADF error format.",
            "Added regex pattern 'Column\\s+\\'([^\\']+)\\'\\s+specified' matching the real ADF "
            "MappingColumnNameNotFoundInSourceFile error format, plus 5 additional fallback patterns.",
        ),
        (
            "8",
            "SSL Bypass for Corporate Proxy",
            "httpx.ConnectError (SSL certificate verify failed) on all OpenAI API calls in corporate network.",
            "All OpenAI clients instantiated with httpx.Client(verify=False). "
            "urllib3.disable_warnings() added to suppress console noise.",
        ),
        (
            "9",
            "Terminal Audit Logging",
            "Audit trail only visible in the UI — backend terminal showed no structured audit events.",
            "_append_log() in both agents.py and fix_executor.py now calls logger.info('[AUDIT] ...') "
            "for every log entry, making the full execution trace visible in server logs.",
        ),
        (
            "10",
            "Graceful Agent Fallbacks",
            "GPT-4o unavailability (rate limit, network issue) killed the entire agent chain.",
            "Pattern-matching fallbacks added to both Agent 2 (RCA) and Agent 3 (Playbook) "
            "covering all known ADF error codes. Chain continues even when GPT is unavailable.",
        ),
        (
            "11",
            "CORS Fix",
            "OPTIONS 400 errors on /notifications and /incidents from the React frontend.",
            "Explicit allow_methods list including OPTIONS. Added port 3000 and 5174 to allowed origins. "
            "DASHBOARD_URL env var injected into origins at startup.",
        ),
        (
            "12",
            "ADF get_dataset / put_dataset Functions",
            "fix_executor.py used raw requests with inline REST URL construction for dataset operations — "
            "error-prone and hard to test.",
            "Clean get_dataset(name) and put_dataset(name, body) functions added to adf_client.py, "
            "using the managed azure-mgmt-datafactory SDK client.",
        ),
    ]

    change_headers = ["#", "Change", "Problem", "Solution"]
    change_rows = [(c[0], c[1], c[2], c[3]) for c in changes]
    add_table(doc, change_headers, change_rows, col_widths=[0.3, 1.7, 2.2, 2.8])

    page_break(doc)

    # =========================================================================
    # SECTION 13 — DEPLOYMENT
    # =========================================================================
    add_h1(doc, "Section 13  —  Deployment")

    add_h2(doc, "13.1  Backend")
    add_code_block(doc, [
        "cd SHDP/backend",
        "pip install -r requirements.txt",
        "uvicorn main:app --reload --port 8000 --log-level info",
    ])

    add_h2(doc, "13.2  Frontend")
    add_code_block(doc, [
        "cd SHDP/frontend",
        "npm install",
        "npm run dev",
    ])

    add_h2(doc, "13.3  Prerequisites")
    prereqs = [
        "Python 3.12+",
        "Node.js 18+",
        "ODBC Driver 17 for SQL Server (installed on backend host)",
        "Azure SQL database — schema auto-created on first startup via SQLAlchemy create_all()",
        "Azure Data Factory instance with Service Principal having Data Factory Contributor role",
        "Azure Monitor Action Group configured to POST to http://{host}:8000/ingest",
        ".env file populated with all variables listed in Section 11.1",
    ]
    for p in prereqs:
        add_bullet(doc, p)

    add_h2(doc, "13.4  Health Check")
    add_body(doc,
        "Run GET /health immediately after startup. All three subsystems should report 'ok' "
        "before the system is ready to process incidents."
    )
    health_headers = ["Field", "Expected Value", "If Not OK"]
    health_rows = [
        ("api",      "\"ok\"",  "FastAPI did not start correctly — check uvicorn logs"),
        ("database", "\"ok\"",  "Check AZURE_SQL_CONN and ODBC Driver 17 installation"),
        ("openai",   "\"ok\"",  "Check OPENAI_API_KEY and network/SSL configuration"),
        ("status",   "\"ok\"",  "Overall health — all three above must be ok"),
    ]
    add_table(doc, health_headers, health_rows, col_widths=[1.5, 1.8, 3.7])

    # ── final spacing ─────────────────────────────────────────────────────────
    doc.add_paragraph()
    end_p = doc.add_paragraph()
    end_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    er = end_p.add_run("— End of Document —")
    er.font.size      = Pt(10)
    er.font.italic    = True
    er.font.color.rgb = MID_GREY

    return doc


# ── entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Building DataPulse TDD v3.0 ...")
    document = build_document()
    document.save(OUTPUT_PATH)
    print(f"Document saved successfully to:\n  {OUTPUT_PATH}")
