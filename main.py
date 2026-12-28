import os
from typing import Any
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from fpdf import FPDF

from adapters import normalize_csv_rows

app = FastAPI()
security = HTTPBearer()

API_TOKEN = os.getenv("AUDIT_API_TOKEN", "change-me-in-production")

MARKETING_KEYWORDS = (
    "ads", "ad spend", "lsa", "google ads", "facebook", "meta",
    "instagram", "nextdoor", "yelp", "angi", "thumbtack", "marketing",
    "billboard", "flyer", "yard sign", "mailer", "seo", "ppc",
)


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
    source: str | None = None


def analyze_csv(
    csv_text: str,
    goals: dict[str, Any],
    source_hint: str | None = None,
) -> dict[str, Any]:
    normalized = normalize_csv_rows(csv_text, source_hint=source_hint)
    norm_rows = normalized["rows"]

    transactions: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    uncategorized: list[dict[str, Any]] = []
    missing: list[str] = []

    raw_total = 0.0
    net_total = 0.0

    for row in norm_rows:
        idx = row["row_number"]
        raw_row = row["raw"]
        amount_val = row["amount"]
        category = (row["category"] or "").strip()

        if amount_val is None:
            missing.append(f"Row {idx} missing numeric amount")
            numeric_amount = 0.0
        else:
            numeric_amount = float(amount_val)

        raw_total += numeric_amount
        tx = {
            "id": idx,
            "category": category or "uncategorized",
            "amount": round(numeric_amount, 2),
            "raw": raw_row,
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
            "rowCount": len(norm_rows),
            "detectedSource": normalized["source"],
            "skippedFooterRows": normalized["skipped_footer_rows"],
        },
    }


def calculate_roi_summary(
    audit_data: dict[str, Any],
    audit_fee: float = 350.0,
    quarterly_fee: float = 300.0,
    realization_rate: float = 0.15,
) -> dict[str, Any]:
    leaks = audit_data.get("leaks") or []
    raw_exposure = 0.0
    for leak in leaks:
        if isinstance(leak, dict):
            raw_exposure += float(leak.get("annualImpact") or leak.get("gap") or 0.0)

    estimated_annual_recovery = round(raw_exposure * realization_rate, 2)
    monthly_recovery = round(estimated_annual_recovery / 12.0, 2)

    payback_days = (
        round((audit_fee / monthly_recovery) * 30.0, 1)
        if monthly_recovery > 0
        else None
    )
    audit_roi_multiple = (
        round((estimated_annual_recovery - audit_fee) / audit_fee, 1)
        if audit_fee > 0
        else 0.0
    )

    year1_total_cost = round(audit_fee + (quarterly_fee * 3), 2)
    year1_net_after_quarterly = round(estimated_annual_recovery - year1_total_cost, 2)

    return {
        "auditFee": audit_fee,
        "realizationRatePct": round(realization_rate * 100, 1),
        "estimatedAnnualRecovery": estimated_annual_recovery,
        "estimatedMonthlyRecovery": monthly_recovery,
        "paybackDaysEstimate": payback_days,
        "auditRoiMultiple": audit_roi_multiple,
        "quarterlyConversion": {
            "quarterlyFee": quarterly_fee,
            "year1TotalCostWithAudit": year1_total_cost,
            "year1NetBenefit": year1_net_after_quarterly,
        },
    }


