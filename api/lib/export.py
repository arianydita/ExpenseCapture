"""CSV and PDF exports (PRD US14). CSV cells are escaped against formula injection (§15.2 A05)."""
from __future__ import annotations

import csv
import io
from xml.sax.saxutils import escape

from .security import csv_safe

COLUMNS = ["receipt_id", "merchant", "date", "category", "original_amount", "currency", "tax", "service", "others",
           "rate", "rate_date", "rate_source", "converted_amount", "report_currency", "amount_idr", "pax",
           "flags", "pax_shares"]


def rows_for(claim: dict, receipts: list[dict]) -> list[dict]:
    out = []
    for r in receipts:
        f = r["fields"]
        conv = r.get("conversions", {}).get(claim["report_currency"]) or {}
        idr = r.get("conversions", {}).get("IDR") or {}
        out.append({
            "receipt_id": r["id"], "merchant": f.get("merchant"), "date": f.get("date"),
            "category": f.get("category"), "original_amount": f.get("total"), "currency": f.get("currency"),
            "tax": f.get("tax"), "service": f.get("service"), "others": f.get("others"),
            "pax": "; ".join(r.get("pax_names") or []),
            "rate": conv.get("rate"), "rate_date": conv.get("rate_date"), "rate_source": conv.get("source"),
            "converted_amount": conv.get("converted_amount"), "report_currency": claim["report_currency"],
            "amount_idr": idr.get("converted_amount"),
            "flags": "; ".join(fl["message"] for fl in r.get("flags", []) if not fl.get("resolved")),
            "pax_shares": "; ".join(f"{s['name']} ({s['department']}): {s['share']}" for s in r.get("shares", [])),
        })
    return out


def to_csv(claim: dict, receipts: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS)
    w.writeheader()
    for row in rows_for(claim, receipts):
        w.writerow({k: csv_safe(v) for k, v in row.items()})
    return buf.getvalue().encode("utf-8-sig")


def to_pdf(claim: dict, receipts: list[dict], pax: list[dict], approvals: list[dict], owner: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = getSampleStyleSheet()
    small = st["BodyText"].clone("small", fontSize=8, leading=10)
    P = lambda t, s=small: Paragraph(escape("" if t is None else str(t)), s)  # noqa: E731
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title="Expense claim")
    story = [Paragraph("Expense Claim", st["Title"]),
             P(f"Claimant: {owner.get('name')} ({owner.get('department')}) · Status: {claim['status']} · "
               f"Policy version: {claim.get('policy_version_no') or '-'}", st["BodyText"]),
             P(f"Purpose: {claim['purpose']} · Trip: {claim['trip_start']} to {claim['trip_end']} · "
               f"Destinations: {', '.join(claim['destinations'])}", st["BodyText"]),
             P(f"Total: {claim['report_currency']} {claim.get('total_report') or '-'} · IDR {claim.get('total_idr') or '-'}"
               f" · Pax: {claim['pax_count']}", st["BodyText"]), Spacer(1, 6)]
    if pax:
        story += [P("Pax: " + "; ".join(f"{p['name']} ({p['department']})" for p in pax), st["BodyText"]),
                  Spacer(1, 6)]
    head = ["Merchant", "Date", "Category", "Original", "Tax / Service / Others", "Rate (date)",
            f"{claim['report_currency']}", "IDR", "Flags"]
    data = [[P(h) for h in head]]
    for r in rows_for(claim, receipts):
        data.append([P(r["merchant"]), P(r["date"]), P(r["category"]),
                     P(f"{r['currency'] or ''} {r['original_amount'] or ''}"),
                     P(f"{r['tax'] or '-'} / {r['service'] or '-'} / {r['others'] or '-'}"),
                     P(f"{r['rate'] or '-'} ({r['rate_date'] or '-'})"), P(r["converted_amount"]),
                     P(r["amount_idr"]), P(r["flags"])])
    t = Table(data, colWidths=[38 * mm, 20 * mm, 20 * mm, 26 * mm, 30 * mm, 34 * mm, 24 * mm, 26 * mm, 52 * mm], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3864")),
                           ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [t, Spacer(1, 8), Paragraph("Approvals", st["Heading3"])]
    for a in approvals or [{"step": "-", "decision": "none yet", "comment": None, "decided_at": ""}]:
        story.append(P(f"{a['step']}: {a['decision']} {('- ' + a['comment']) if a.get('comment') else ''} "
                       f"{a.get('decided_at') or ''}", st["BodyText"]))
    story.append(Spacer(1, 6))
    story.append(P("Amounts converted with Frankfurter API rates for each receipt date. Generated by ExpenseCapture "
                   "(demo).", small))
    doc.build(story)
    return buf.getvalue()
