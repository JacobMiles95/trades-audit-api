import csv
import io
import re
from typing import Any

SOURCE_ALIASES: dict[str, dict[str, list[str]]] = {
    "servicetitan": {
        "amount": ["total", "invoice total", "subtotal", "amount", "net amount"],
        "category": ["business unit", "job type", "category", "trade"],
        "vendor": ["vendor", "supplier", "customer", "location"],
        "job_id": ["job #", "invoice #", "job number", "invoice number"],
        "date": ["completion date", "invoice date", "created date", "date"],
        "hours": ["labor hours", "hours", "tech hours"],
    },
    "jobber": {
        "amount": ["total", "line item total", "amount", "price"],
        "category": ["line item", "type", "category", "service"],
        "vendor": ["client name", "vendor", "payee", "customer"],
        "job_id": ["invoice #", "job #", "quote #"],
        "date": ["issued date", "completed date", "date"],
        "hours": ["hours", "duration", "qty"],
    },
    "housecall_pro": {
        "amount": ["total amount", "price", "amount", "total"],
        "category": ["job type", "line item", "category", "tag"],
        "vendor": ["customer name", "vendor", "company"],
        "job_id": ["job #", "invoice #", "work order"],
        "date": ["scheduled date", "completed date", "date"],
        "hours": ["labor hours", "hours"],
    },
    "quickbooks": {
        "amount": ["amount", "debit", "credit", "balance"],
        "category": ["account", "distribution account", "category", "account full name"],
        "vendor": ["name", "vendor", "payee", "customer"],
        "job_id": ["num", "ref no.", "doc num", "invoice no."],
        "date": ["date", "transaction date"],
        "hours": ["qty", "quantity", "hours"],
    },
}

GENERIC_ALIASES = {
    "amount": ["amount", "total", "revenue", "sales", "cost", "expense", "debit", "credit"],
    "category": ["category", "type", "account", "job type", "line item"],
    "vendor": ["vendor", "merchant", "payee", "client", "customer", "name"],
    "job_id": ["id", "job", "invoice", "ref", "num"],
    "date": ["date", "posted", "created"],
    "hours": ["hours", "hrs", "labor hours", "qty"],
}


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def _parse_money(raw: Any) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    negative = s.startswith("(") and s.endswith(")")
    cleaned = re.sub(r"[^0-9.\-]", "", s)
    if not cleaned or cleaned in {"-", "."}:
        return None
    try:
        val = float(cleaned)
        return -abs(val) if negative else val
    except ValueError:
        return None


def detect_source(headers: list[str], hint: str | None = None) -> str:
    if hint and hint.lower() in SOURCE_ALIASES:
        return hint.lower()
    norm_headers = {_norm(h) for h in headers if h}
    scores: dict[str, int] = {k: 0 for k in SOURCE_ALIASES}
    for source, fields in SOURCE_ALIASES.items():
        for aliases in fields.values():
            for alias in aliases:
                if alias in norm_headers:
                    scores[source] += 2
                elif any(alias in h for h in norm_headers):
                    scores[source] += 1
    best_source, best_score = max(scores.items(), key=lambda item: item[1])
    return best_source if best_score >= 3 else "generic"


def _find_col(headers: list[str], aliases: list[str]) -> str | None:
    lookup = {_norm(h): h for h in headers if h}
    for alias in aliases:
        if alias in lookup:
            return lookup[alias]
    for alias in aliases:
        for norm_h, orig_h in lookup.items():
            if alias in norm_h:
                return orig_h
    return None


def normalize_csv_rows(csv_text: str, source_hint: str | None = None) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text))
    headers = reader.fieldnames or []
    source = detect_source(headers, source_hint)
    field_map = SOURCE_ALIASES.get(source, GENERIC_ALIASES)

    mapped = {
        key: _find_col(headers, aliases) or _find_col(headers, GENERIC_ALIASES[key])
        for key, aliases in field_map.items()
    }
    debit_col = _find_col(headers, ["debit"])
    credit_col = _find_col(headers, ["credit"])

    normalized_rows: list[dict[str, Any]] = []
    skipped_footer_rows = 0

    for idx, row in enumerate(reader, start=1):
        first_val = str(row.get(headers[0], "") if headers else "").strip().lower()
        if first_val in {"total", "grand total", "report total", ""}:
            if not any((v or "").strip() for v in row.values()):
                skipped_footer_rows += 1
                continue
            if first_val.startswith("total") or first_val.startswith("grand total"):
                skipped_footer_rows += 1
                continue

        amount = _parse_money(row.get(mapped["amount"])) if mapped["amount"] else None
        if source == "quickbooks" and debit_col and credit_col:
            debit = _parse_money(row.get(debit_col)) or 0.0
            credit = _parse_money(row.get(credit_col)) or 0.0
            if debit or credit:
                amount = round(debit - credit, 2)

        hours = _parse_money(row.get(mapped["hours"])) if mapped["hours"] else None
        category = str(row.get(mapped["category"], "") or "").strip()
        vendor = str(row.get(mapped["vendor"], "") or "").strip()
        job_id = str(row.get(mapped["job_id"], "") or "").strip()
        date = str(row.get(mapped["date"], "") or "").strip()

        normalized_rows.append({
            "row_number": idx,
            "date": date,
            "vendor": vendor,
            "category": category,
            "job_id": job_id,
            "hours": hours,
            "amount": amount,
            "raw": row,
        })

    return {
        "source": source,
        "mapped_columns": mapped,
        "skipped_footer_rows": skipped_footer_rows,
        "rows": normalized_rows,
    }
