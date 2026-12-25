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


def analyze_csv(csv_text: str, goals: dict[str, Any]) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = list(reader)

    transactions: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    uncategorized: list[dict[str, Any]] = []
    missing: list[str] = []

    raw_total = 0.0
    net_total = 0.0

    for idx, row in enumerate(rows, start=1):
        amount_val = 0.0
        found_amount = False
        category = ""

        for k, v in row.items():
            if not k or v is None:
                continue
            key_l = k.strip().lower()
            val_s = str(v).strip()
            if "category" in key_l or "type" in key_l:
                category = val_s
            if any(w in key_l for w in ("amount", "total", "revenue", "sales", "cost", "expense")):
                cleaned = val_s.replace("$", "").replace(",", "").strip()
                try:
                    amount_val = float(cleaned)
                    found_amount = True
                except ValueError:
                    pass

        if not found_amount:
            missing.append(f"Row {idx} missing numeric amount")

        raw_total += amount_val
        tx = {
            "id": idx,
            "category": category or "uncategorized",
            "amount": round(amount_val, 2),
            "raw": row,
        }
        transactions.append(tx)

        if not category:
            uncategorized.append(tx)

    net_total = raw_total
    target_margin = float(goals.get("margin", 0) or 0)
    estimated_margin = round((net_total / raw_total * 100.0), 2) if raw_total else 0.0

    leaks = []
    if uncategorized:
        leaks.append({
            "type": "uncategorized_transactions",
            "count": len(uncategorized),
            "note": "Review uncategorized rows to confirm deductible or billable items.",
        })
    if estimated_margin < target_margin:
        leaks.append({
            "type": "margin_gap",
            "targetMargin": target_margin,
            "actualMargin": estimated_margin,
            "gap": round(target_margin - estimated_margin, 2),
        })

    return {
        "transactions": transactions,
        "excluded": excluded,
        "rawTotal": round(raw_total, 2),
        "netTotal": round(net_total, 2),
        "uncategorized": uncategorized,
        "missing": missing,
        "leaks": leaks,
        "margins": {
            "target": target_margin,
            "estimated": estimated_margin,
            "gap": round(estimated_margin - target_margin, 2),
        },
        "ticket": {
            "goal": goals.get("ticket"),
            "rowCount": len(rows),
        },
    }


def build_pdf_bytes(audit_data: dict[str, Any], goals: dict[str, Any]) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "Trades Profit Compass - Audit Report", ln=True)

    pdf.set_font("Helvetica", "", 11)
    pdf.ln(4)
    for key in ("rawTotal", "netTotal"):
        pdf.cell(0, 8, f"{key}: {audit_data.get(key)}", ln=True)

    margins = audit_data.get("margins", {})
    pdf.cell(0, 8, f"margins: {margins}", ln=True)
    pdf.cell(0, 8, f"transactions_count: {len(audit_data.get('transactions', []))}", ln=True)
    pdf.cell(0, 8, f"leaks_count: {len(audit_data.get('leaks', []))}", ln=True)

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
    return analyze_csv(payload.csv, payload.goals)


@app.post("/audit/pdf", dependencies=[Depends(verify_token)])
def run_audit_pdf(payload: AuditRequest):
    audit_data = analyze_csv(payload.csv, payload.goals)
    pdf_bytes = build_pdf_bytes(audit_data, payload.goals)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="audit-report.pdf"'},
    )