def summarize_marketing_spend(
    transactions: list[dict[str, Any]],
    completed_jobs: int = 0,
) -> dict[str, Any]:
    ad_spend = 0.0
    revenue = 0.0
    channel_totals: dict[str, float] = {}
    marketing_rows = 0

    for tx in transactions:
        cat = str(tx.get("category") or "").lower()
        raw = tx.get("raw") or {}
        blob = f"{cat} {' '.join(str(v).lower() for v in raw.values() if v is not None)}"
        amt = float(tx.get("amount") or 0.0)

        if any(k in blob for k in MARKETING_KEYWORDS):
            spend = abs(amt)
            ad_spend += spend
            marketing_rows += 1
            matched_key = next((k for k in MARKETING_KEYWORDS if k in blob), "other_marketing")
            channel_totals[matched_key] = round(channel_totals.get(matched_key, 0.0) + spend, 2)
        elif amt > 0:
            revenue += amt

    mer = round(revenue / ad_spend, 2) if ad_spend > 0 else None
    cost_per_job = round(ad_spend / completed_jobs, 2) if completed_jobs > 0 else None

    flags = []
    if ad_spend > 0 and revenue == 0:
        flags.append("Marketing spend detected with no matched revenue rows in export.")
    if mer is not None and mer < 4.0:
        flags.append("Low MER (<4.0x): tighten targeting or audit low-margin jobs before scaling ads.")

    return {
        "adSpend": round(ad_spend, 2),
        "marketingRowCount": marketing_rows,
        "mer": mer,
        "costPerJob": cost_per_job,
        "byChannel": channel_totals,
        "flags": flags,
    }


def _pdf_safe_text(value: Any) -> str:
    text = str(value)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _write_wrapped(pdf: FPDF, text: str, h: float = 6.5) -> None:
    pdf.set_x(pdf.l_margin)
    usable_w = max(40.0, pdf.w - pdf.l_margin - pdf.r_margin)
    pdf.multi_cell(usable_w, h, _pdf_safe_text(text), new_x="LMARGIN", new_y="NEXT")


