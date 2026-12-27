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


def _pdf_safe_text(value: Any) -> str:
    text = str(value)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def build_pdf_bytes(audit_data: dict[str, Any], goals: dict[str, Any]) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)

    # Page 1: Executive Summary & Goals
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "Trades Profit Compass - Full Owner Report", ln=True)

    pdf.set_font("Helvetica", "B", 12)
    pdf.ln(2)
    pdf.cell(0, 8, "Executive Summary", ln=True)
    pdf.set_font("Helvetica", "", 11)
    for key in ("rawTotal", "netTotal"):
        pdf.cell(0, 7, _pdf_safe_text(f"{key}: {audit_data.get(key)}"), ln=True)
    pdf.multi_cell(0, 7, _pdf_safe_text(f"margins: {audit_data.get('margins', {})}"))
    pdf.multi_cell(0, 7, _pdf_safe_text(f"ticket: {audit_data.get('ticket', {})}"))

    pdf.set_font("Helvetica", "B", 12)
    pdf.ln(4)
    pdf.cell(0, 8, "Goals", ln=True)
    pdf.set_font("Helvetica", "", 11)
    if goals:
        for k, v in goals.items():
            pdf.cell(0, 7, _pdf_safe_text(f"{k}: {v}"), ln=True)
    else:
        pdf.cell(0, 7, "No goals provided.", ln=True)

    # Page 2: Money Leaks & 90-Day Action Plan
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "Money Leaks & 90-Day Action Plan", ln=True)

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, "Detected Leaks", ln=True)
    pdf.set_font("Helvetica", "", 10)
    leaks = audit_data.get("leaks") or []
    if leaks:
        for leak in leaks:
            pdf.multi_cell(0, 6, _pdf_safe_text(f"- {leak}"))
    else:
        pdf.cell(0, 6, "- No leaks flagged.", ln=True)

    missing = audit_data.get("missing") or []
    if missing:
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 8, "Missing / Incomplete Rows", ln=True)
        pdf.set_font("Helvetica", "", 10)
        for item in missing[:50]:
            pdf.multi_cell(0, 6, _pdf_safe_text(f"- {item}"))

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, "90-Day Action Plan", ln=True)
    pdf.set_font("Helvetica", "", 10)
    plan_lines = [
        "Days 1-30: Categorize unmapped transactions, verify material/supply costs, and confirm target margin.",
        "Days 31-60: Raise quotes on low-margin jobs and tighten minimum ticket thresholds.",
        "Days 61-90: Re-run CSV audit, track margin gap closure, and lock in quarterly pricing reviews.",
    ]
    for line in plan_lines:
        pdf.multi_cell(0, 6, _pdf_safe_text(line))

    # Page 3+: Transaction Evidence Appendix
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "Appendix: Transaction Evidence", ln=True)

    txs = audit_data.get("transactions") or []
    excluded = audit_data.get("excluded") or []
    uncategorized = audit_data.get("uncategorized") or []
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(
        0,
        7,
        f"Transactions: {len(txs)} | Uncategorized: {len(uncategorized)} | Excluded: {len(excluded)}",
        ln=True,
    )
    pdf.ln(2)

    for tx in txs[:120]:
        line = f"#{tx.get('id')} | {tx.get('category')} | {tx.get('amount')}"
        pdf.multi_cell(0, 5.5, _pdf_safe_text(line))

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
