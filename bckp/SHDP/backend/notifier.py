"""
notifier.py
-----------
Multi-channel notification dispatcher.
Supports Slack webhooks and SMTP email.

All methods are fire-and-forget (fail silently with a log warning).
Channels are enabled only when the relevant config keys are set.
"""

from __future__ import annotations

import json
import smtplib
import urllib.request
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any


def _settings():
    from config import settings
    return settings


# ---------------------------------------------------------------------------
# Internal senders
# ---------------------------------------------------------------------------

def _send_slack(message: str) -> None:
    s = _settings()
    if not s.SLACK_WEBHOOK_URL:
        return
    try:
        payload = json.dumps({"text": message}).encode("utf-8")
        req = urllib.request.Request(
            s.SLACK_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status not in (200, 204):
                print(f"[Notifier] Slack returned HTTP {resp.status}")
    except Exception as exc:
        print(f"[Notifier] Slack notification failed: {exc}")


def _send_email(subject: str, body: str) -> None:
    s = _settings()
    if not all([s.SMTP_HOST, s.SMTP_USER, s.SMTP_PASSWORD, s.ALERT_EMAIL_TO]):
        return
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = s.ALERT_EMAIL_FROM or s.SMTP_USER
        msg["To"] = s.ALERT_EMAIL_TO
        msg.attach(MIMEText(body, "plain"))

        port = int(s.SMTP_PORT or 587)
        with smtplib.SMTP(s.SMTP_HOST, port, timeout=10) as server:
            server.ehlo()
            server.starttls()
            server.login(s.SMTP_USER, s.SMTP_PASSWORD)
            server.sendmail(msg["From"], s.ALERT_EMAIL_TO, msg.as_string())
    except Exception as exc:
        print(f"[Notifier] Email notification failed: {exc}")


def _dispatch(subject: str, body: str) -> None:
    _send_slack(body)
    _send_email(subject, body)


def _dashboard_link(incident_id: str) -> str:
    s = _settings()
    base = s.DASHBOARD_URL.rstrip("/") if s.DASHBOARD_URL else "http://localhost:5173"
    return f"{base}?incident={incident_id}"


# ---------------------------------------------------------------------------
# Public notification events
# ---------------------------------------------------------------------------

def notify_incident_created(incident: dict[str, Any]) -> None:
    """Fire when a new incident is first detected."""
    platform = incident.get("platform", "unknown").upper()
    subject = f"[{platform}] New Incident – {incident.get('pipeline_name')} ({incident.get('priority', 'P?')})"
    body = (
        f"*New Incident Detected*\n"
        f"Platform:  {platform}\n"
        f"Pipeline:  {incident.get('pipeline_name')}\n"
        f"Priority:  {incident.get('priority', 'TBD')}\n"
        f"Error:     {incident.get('error_message', '')[:200]}\n"
        f"Incident:  {incident.get('id')}\n"
        f"Dashboard: {_dashboard_link(incident['id'])}"
    )
    _dispatch(subject, body)


def notify_hil_required(incident: dict[str, Any]) -> None:
    """Fire when an incident reaches AWAITING_HIL — engineer action required."""
    platform = incident.get("platform", "unknown").upper()
    subject = f"[{platform}] APPROVAL REQUIRED – {incident.get('pipeline_name')}"
    strategy = incident.get("fix_strategy", "unknown")
    confidence = incident.get("rca_confidence")
    conf_str = f"{confidence:.0%}" if confidence is not None else "N/A"
    body = (
        f"*Human Approval Required*\n"
        f"Platform:   {platform}\n"
        f"Pipeline:   {incident.get('pipeline_name')}\n"
        f"Priority:   {incident.get('priority', 'TBD')}\n"
        f"RCA:        {incident.get('rca_hypothesis', 'N/A')}\n"
        f"Confidence: {conf_str}\n"
        f"Strategy:   {strategy}\n"
        f"Approve or Reject in the dashboard: {_dashboard_link(incident['id'])}"
    )
    _dispatch(subject, body)


def notify_incident_resolved(incident: dict[str, Any]) -> None:
    """Fire when an incident is resolved."""
    platform = incident.get("platform", "unknown").upper()
    subject = f"[{platform}] RESOLVED – {incident.get('pipeline_name')}"
    body = (
        f"*Incident Resolved*\n"
        f"Platform:  {platform}\n"
        f"Pipeline:  {incident.get('pipeline_name')}\n"
        f"Strategy:  {incident.get('fix_strategy', 'N/A')}\n"
        f"Resolved by: {incident.get('engineer_email', 'auto')}\n"
        f"Incident:  {incident.get('id')}"
    )
    _dispatch(subject, body)


def notify_fix_failed(incident: dict[str, Any]) -> None:
    """Fire when a fix attempt fails and requires manual intervention."""
    platform = incident.get("platform", "unknown").upper()
    subject = f"[{platform}] FIX FAILED – {incident.get('pipeline_name')} needs manual attention"
    body = (
        f"*Fix Execution Failed*\n"
        f"Platform:  {platform}\n"
        f"Pipeline:  {incident.get('pipeline_name')}\n"
        f"Strategy:  {incident.get('fix_strategy', 'N/A')}\n"
        f"Error:     {incident.get('error_message', '')[:200]}\n"
        f"Manual review required: {_dashboard_link(incident['id'])}"
    )
    _dispatch(subject, body)