def build_pdf_bytes(audit_data: dict[str, Any], goals: dict[str, Any]) -> bytes:
    txs = audit_data.get("transactions") or []
    roi = calculate_roi_summary(audit_data)
    marketing = summarize_marketing_spend(txs, completed_jobs=len(txs))

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)

    # Page 1: Executive Summary, Goals & Client ROI Snapshot
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    _write_wrapped(pdf, "Trades Profit Compass - Full Owner Report", h=10)

    pdf.set_font("Helvetica", "B", 12)
    pdf.ln(2)
    _write_wrapped(pdf, "Executive Summary", h=8)
    pdf.set_font("Helvetica", "", 11)
    for key in ("rawTotal", "netTotal"):
        _write_wrapped(pdf, f"{key}: {audit_data.get(key)}", h=7)
    _write_wrapped(pdf, f"margins: {audit_data.get('margins', {})}", h=7)
    _write_wrapped(pdf, f"ticket: {audit_data.get('ticket', {})}", h=7)

    pdf.set_font("Helvetica", "B", 12)
    pdf.ln(4)
    _write_wrapped(pdf, "Goals", h=8)
    pdf.set_font("Helvetica", "", 11)
    if goals:
        for k, v in goals.items():
            _write_wrapped(pdf, f"{k}: {v}", h=7)
    else:
        _write_wrapped(pdf, "No goals provided.", h=7)

    pdf.set_font("Helvetica", "B", 12)
    pdf.ln(4)
    _write_wrapped(pdf, "Client ROI & Payback Calculator", h=8)
    pdf.set_font("Helvetica", "", 10)
    payback = (
        f"{roi['paybackDaysEstimate']} days"
        if roi["paybackDaysEstimate"] is not None
        else "N/A (no quantified exposure in export)"
    )
    _write_wrapped(pdf, f"Standard Audit Fee: ${roi['auditFee']:,.2f}", h=6.5)
    _write_wrapped(
        pdf,
        f"Conservative Recovery ({roi['realizationRatePct']}%): "
        f"${roi['estimatedAnnualRecovery']:,.2f}/yr (${roi['estimatedMonthlyRecovery']:,.2f}/mo)",
        h=6.5,
    )
    _write_wrapped(
        pdf,
        f"Estimated Payback Period: {payback} | Year 1 Audit ROI: {roi['auditRoiMultiple']}x",
        h=6.5,
    )
    qc = roi["quarterlyConversion"]
    _write_wrapped(
        pdf,
        f"Quarterly Plan (${qc['quarterlyFee']:,.2f}/qtr): "
        f"Year 1 Cost ${qc['year1TotalCostWithAudit']:,.2f} | Net Benefit ${qc['year1NetBenefit']:,.2f}",
        h=6.5,
    )

    # Page 2: Marketing & Ad-Spend Tracking, Money Leaks & 90-Day Action Plan
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    _write_wrapped(pdf, "Marketing, Leaks & 90-Day Action Plan", h=10)

    pdf.set_font("Helvetica", "B", 11)
    _write_wrapped(pdf, "Marketing & Ad-Spend Tracking", h=8)
    pdf.set_font("Helvetica", "", 10)
    mer_str = f"{marketing['mer']}x" if marketing["mer"] is not None else "N/A"
    cpj_str = f"${marketing['costPerJob']:,.2f}" if marketing["costPerJob"] is not None else "N/A"
    _write_wrapped(
        pdf,
        f"Ad Spend: ${marketing['adSpend']:,.2f} ({marketing['marketingRowCount']} rows) | "
        f"MER: {mer_str} | Cost/Job: {cpj_str}",
        h=6.5,
    )
    by_channel = marketing.get("byChannel") or {}
    if by_channel:
        for ch, amt in by_channel.items():
            _write_wrapped(pdf, f"  - {ch}: ${amt:,.2f}", h=6)
    else:
        _write_wrapped(pdf, "  - No marketing/ad-spend rows matched keywords.", h=6)
    for flag in marketing.get("flags") or []:
        _write_wrapped(pdf, f"  ! {flag}", h=6)

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11)
    _write_wrapped(pdf, "Detected Leaks", h=8)
    pdf.set_font("Helvetica", "", 10)
    leaks = audit_data.get("leaks") or []
    if leaks:
        for leak in leaks:
            _write_wrapped(pdf, f"- {leak}", h=6)
    else:
        _write_wrapped(pdf, "- No leaks flagged.", h=6)

    missing = audit_data.get("missing") or []
    if missing:
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 11)
        _write_wrapped(pdf, "Missing / Incomplete Rows", h=8)
        pdf.set_font("Helvetica", "", 10)
        for item in missing[:50]:
            _write_wrapped(pdf, f"- {item}", h=6)

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 11)
    _write_wrapped(pdf, "90-Day Action Plan", h=8)
    pdf.set_font("Helvetica", "", 10)
    plan_lines = [
        "Days 1-30: Categorize unmapped transactions, verify material/supply costs, and confirm target margin.",
        "Days 31-60: Raise quotes on low-margin jobs and tighten minimum ticket thresholds.",
        "Days 61-90: Re-run CSV audit, track margin gap closure, and lock in quarterly pricing reviews.",
    ]
    for line in plan_lines:
        _write_wrapped(pdf, line, h=6)

    # Page 3+: Transaction Evidence Appendix
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    _write_wrapped(pdf, "Appendix: Transaction Evidence", h=10)

    excluded = audit_data.get("excluded") or []
    uncategorized = audit_data.get("uncategorized") or []
    pdf.set_font("Helvetica", "", 10)
    _write_wrapped(
        pdf,
        f"Transactions: {len(txs)} | Uncategorized: {len(uncategorized)} | Excluded: {len(excluded)}",
        h=7,
    )
    pdf.ln(2)

    for tx in txs[:120]:
        line = f"#{tx.get('id')} | {tx.get('category')} | {tx.get('amount')}"
        _write_wrapped(pdf, line, h=5.5)

    raw_out = pdf.output()
    if isinstance(raw_out, (bytes, bytearray)):
        return bytes(raw_out)
    return str(raw_out).encode("latin-1", errors="replace")


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/audit", dependencies=[Depends(verify_token)])
def run_audit(payload: AuditRequest):
    return analyze_csv(payload.csv, payload.goals, source_hint=payload.source)


@app.post("/audit/pdf", dependencies=[Depends(verify_token)])
def run_audit_pdf(payload: AuditRequest):
    try:
        audit_data = analyze_csv(payload.csv, payload.goals, source_hint=payload.source)
        pdf_bytes = build_pdf_bytes(audit_data, payload.goals)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="audit-report.pdf"'},
        )
    except Exception as exc:
        print("PDF_EXPORT_ERROR:", repr(exc))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"PDF generation failed: {type(exc).__name__}: {exc}",
        )
