"""Routes for what the search may miss: the coverage report and the daily audit of hidden postings."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from jobgambit.core import audit, coverage

router = APIRouter(prefix="/api")


@router.get("/coverage")
def coverage_report():
    return coverage.report()


@router.get("/audit")
def audit_today():
    """Today's hidden postings to label (drawn on the first call of the day)."""
    return audit.sample()


class Label(BaseModel):
    label: str


@router.put("/audit/{key}")
def audit_label(key: str, body: Label):
    if body.label not in audit.LABELS:
        raise HTTPException(400, "label: good, ok or unsure")
    return audit.label(key, body.label)


@router.get("/audit/report")
def audit_report():
    return audit.report()
