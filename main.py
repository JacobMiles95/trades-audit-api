import csv
import io
import os
from typing import Any
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from fpdf import FPDF

app = FastAPI()
security = HTTPBearer()

API_TOKEN = os.getenv("AUDIT_API_TOKEN", "change-me-in-production")


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if credentials.credentials != API_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing token",
        )
    return credentials.credentials


class AuditRequest(BaseModel):
    csv: str
    goals: dict[str, Any] = {}


def parse_csv_summary(csv_text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = list(reader)
    total_revenue = 0.0
    total_cost = 0.0
    numeric_cols = 0

    for row in rows:
        for k, v in row.items():
            if not v:
                continue
            cleaned = v.replace("$", "").replace(",", "").strip()
            try:
                num = float(cleaned)
            except ValueError:
                continue
            key_l = (k or "").lower()
            if any(w in key_l for w in ("revenue", "sales", "amount", "total", "income")):
                total_revenue += num
                numeric_cols += 1
            elif any(w in key_l for w in ("cost", "expense", "cogs", "labor", "material")):
                total_cost += num

    profit = total_revenue - total_cost
    margin = (profit / total_revenue * 100.0) if total_revenue > 0 else 0.0
    return {
        "row_count": len(rows),
        "numeric_signals": numeric_cols,
        "total_revenue": round(total_revenue, 2),
        "total_cost": round(total_cost, 2),
        "estimated_profit": round(profit, 2),
        "estimated_margin_pct": round(margin, 2),
    }


def build_pdf_bytes(summary: dict[str, Any], goals: dict[str, Any]) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "Trades Profit Compass - Audit Report", ln=True)

    pdf.set_font("Helvetica", "", 11)
    pdf.ln(4)
    for k, v in summary.items():
        pdf.cell(0, 8, f"{k}: {v}", ln=True)

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Goals", ln=True)
    pdf.set_font("Helvetica", "", 11)
    for k, v in goals.items():
        pdf.cell(0, 8, f"{k}: {v}", ln=True)

    out = pdf.output()
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/audit", dependencies=[Depends(verify_token)])
def run_audit(payload: AuditRequest):
    summary = parse_csv_summary(payload.csv)
    target_margin = float(payload.goals.get("margin", 0) or 0)
    gap = round(summary["estimated_margin_pct"] - target_margin, 2)
    return {
        "status": "ok",
        "summary": summary,
        "goals": payload.goals,
        "margin_gap_pct": gap,
        "findings": [
            f"Processed {summary['row_count']} CSV rows.",
            f"Estimated margin is {summary['estimated_margin_pct']}% vs target {target_margin}%.",
        ],
    }


@app.post("/audit/pdf", dependencies=[Depends(verify_token)])
def run_audit_pdf(payload: AuditRequest):
    summary = parse_csv_summary(payload.csv)
    pdf_bytes = build_pdf_bytes(summary, payload.goals)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="audit-report.pdf"'},
    )
