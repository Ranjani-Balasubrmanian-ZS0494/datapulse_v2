"""
routers/analytics.py
--------------------
Analytics endpoints for the DataPulse dashboard.
MTTR, auto-fix ratio, error categories, fix success rates, chat rounds.
"""
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func

from database import get_db
from models import Incident, Experience, ChatSession, FixRule

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/summary")
def analytics_summary(db: Session = Depends(get_db)):
    """Overall health metrics."""
    total     = db.query(Incident).count()
    resolved  = db.query(Incident).filter(Incident.status == "RESOLVED").count()
    rejected  = db.query(Incident).filter(Incident.status == "REJECTED").count()
    auto_fix  = db.query(Experience).filter(Experience.approval_round == 0).count()
    total_exp = db.query(Experience).count()

    return {
        "total_incidents":   total,
        "resolved":          resolved,
        "rejected":          rejected,
        "auto_fix_ratio":    round(auto_fix / total_exp, 2) if total_exp > 0 else 0,
        "auto_fix_count":    auto_fix,
    }


@router.get("/mttr")
def mttr_trend(days: int = 30, db: Session = Depends(get_db)):
    """Mean time to resolve trend over the last N days."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    incidents = (
        db.query(Incident)
        .filter(
            Incident.status == "RESOLVED",
            Incident.created_at >= since,
            Incident.updated_at.isnot(None),
        )
        .all()
    )

    by_day: dict[str, list[float]] = {}
    for inc in incidents:
        if inc.decided_at and inc.created_at:
            try:
                delta_min = (inc.decided_at - inc.created_at).total_seconds() / 60
                day = inc.created_at.strftime("%Y-%m-%d")
                by_day.setdefault(day, []).append(delta_min)
            except Exception:
                pass

    result = [
        {"date": day, "avg_minutes": round(sum(v) / len(v), 1)}
        for day, v in sorted(by_day.items())
    ]
    return result


@router.get("/error-categories")
def error_categories(db: Session = Depends(get_db)):
    """Count of incidents by error category."""
    rows = (
        db.query(Incident.rca_error_category, func.count(Incident.id))
        .filter(Incident.rca_error_category.isnot(None))
        .group_by(Incident.rca_error_category)
        .order_by(func.count(Incident.id).desc())
        .all()
    )
    return [{"category": r[0], "count": r[1]} for r in rows]


@router.get("/fix-strategies")
def fix_strategy_success(db: Session = Depends(get_db)):
    """Success rate per fix strategy based on experience records."""
    exps = db.query(Experience).filter(Experience.engineer_decision == "approve").all()
    stats: dict[str, dict] = {}
    for exp in exps:
        strat = exp.final_proposal or "unknown"
        if strat not in stats:
            stats[strat] = {"total": 0, "succeeded": 0}
        stats[strat]["total"] += 1
        if exp.outcome == "succeeded":
            stats[strat]["succeeded"] += 1

    return [
        {
            "strategy":     strat,
            "total":        v["total"],
            "succeeded":    v["succeeded"],
            "success_rate": round(v["succeeded"] / v["total"], 2) if v["total"] > 0 else 0,
        }
        for strat, v in sorted(stats.items(), key=lambda x: -x[1]["total"])
    ]


@router.get("/chat-rounds")
def chat_round_distribution(db: Session = Depends(get_db)):
    """Distribution of how many engineer messages before approval."""
    sessions = db.query(ChatSession).filter(ChatSession.status == "approved").all()
    dist: dict[int, int] = {}
    for s in sessions:
        r = s.approval_round or 0
        dist[r] = dist.get(r, 0) + 1

    return [{"rounds": k, "count": v} for k, v in sorted(dist.items())]


@router.get("/top-pipelines")
def top_pipelines(db: Session = Depends(get_db)):
    """Top pipelines by incident count."""
    rows = (
        db.query(Incident.pipeline_name, func.count(Incident.id))
        .filter(Incident.pipeline_name.isnot(None))
        .group_by(Incident.pipeline_name)
        .order_by(func.count(Incident.id).desc())
        .limit(10)
        .all()
    )
    return [{"pipeline": r[0], "count": r[1]} for r in rows]
