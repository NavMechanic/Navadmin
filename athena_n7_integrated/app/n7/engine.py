"""Deterministic N7 finance engine: pure functions, no I/O, no clock, no model.

    N7.1 ingestion      material baseline re-derived from the N5 quotations (BOM coverage, MPN, quote
                        evidence, calculated cost); development, manufacturing and allowance entries
    N7.2 cost engineering
                        Baseline = material + development + manufacturing
                        Revised  = Baseline + Additional (allowances + added costs) + Contingency
                        Margin % = (Revenue - Revised) / Revenue × 100
                        P_min    = Project (revised) cost / (1 - target margin)
    N7.3 working capital  end-of-day balances on every receipt / payment date vs the cash buffer
    N7.4 stress (illustrative)  material / non-material escalation, added costs, customer delay
    N7.5 guardrails       BLOCK > REWORK > INTERNAL_FINANCE_DRAFT_READY

All arithmetic is ``Decimal`` through the helpers in ``app.rules``, which N0 uses to recompute the
released dossier. Nothing here is accounting, tax / GST, bank or lender logic.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Optional

from ..rules import (applicable_break, contingency_amount, contribution_margin_pct, daily_cash, extended_cost,
                     minimum_balance, minimum_selling_price, normalize_mpn, order_quantity, revised_cost,
                     stress_movements)
from .models import FinanceCaseRequest, N7Finding

ENGINE_VERSION = "n7-engine/1.0.0"
ZERO = Decimal(0)

# code → (outcome, stage, description)
RULES: dict[str, tuple[str, str, str]] = {
    "MATERIAL_BASELINE_INVALID": ("BLOCK", "N7.1", "N5 quotations do not re-derive to the stated material cost"),
    "QUANTITY_MISMATCH": ("REWORK", "N7.1", "N6 quantity differs from the N5 build quantity"),
    "MANUFACTURING_TOTAL_MISMATCH": ("REWORK", "N7.1", "a manufacturing / testing total ≠ unit amount × quantity"),
    "EVIDENCE_UNRESOLVED": ("REWORK", "N7.1", "cost evidence names an N0 artifact that does not resolve to PASS"),
    "MARGIN_BELOW_POLICY": ("BLOCK", "N7.2", "contribution margin below the internal policy minimum"),
    "RECEIPTS_EXCEED_REVENUE": ("BLOCK", "N7.3", "scheduled customer receipts exceed planned revenue"),
    "COSTS_NOT_IN_CASH_SCHEDULE": ("REWORK", "N7.3", "a planned cost is not fully represented in the payments"),
    "CASH_SCHEDULE_EXCEEDS_COST": ("REWORK", "N7.3", "payments for a cost exceed its planned amount"),
    "MOVEMENT_BEFORE_OPENING": ("REWORK", "N7.3", "a receipt or payment is dated before the funding as-of date"),
    "CASH_BUFFER_BREACH": ("BLOCK", "N7.3", "the cash balance falls below the required buffer (unfunded)"),
    "STRESS_BUFFER_BREACH": ("REWORK", "N7.4", "the stress scenario breaches the cash buffer"),
    "RECEIPTS_PARTIALLY_SCHEDULED": ("INFO", "N7.3", "part of the revenue has no scheduled receipt"),
    "NO_WARRANTY_ALLOWANCE": ("INFO", "N7.2", "no warranty allowance entry"),
    "NO_FINANCING_ALLOWANCE": ("INFO", "N7.2", "no financing allowance entry"),
    "STRESS_MARGIN_BELOW_POLICY": ("INFO", "N7.4", "the illustrative stressed margin is below policy"),
    "SIMULATED_FUNDING": ("INFO", "N7.3", "funding is simulated, not bank-confirmed"),
    "SYNTHETIC_DRAFT": ("INFO", "N7.5", "explicitly labelled synthetic draft"),
}


class Findings:
    def __init__(self) -> None:
        self.items: list[N7Finding] = []

    def add(self, code: str, message: str) -> None:
        outcome, stage, _ = RULES[code]
        self.items.append(N7Finding(code=code, outcome=outcome, stage=stage, message=message))


def decide(findings: list[N7Finding]) -> str:
    outcomes = {f.outcome for f in findings}
    return "BLOCK" if "BLOCK" in outcomes else "REWORK" if "REWORK" in outcomes else "INTERNAL_FINANCE_DRAFT_READY"


def material_baseline(sourcing: dict, bom_items: list[dict]) -> tuple[Decimal, list[dict], list[str]]:
    """Re-derive the material cost from the N5 selected quotations; returns (total, lines, problems)."""
    problems, lines, total = [], [], ZERO
    for ln in sourcing.get("lines") or []:
        try:
            q = order_quantity(int(ln["q_required"]), int(ln["moq"]), int(ln["pack_multiple"]))
            brk = applicable_break([(int(b["min_qty"]), Decimal(str(b["unit_price"]))) for b in ln["price_breaks"]], q)
            ext = extended_cost(q, brk[1], [Decimal(str(c["amount"])) for c in ln.get("line_charges") or []])
            rate = Decimal(str(ln["fx_rate"])) if ln.get("fx_rate") is not None else Decimal(1)
            base = ext * rate
        except (KeyError, TypeError, ValueError):
            problems.append(f"line {ln.get('line')}: quotation figures are incomplete")
            continue
        if q != ln.get("q_order") or Decimal(str(ln.get("extended_cost_base"))) != base:
            problems.append(f"line {ln.get('line')}: stated cost {ln.get('extended_cost_base')} ≠ re-derived {base}")
        if not ln.get("quote_sha256") or len(str(ln.get("quote_sha256"))) != 64:
            problems.append(f"line {ln.get('line')}: no quote evidence hash")
        if normalize_mpn(ln.get("quoted_mpn")) != normalize_mpn(ln.get("mpn")):
            problems.append(f"line {ln.get('line')}: quoted MPN {ln.get('quoted_mpn')} ≠ BOM MPN {ln.get('mpn')}")
        total += base
        lines.append({"line": ln.get("line"), "mpn": ln.get("mpn"), "supplier_id": ln.get("supplier_id"),
                      "quote_sha256": ln.get("quote_sha256"), "q_order": q, "unit_price": str(brk[1]),
                      "extended_cost_base": str(base)})
    covered = {ln.get("line") for ln in sourcing.get("lines") or []}
    missing = [i.get("line") for i in bom_items if not i.get("dnp") and i.get("line") not in covered]
    if missing:
        problems.append(f"BOM lines {missing} have no selected quotation")
    if Decimal(str(sourcing.get("indicative_total"))) != total:
        problems.append(f"N5 indicative total {sourcing.get('indicative_total')} ≠ Σ lines {total}")
    return total, lines, problems


def analyze(case: FinanceCaseRequest, sourcing: dict, bom_items: list[dict], terms: dict,
            unresolved: dict[str, str], min_margin_pct: Decimal, default_target: Decimal) -> dict[str, Any]:
    f = Findings()
    qty = int(sourcing["build_quantity"])
    unit_price = Decimal(str(terms["unit_price"]))
    # N7.1 ------------------------------------------------------------------------------------
    material, mlines, problems = material_baseline(sourcing, bom_items)
    if problems:
        f.add("MATERIAL_BASELINE_INVALID", "; ".join(problems)[:900])
    if int(terms["quantity"]) != qty:
        f.add("QUANTITY_MISMATCH", f"N6 quotes {terms['quantity']} units; the N5 BOM costing covers {qty}")
    for m in case.manufacturing_costs:
        want_qty = qty if m.basis == "PER_UNIT" else 1
        if m.quantity != want_qty or m.total != m.unit_amount * m.quantity:
            f.add("MANUFACTURING_TOTAL_MISMATCH", f"{m.cost_id}: {m.unit_amount} × {m.quantity} = "
                                                  f"{m.unit_amount * m.quantity}, stated {m.total}; a {m.basis} cost "
                                                  f"needs quantity {want_qty}")
    for cost_id, why in sorted(unresolved.items()):
        f.add("EVIDENCE_UNRESOLVED", f"{cost_id}: {why}")
    # N7.2 ------------------------------------------------------------------------------------
    dev = sum((c.amount for c in case.development_costs), ZERO)
    mfg = sum((m.total for m in case.manufacturing_costs), ZERO)
    allow = sum((c.amount for c in case.allowances), ZERO)
    added = sum((c.amount for c in case.additional_costs), ZERO)
    baseline = material + dev + mfg
    additional = allow + added
    contingency = contingency_amount(baseline + additional, case.contingency_rate)
    revised = revised_cost(baseline, additional, contingency)
    revenue = unit_price * qty
    margin = contribution_margin_pct(revenue, revised)
    target = case.target_margin if case.target_margin is not None else default_target
    if margin < min_margin_pct:
        f.add("MARGIN_BELOW_POLICY", f"contribution margin {margin} % < internal policy {min_margin_pct} %")
    if not any(c.category == "WARRANTY_ALLOWANCE" for c in case.allowances):
        f.add("NO_WARRANTY_ALLOWANCE", "no separate warranty allowance was entered")
    if not any(c.category == "FINANCING_ALLOWANCE" for c in case.allowances):
        f.add("NO_FINANCING_ALLOWANCE", "no separate financing allowance was entered")
    cost = {"currency": sourcing["base_currency"], "quantity": qty, "unit_price": unit_price, "revenue": revenue,
            "material_baseline": material, "material_lines": mlines, "development_total": dev,
            "development_per_unit": (dev / qty).quantize(Decimal("0.0001")),
            "development_items": [{"cost_id": c.cost_id, "category": c.category, "amount": c.amount,
                                   "source_node": c.source_node} for c in case.development_costs],
            "manufacturing_total": mfg,
            "manufacturing_items": [{"cost_id": m.cost_id, "category": m.category, "basis": m.basis,
                                     "unit_amount": m.unit_amount, "quantity": m.quantity, "total": m.total}
                                    for m in case.manufacturing_costs],
            "baseline_cost": baseline, "allowances_total": allow,
            "allowance_items": [{"cost_id": c.cost_id, "category": c.category, "amount": c.amount}
                                for c in case.allowances],
            "added_costs_total": added, "additional_costs": additional, "contingency_rate": case.contingency_rate,
            "contingency": contingency, "revised_cost": revised, "revised_unit_cost": (revised / qty).quantize(
                Decimal("0.0001")), "contribution": revenue - revised, "contribution_margin_pct": margin,
            "target_margin": target, "min_margin_policy_pct": min_margin_pct,
            "p_min_project": minimum_selling_price(revised, target),
            "p_min_unit": minimum_selling_price(revised, target, qty)}
    # N7.3 ------------------------------------------------------------------------------------
    fund = case.funding
    planned = {"MATERIAL": material}
    planned.update({c.cost_id: c.amount for c in case.development_costs + case.allowances + case.additional_costs})
    planned.update({m.cost_id: m.total for m in case.manufacturing_costs})
    receipts = [{"movement_id": r["movement_id"], "direction": "IN", "date": date.fromisoformat(str(r["date"])[:10]),
                 "amount": Decimal(str(r["amount"])), "cost_ref": None, "cost_class": None,
                 "label": r.get("milestone")} for r in terms["receipts"]]
    payments = [{"movement_id": m.movement_id, "direction": "OUT", "date": m.date, "amount": m.amount,
                 "cost_ref": m.cost_ref, "cost_class": "MATERIAL" if m.cost_ref == "MATERIAL" else "NON_MATERIAL",
                 "label": m.description or m.counterparty} for m in case.supplier_payments]
    moves = receipts + payments
    received = sum((r["amount"] for r in receipts), ZERO)
    if received > revenue:
        f.add("RECEIPTS_EXCEED_REVENUE", f"scheduled receipts {received} > planned revenue {revenue}")
    elif received < revenue:
        f.add("RECEIPTS_PARTIALLY_SCHEDULED", f"{revenue - received} of {revenue} revenue has no scheduled receipt")
    scheduled: dict[str, Decimal] = {}
    for m in payments:
        scheduled[m["cost_ref"]] = scheduled.get(m["cost_ref"], ZERO) + m["amount"]
    recon = []
    for ref, plan in planned.items():
        got = scheduled.get(ref, ZERO)
        recon.append({"cost_ref": ref, "planned": plan, "scheduled": got, "difference": got - plan})
        if got < plan:
            f.add("COSTS_NOT_IN_CASH_SCHEDULE", f"{ref}: {got} of {plan} is scheduled for payment")
        elif got > plan:
            f.add("CASH_SCHEDULE_EXCEEDS_COST", f"{ref}: payments {got} exceed the planned {plan}")
    early = sorted(m["movement_id"] for m in moves if m["date"] < fund.as_of)
    if early:
        f.add("MOVEMENT_BEFORE_OPENING", f"movements {early} are dated before {fund.as_of}")
    rows = daily_cash(fund.opening_cash, moves)
    low, low_date = minimum_balance(fund.opening_cash, moves, fund.as_of)
    if low < fund.minimum_cash_buffer:
        f.add("CASH_BUFFER_BREACH", f"minimum balance {low} on {low_date} < buffer {fund.minimum_cash_buffer} "
                                    f"(funding gap {fund.minimum_cash_buffer - low})")
    f.add("SIMULATED_FUNDING", "opening cash and buffer are simulated planning assumptions")
    cash = {"opening_cash": fund.opening_cash, "minimum_cash_buffer": fund.minimum_cash_buffer, "as_of": fund.as_of,
            "funding_basis": "SIMULATED", "bank_verified": False, "receipts_total": received,
            "payments_total": sum((m["amount"] for m in payments), ZERO), "planned_cost": baseline + additional,
            "reconciliation": recon, "daily": rows, "min_balance": low, "min_balance_date": low_date,
            "funding_gap": max(ZERO, fund.minimum_cash_buffer - low),
            "end_balance": rows[-1]["balance"] if rows else fund.opening_cash, "movements": moves}
    # N7.4 ------------------------------------------------------------------------------------
    s = case.stress
    added_moves = [{"movement_id": a.cost_id, "direction": "OUT", "date": a.date, "amount": a.amount,
                    "cost_ref": a.cost_id, "cost_class": "NON_MATERIAL", "label": a.description}
                   for a in s.added_costs]
    smoves = stress_movements(moves, s.material_escalation_pct, s.non_material_escalation_pct, s.customer_delay_days,
                              added_moves)
    srows = daily_cash(fund.opening_cash, smoves)
    slow, slow_date = minimum_balance(fund.opening_cash, smoves, fund.as_of)
    m_factor = 1 + s.material_escalation_pct / 100
    n_factor = 1 + s.non_material_escalation_pct / 100
    s_baseline = material * m_factor + (dev + mfg) * n_factor
    s_additional = additional * n_factor + sum((a.amount for a in s.added_costs), ZERO)
    s_revised = revised_cost(s_baseline, s_additional, contingency_amount(s_baseline + s_additional,
                                                                           case.contingency_rate))
    s_margin = contribution_margin_pct(revenue, s_revised)
    if slow < fund.minimum_cash_buffer:
        f.add("STRESS_BUFFER_BREACH", f"stressed minimum balance {slow} on {slow_date} < buffer "
                                      f"{fund.minimum_cash_buffer}")
    if s_margin < min_margin_pct:
        f.add("STRESS_MARGIN_BELOW_POLICY", f"stressed margin {s_margin} % < policy {min_margin_pct} % (illustrative)")
    stress = {"assumptions": s.model_dump(mode="json"), "daily": srows, "min_balance": slow,
              "min_balance_date": slow_date, "funding_gap": max(ZERO, fund.minimum_cash_buffer - slow),
              "breach": slow < fund.minimum_cash_buffer, "revised_cost": s_revised, "contribution_margin_pct": s_margin,
              "margin_delta_pct": s_margin - margin, "illustrative": True}
    # N7.5 ------------------------------------------------------------------------------------
    if case.synthetic or sourcing.get("_synthetic"):
        f.add("SYNTHETIC_DRAFT", "inputs are explicitly labelled synthetic; never a commercial or funding fact")
    return {"cost": cost, "cash": cash, "stress": stress, "findings": f.items, "state": decide(f.items)}


def first_breach(rows: list[dict], buffer: Decimal) -> Optional[dict]:
    return next((r for r in rows if r["balance"] < buffer), None)
