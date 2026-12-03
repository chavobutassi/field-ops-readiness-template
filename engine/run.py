#!/usr/bin/env python3
"""Field Operations Readiness - daily engine.

Reads the flat tables in data/ (CSV), applies the readiness index defined in
docs/readiness_index.md and produces everything the internal app needs:

  - readiness index per zone and company-wide, with trend
  - alerts (coverage, credentials, orders, sites, response) with first-seen dates
  - task distribution: workload per supervisor and suggested assignments
  - posts and a rolling rotation roster
  - credential compliance
  - a short briefing for e-mail / Telegram

Standard library only. Run:  python engine/run.py [--as-of YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIORITY_RANK = {"Urgent": 0, "High": 1, "Normal": 2}
PRIORITY_LOAD = {"Urgent": 3, "High": 2, "Normal": 1}
SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
FACTORS = ["coverage", "credentials", "response", "condition", "backlog"]


# --------------------------------------------------------------------------- io
def load_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = []
        for row in csv.DictReader(fh):
            rows.append({(k or "").strip().lower(): (v or "").strip() for k, v in row.items()})
        return rows


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def pdate(text: str) -> date | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def split(text: str) -> list[str]:
    return [p.strip() for p in (text or "").split(";") if p.strip()]


def clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


# --------------------------------------------------------------- demo rebasing
def rebase_for_demo(tables: dict, today: date) -> int:
    """Shift every date so the sample data looks like it was exported today.

    Only used when config mode == "demo". Real data is never shifted.
    """
    stamps = [pdate(e["timestamp"]) for e in tables["events"] if pdate(e["timestamp"])]
    if not stamps:
        return 0
    delta = (today - max(stamps)).days

    def move(text: str) -> str:
        d = pdate(text)
        if not d:
            return text
        suffix = text[10:] if len(text) > 10 else ""
        return (d + timedelta(days=delta)).isoformat() + suffix

    for row in tables["events"]:
        row["timestamp"] = move(row["timestamp"])
    for row in tables["clients"]:
        row["last_service_date"] = move(row.get("last_service_date", ""))
        row["supplies_audit_date"] = move(row.get("supplies_audit_date", ""))
    for row in tables["credentials"]:
        row["expires_on"] = move(row["expires_on"])
    for row in tables["work_orders"]:
        row["due_date"] = move(row["due_date"])
    return delta


# ------------------------------------------------------------------- the model
class Model:
    def __init__(self, tables: dict, cfg: dict, ref: date):
        self.cfg, self.ref = cfg, ref
        self.clients = {c["id"]: c for c in tables["clients"]}
        self.techs = {t["id"]: t for t in tables["technicians"]}
        self.creds = tables["credentials"]
        self.events = tables["events"]
        self.orders = tables["work_orders"]
        self.posts = tables["posts"]
        self.overrides = tables["roster_overrides"]
        for t in self.techs.values():
            t["zone_list"] = split(t.get("zones", ""))
        self.zones = sorted(
            {c.get("zone", "") for c in self.clients.values()}
            | {z for t in self.techs.values() for z in t["zone_list"]}
            | {p["zone"] for p in self.posts}
        )
        self.zones = [z for z in self.zones if z]

    # -- credentials ---------------------------------------------------------
    def cred_valid(self, tech_id: str, name: str, on: date) -> bool:
        return any(
            c["technician_id"] == tech_id and c["name"] == name and (pdate(c["expires_on"]) or date.min) >= on
            for c in self.creds
        )

    def cred_status(self, expires: date) -> tuple[str, int]:
        days = (expires - self.ref).days
        if days < 0:
            return "expired", days
        if days <= self.cfg["credential_critical_days"]:
            return "critical", days
        if days <= self.cfg["credential_warn_days"]:
            return "expiring", days
        return "valid", days

    # -- zone factors --------------------------------------------------------
    def supervisors(self, zone: str) -> list[dict]:
        return [t for t in self.techs.values() if zone in t["zone_list"]]

    def zone_sites(self, zone: str) -> list[dict]:
        return [c for c in self.clients.values() if c.get("zone") == zone]

    def overdue_orders(self, zone: str | None = None) -> list[dict]:
        out = []
        for o in self.orders:
            due = pdate(o["due_date"])
            client = self.clients.get(o["client_id"], {})
            if due and due < self.ref and (zone is None or client.get("zone") == zone):
                out.append(o)
        return out

    def response_median(self, zone: str) -> tuple[float | None, int]:
        window_start = self.ref - timedelta(days=self.cfg["response"]["window_days"])
        zone_events = [
            e for e in self.events
            if self.clients.get(e["client_id"], {}).get("zone") == zone and (pdate(e["timestamp"]) or date.min) <= self.ref
        ]
        recent = [e for e in zone_events if (pdate(e["timestamp"]) or date.min) >= window_start]
        pool = recent or zone_events
        values = [float(e["first_response_min"]) for e in pool if e.get("first_response_min", "").replace(".", "", 1).isdigit()]
        return (statistics.median(values) if values else None), len(values)

    def zone_factors(self, zone: str) -> dict:
        cfg = self.cfg
        sups = self.supervisors(zone)
        sites = self.zone_sites(zone)
        cov_map = cfg["coverage_score"]
        coverage = float(cov_map.get(str(min(len(sups), 3)), 0))

        cred_rows = [c for c in self.creds if c["technician_id"] in {s["id"] for s in sups}]
        if cred_rows:
            valid = sum(1 for c in cred_rows if (pdate(c["expires_on"]) or date.min) >= self.ref)
            credentials = 100.0 * valid / len(cred_rows)
        else:
            credentials = 0.0

        median, n_events = self.response_median(zone)
        if median is None:
            response = 100.0
        else:
            response = clamp(100 - max(0.0, median - cfg["response"]["target_min"]) * cfg["response"]["penalty_per_min"])

        condition = 100.0 * sum(1 for s in sites if s.get("status") == "OK") / len(sites) if sites else 100.0
        overdue = self.overdue_orders(zone)
        backlog = clamp(100 - 20 * len(overdue))

        scores = {"coverage": coverage, "credentials": credentials, "response": response, "condition": condition, "backlog": backlog}
        weights = cfg["weights"]
        index = sum(scores[f] * weights[f] for f in FACTORS)
        loss = {f: (100 - scores[f]) * weights[f] for f in FACTORS}
        weakest = max(loss, key=lambda f: loss[f]) if any(loss.values()) else None
        return {
            "zone": zone,
            "sites": len(sites),
            "supervisors": [s["id"] for s in sups],
            "index": round(index, 1),
            "label": self.label(index),
            "factors": {f: {"score": round(scores[f], 1), "weight": weights[f], "points_lost": round(loss[f], 1)} for f in FACTORS},
            "weakest": weakest,
            "median_response_min": median,
            "overdue_orders": len(overdue),
        }

    def label(self, index: float) -> str:
        th = self.cfg["thresholds"]
        return "Ready" if index >= th["ready"] else "Watch" if index >= th["watch"] else "Act this week"


# ------------------------------------------------------------ posts & rotation
def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def build_rotation(m: Model) -> dict:
    cfg = m.cfg
    start = week_start(m.ref)
    weeks = [start + timedelta(days=7 * i) for i in range(cfg["rotation_weeks"])]
    posts = sorted(m.posts, key=lambda p: (PRIORITY_RANK.get(p.get("priority", "Normal"), 2), p["id"]))
    fixed = {(o["week_start"], o["post_id"]): o["technician_id"] for o in m.overrides}

    def eligible(post: dict, wk: date) -> list[str]:
        need = post.get("required_credential", "")
        end = wk + timedelta(days=6)
        out = []
        for t in m.techs.values():
            if post["zone"] not in t["zone_list"]:
                continue
            if need and not m.cred_valid(t["id"], need, end):
                continue
            out.append(t["id"])
        return out

    def shift_match(post: dict, tech_id: str) -> bool:
        tshift = m.techs[tech_id].get("shift", "")
        return (tshift == "Day") == (post.get("shift") == "Day")

    totals: dict[str, int] = defaultdict(int)
    prev: dict[str, str | None] = {}
    grid = {p["id"]: [] for p in posts}
    for wk in weeks:
        taken: set[str] = set()
        # most constrained posts first so scarce people go where nobody else can
        order = sorted(posts, key=lambda p: (len(eligible(p, wk)), PRIORITY_RANK.get(p.get("priority", "Normal"), 2), p["id"]))
        cells = {}
        for p in order:
            cand = eligible(p, wk)
            forced = fixed.get((wk.isoformat(), p["id"]))
            if forced and forced in m.techs:
                choice, note = forced, "fixed"
            elif not cand:
                choice, note = None, "no eligible supervisor"
            else:
                rotate = p.get("shift") != "Day"
                last = prev.get(p["id"])

                def score(tid: str):
                    return (
                        tid in taken,                       # avoid double booking
                        not shift_match(p, tid),            # respect the shift pattern
                        (tid == last) if rotate else (tid != last and last in cand),  # rotate night/on-call, keep day posts stable
                        totals[tid],                        # fairness
                        tid,
                    )

                choice = min(cand, key=score)
                note = ""
                if choice in taken:
                    note = "double-booked"
                elif not shift_match(p, choice):
                    note = "off-pattern shift"
            if choice:
                taken.add(choice)
                totals[choice] += 1
            prev[p["id"]] = choice
            cells[p["id"]] = {
                "week": wk.isoformat(),
                "technician_id": choice,
                "status": "gap" if not choice else ("warn" if note in ("double-booked", "off-pattern shift") else "ok"),
                "note": note,
            }
        for pid, cell in cells.items():
            grid[pid].append(cell)

    rows = []
    for p in sorted(m.posts, key=lambda p: p["id"]):
        rows.append({**p, "eligible_now": [m.techs[t]["name"] for t in eligible(p, weeks[0])], "cells": grid[p["id"]]})
    return {"weeks": [w.isoformat() for w in weeks], "rows": rows, "fairness": dict(totals)}


# ------------------------------------------------------------------ assignment
def open_load(m: Model) -> dict[str, int]:
    load: dict[str, int] = defaultdict(int)
    for o in m.orders:
        if o.get("technician_id"):
            load[o["technician_id"]] += PRIORITY_LOAD.get(o["priority"], 1)
    return load


def suggest_assignments(m: Model) -> list[dict]:
    load = open_load(m)
    pending = []
    for o in m.orders:
        zone = m.clients.get(o["client_id"], {}).get("zone", "")
        tid = o.get("technician_id", "")
        outside = bool(tid) and tid in m.techs and zone not in m.techs[tid]["zone_list"]
        if not tid or tid not in m.techs or outside:
            pending.append((o, zone, "unassigned" if not tid else "assigned outside coverage area"))
    pending.sort(key=lambda x: (PRIORITY_RANK.get(x[0]["priority"], 2), x[0]["due_date"], x[0]["id"]))

    out = []
    for o, zone, why in pending:
        covering = [t for t in m.techs.values() if zone in t["zone_list"]]
        pool, outside_zone = (covering, False) if covering else (list(m.techs.values()), True)
        ranked = sorted(
            pool,
            key=lambda t: (
                t.get("status") == "Off shift",
                any((pdate(c["expires_on"]) or date.min) < m.ref for c in m.creds if c["technician_id"] == t["id"]),
                load[t["id"]],
                t["id"],
            ),
        )
        best = ranked[0] if ranked else None
        if best:
            load[best["id"]] += PRIORITY_LOAD.get(o["priority"], 1)
        out.append({
            "order_id": o["id"],
            "client_id": o["client_id"],
            "client": m.clients.get(o["client_id"], {}).get("name", o["client_id"]),
            "zone": zone,
            "type": o["type"],
            "priority": o["priority"],
            "due_date": o["due_date"],
            "current": o.get("technician_id", "") or None,
            "reason": why,
            "suggested": best["id"] if best else None,
            "suggested_name": best["name"] if best else None,
            "alternatives": [t["id"] for t in ranked[1:3]],
            "outside_zone": outside_zone,
        })
    return out


# ---------------------------------------------------------------------- alerts
def build_alerts(m: Model, zones: list[dict], rotation: dict, suggestions: list[dict]) -> list[dict]:
    cfg, ref = m.cfg, m.ref
    alerts: list[dict] = []

    def add(key, severity, kind, zone, title, detail, action):
        alerts.append({"key": key, "severity": severity, "type": kind, "zone": zone, "title": title, "detail": detail, "action": action})

    # coverage
    for z in zones:
        if z["sites"] and not z["supervisors"]:
            add(f"COV-{z['zone']}", "critical", "coverage", z["zone"],
                f"No supervisor based in {z['zone']}",
                f"{z['sites']} site(s) have nobody assigned to the area.",
                "Assign or hire a supervisor, or formally extend a neighbouring zone.")
        elif z["sites"] and len(z["supervisors"]) == 1:
            who = m.techs[z["supervisors"][0]]["name"]
            add(f"SPOF-{z['zone']}", "info", "coverage", z["zone"],
                f"{z['zone']} depends on one person ({who})",
                f"{z['sites']} site(s). Any absence leaves the area uncovered.",
                "Name a backup supervisor.")

    # posts
    for row in rotation["rows"]:
        gaps = [c for c in row["cells"] if c["status"] == "gap"]
        if gaps:
            now = row["cells"][0]["status"] == "gap"
            first = gaps[0]["week"]
            add(f"POST-{row['id']}", "critical" if now else "warning", "post", row["zone"],
                f"Post unfilled: {row['name']}",
                f"No eligible supervisor{' now' if now else ''}; first gap week of {first} ({len(gaps)} of {len(row['cells'])} weeks)."
                + (f" Requires: {row['required_credential']}." if row.get("required_credential") else ""),
                "Renew the required credential, widen a supervisor's zones, or add a person.")

    # supervisors holding more than one post in the current week
    held = defaultdict(list)
    for row in rotation["rows"]:
        if row["cells"] and row["cells"][0]["technician_id"]:
            held[row["cells"][0]["technician_id"]].append(row["name"])
    for tid, names in held.items():
        if len(names) > 1:
            add(f"OVERBOOK-{tid}", "warning", "post", (m.techs[tid]["zone_list"] or [""])[0],
                f"{m.techs[tid]['name']} holds {len(names)} posts this week", "; ".join(names) + ".",
                "Add a supervisor or widen another person's zones so posts are not stacked.")

    # credentials
    posts_by_cred = defaultdict(list)
    for p in m.posts:
        if p.get("required_credential"):
            posts_by_cred[p["required_credential"]].append(p)
    for c in m.creds:
        exp = pdate(c["expires_on"])
        tech = m.techs.get(c["technician_id"])
        if not exp or not tech:
            continue
        status, days = m.cred_status(exp)
        if status == "valid":
            continue
        affected = [p["name"] for p in posts_by_cred.get(c["name"], []) if p["zone"] in tech["zone_list"]]
        detail = (f"Expired {-days} day(s) ago." if days < 0 else f"Expires in {days} day(s) ({exp.isoformat()}).")
        if affected:
            detail += " Needed for: " + ", ".join(affected) + "."
        add(f"CRED-{tech['id']}-{c['name']}", "critical" if status in ("expired", "critical") else "warning", "credential",
            ", ".join(tech["zone_list"][:1]) if tech["zone_list"] else "",
            f"{tech['name']}: {c['name']} {'expired' if days < 0 else 'expiring'}", detail,
            "Book the renewal; do not assign jobs that need it until it is valid." if days < 0 else "Book the renewal.")

    # work orders
    load = open_load(m)
    for o in m.orders:
        client = m.clients.get(o["client_id"], {})
        zone = client.get("zone", "")
        due = pdate(o["due_date"])
        tid = o.get("technician_id", "")
        who = m.techs[tid]["name"] if tid in m.techs else "nobody"
        label = f"{o['id']} · {o['type']} · {client.get('name', o['client_id'])}"
        if due and due < ref:
            late = (ref - due).days
            sev = "critical" if o["priority"] in ("Urgent", "High") else "warning"
            add(f"WO-LATE-{o['id']}", sev, "order", zone, f"Overdue: {label}",
                f"{o['priority']} priority, {late} day(s) late. Assigned to {who}.", "Close it, reschedule it or reassign it today.")
        elif not tid:
            add(f"WO-UNASSIGNED-{o['id']}", "critical" if o["priority"] == "Urgent" else "warning", "order", zone,
                f"Unassigned: {label}", f"{o['priority']} priority, due {o['due_date']}.", "Assign it (see suggested assignments).")
    cap = cfg["max_open_orders_per_tech"]
    open_counts = defaultdict(int)
    for o in m.orders:
        if o.get("technician_id"):
            open_counts[o["technician_id"]] += 1
    for tid, n in open_counts.items():
        if tid in m.techs and n > cap:
            add(f"LOAD-{tid}", "warning", "workload", (m.techs[tid]["zone_list"] or [""])[0],
                f"{m.techs[tid]['name']} has {n} open orders", f"Above the limit of {cap}.", "Move orders to a supervisor with spare capacity.")

    # sites
    for z in m.zones:
        sites = m.zone_sites(z)
        for s in sites:
            if s.get("status") == "Open violation":
                add(f"SITE-{s['id']}", "critical", "site", z, f"Open violation: {s['name']}", "A violation is open at this site.", "Resolve and document it.")
            elif s.get("status") in ("Deep clean due", "Supplies low"):
                add(f"SITE-{s['id']}", "warning", "site", z, f"{s['status']}: {s['name']}", f"Last major service {s.get('last_service_date') or 'unknown'}.", "Schedule the work.")
        stale = [s for s in sites if (a := pdate(s.get("supplies_audit_date", ""))) and (ref - a).days > cfg["supplies_audit_max_days"]]
        if stale:
            add(f"AUDIT-{z}", "info", "site", z, f"{len(stale)} site(s) in {z} without a supplies audit in {cfg['supplies_audit_max_days']}+ days",
                ", ".join(s["name"] for s in stale[:4]) + ("…" if len(stale) > 4 else ""), "Schedule the audit on the next visit.")
        unresolved = [e for e in m.events if m.clients.get(e["client_id"], {}).get("zone") == z and e.get("resolved") == "no"]
        if unresolved:
            add(f"EVT-{z}", "warning", "event", z, f"{len(unresolved)} unresolved event(s) in {z}", "Calls or findings still open.", "Close or escalate them.")

    # zone index and response
    target = cfg["response"]["target_min"]
    for z in zones:
        if z["label"] != "Ready":
            weakest = z["weakest"] or "n/a"
            add(f"IDX-{z['zone']}", "critical" if z["label"] == "Act this week" else "warning", "index", z["zone"],
                f"{z['zone']} is at {z['index']} ({z['label']})", f"Weakest factor: {weakest}.", f"Start with {weakest}.")
        med = z["median_response_min"]
        if med is not None and med > target * 1.5:
            add(f"RESP-{z['zone']}", "warning", "response", z["zone"], f"Slow response in {z['zone']}",
                f"Median first response {med:.0f} min against a target of {target}.", "Review dispatch for the area.")
    return alerts


# ------------------------------------------------------------- tasks/compliance
def build_tasks(m: Model, suggestions: list[dict]) -> dict:
    load = open_load(m)
    workload = []
    for t in m.techs.values():
        mine = [o for o in m.orders if o.get("technician_id") == t["id"]]
        workload.append({
            "id": t["id"], "name": t["name"], "role": t.get("role", ""), "zones": t["zone_list"], "shift": t.get("shift", ""), "status": t.get("status", ""),
            "open": len(mine), "urgent": sum(1 for o in mine if o["priority"] == "Urgent"),
            "overdue": sum(1 for o in mine if (pdate(o["due_date"]) or date.max) < m.ref), "load": load[t["id"]],
        })
    orders = []
    for o in sorted(m.orders, key=lambda o: (PRIORITY_RANK.get(o["priority"], 2), o["due_date"])):
        client = m.clients.get(o["client_id"], {})
        due = pdate(o["due_date"])
        tid = o.get("technician_id", "")
        orders.append({
            "id": o["id"], "client": client.get("name", o["client_id"]), "zone": client.get("zone", ""), "type": o["type"], "priority": o["priority"],
            "due_date": o["due_date"], "days_to_due": (due - m.ref).days if due else None, "technician_id": tid or None,
            "technician": m.techs[tid]["name"] if tid in m.techs else None, "status": o["status"], "tasks": split(o.get("tasks", "")),
        })
    return {"workload": sorted(workload, key=lambda w: -w["load"]), "orders": orders, "suggestions": suggestions}


def build_compliance(m: Model) -> dict:
    techs = []
    totals = {"valid": 0, "expiring": 0, "critical": 0, "expired": 0}
    for t in m.techs.values():
        rows = []
        for c in sorted((c for c in m.creds if c["technician_id"] == t["id"]), key=lambda c: c["expires_on"]):
            exp = pdate(c["expires_on"])
            if not exp:
                continue
            status, days = m.cred_status(exp)
            totals[status] += 1
            rows.append({"name": c["name"], "expires_on": c["expires_on"], "days_left": days, "status": status})
        n = len(rows)
        techs.append({"id": t["id"], "name": t["name"], "zones": t["zone_list"], "credentials": rows,
                      "valid_pct": round(100.0 * sum(1 for r in rows if r["status"] in ("valid", "expiring", "critical")) / n, 0) if n else 0})
    n = sum(totals.values())
    return {"techs": techs, "totals": totals, "valid_pct": round(100.0 * (n - totals["expired"]) / n, 1) if n else 0}


def build_info(m: Model) -> dict:
    ref = m.ref
    by_type = defaultdict(lambda: {"events": 0, "resolved": 0})
    since = ref - timedelta(days=30)
    for e in m.events:
        d = pdate(e["timestamp"])
        if d and since <= d <= ref:
            by_type[e["type"]]["events"] += 1
            by_type[e["type"]]["resolved"] += 1 if e.get("resolved") == "yes" else 0
    clients = []
    for c in sorted(m.clients.values(), key=lambda c: (c.get("zone", ""), c["name"])):
        last = pdate(c.get("last_service_date", ""))
        clients.append({"id": c["id"], "name": c["name"], "zone": c.get("zone", ""), "type": c.get("type", ""), "plan": c.get("plan", ""),
                        "status": c.get("status", ""), "last_service_date": c.get("last_service_date", ""),
                        "days_since_service": (ref - last).days if last else None, "snow_duty": c.get("snow_duty", "")})
    return {"events_30d": dict(by_type), "clients": clients}


# ------------------------------------------------------------------- briefing
def build_briefing(state: dict) -> dict:
    o = state["overall"]
    crit = [a for a in state["alerts"] if a["severity"] == "critical"]
    warn = [a for a in state["alerts"] if a["severity"] == "warning"]
    ch = state["changes"]
    trend = "" if o.get("delta_day") is None else f" ({o['delta_day']:+.1f} vs. last run)"
    lines = [f"Readiness {state['reference_date']}: {o['index']} - {o['label']}{trend}",
             f"{len(crit)} critical, {len(warn)} warning alert(s)."]
    if ch["first_run"]:
        lines.append("First run: baseline recorded, changes will be reported from tomorrow.")
    if ch["new"]:
        lines.append("New since last run:")
        lines += [f"  + {a['title']}" for a in ch["new_detail"][:6]]
    if ch["resolved"]:
        lines.append(f"Resolved since last run: {len(ch['resolved'])}")
    if crit:
        lines.append("Top critical:")
        lines += [f"  ! {a['title']} - {a['detail']}" for a in crit[:6]]
    sugg = state["tasks"]["suggestions"]
    if sugg:
        lines.append("Suggested assignments:")
        lines += [f"  > {s['order_id']} ({s['priority']}) -> {s['suggested_name']}" for s in sugg[:5] if s["suggested"]]
    text = "\n".join(lines)
    new_crit = [a for a in ch["new_detail"] if a["severity"] == "critical"]
    return {
        "subject": f"[Readiness] {o['index']} {o['label']} - {len(crit)} critical",
        "text": text,
        "new_critical": [{"key": a["key"], "title": a["title"], "detail": a["detail"]} for a in new_crit],
        "has_new_critical": bool(new_crit),
    }


# ------------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--out", default=str(ROOT / "app" / "data"))
    ap.add_argument("--as-of", help="reference date YYYY-MM-DD (default: today in the configured time zone)")
    args = ap.parse_args()

    data_dir, out_dir = Path(args.data), Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = load_json(data_dir / "config.json", {})
    default_cfg = load_json(ROOT / "data" / "config.json", {})
    cfg = {**default_cfg, **cfg}

    now = datetime.now(timezone.utc) + timedelta(hours=cfg.get("timezone_offset_hours", 0))
    ref = date.fromisoformat(args.as_of) if args.as_of else now.date()

    tables = {n: load_csv(data_dir / f"{n}.csv") for n in
              ["clients", "events", "technicians", "credentials", "work_orders", "posts", "roster_overrides"]}
    shifted = rebase_for_demo(tables, ref) if cfg.get("mode") == "demo" else 0

    m = Model(tables, cfg, ref)
    zones = [m.zone_factors(z) for z in m.zones]
    total_sites = sum(z["sites"] for z in zones) or 1
    overall_index = sum(z["index"] * z["sites"] for z in zones) / total_sites

    suggestions = suggest_assignments(m)
    rotation = build_rotation(m)
    alerts = build_alerts(m, zones, rotation, suggestions)

    # first-seen dates and changes against the previous run
    state_path = out_dir / "state.json"
    prev = load_json(state_path, {})
    prev_alerts = {a["key"]: a for a in prev.get("alerts", [])}
    for a in alerts:
        a["since"] = prev_alerts.get(a["key"], {}).get("since", ref.isoformat())
        a["days_open"] = (ref - date.fromisoformat(a["since"])).days
    alerts.sort(key=lambda a: (SEVERITY_RANK[a["severity"]], -a["days_open"], a["key"]))
    first_run = not prev
    new = [] if first_run else [a for a in alerts if a["key"] not in prev_alerts]
    resolved = [k for k in prev_alerts if k not in {a["key"] for a in alerts}]
    for z in zones:
        z["alerts_open"] = sum(1 for a in alerts if a["zone"] == z["zone"])

    # history and trend
    hist_path = out_dir / "history.json"
    history = [h for h in load_json(hist_path, []) if h.get("date") != ref.isoformat()]
    last = history[-1] if history else None
    week_ago = next((h for h in reversed(history) if (ref - date.fromisoformat(h["date"])).days >= 7), None)
    entry = {"date": ref.isoformat(), "overall": round(overall_index, 1), "zones": {z["zone"]: z["index"] for z in zones},
             "critical": sum(1 for a in alerts if a["severity"] == "critical"), "warning": sum(1 for a in alerts if a["severity"] == "warning")}
    history = (history + [entry])[-400:]
    hist_path.write_text(json.dumps(history, indent=1), encoding="utf-8")

    state = {
        "generated_at": now.replace(microsecond=0).isoformat(),
        "reference_date": ref.isoformat(),
        "mode": cfg.get("mode", "live"),
        "demo_shift_days": shifted,
        "config": {k: cfg[k] for k in ("weights", "thresholds", "response", "credential_warn_days", "max_open_orders_per_tech")},
        "overall": {
            "index": round(overall_index, 1), "label": m.label(overall_index), "sites": total_sites if zones else 0,
            "delta_day": round(overall_index - last["overall"], 1) if last else None,
            "delta_week": round(overall_index - week_ago["overall"], 1) if week_ago else None,
            "critical": entry["critical"], "warning": entry["warning"], "info": sum(1 for a in alerts if a["severity"] == "info"),
        },
        "zones": sorted(zones, key=lambda z: z["index"]),
        "alerts": alerts,
        "changes": {"new": [a["key"] for a in new], "new_detail": new, "resolved": resolved, "first_run": first_run},
        "tasks": build_tasks(m, suggestions),
        "rotation": rotation,
        "compliance": build_compliance(m),
        "info": build_info(m),
        "history": history[-60:],
    }
    briefing = build_briefing(state)
    state["briefing"] = briefing

    state_path.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    (out_dir / "briefing.json").write_text(json.dumps(briefing, indent=1, ensure_ascii=False), encoding="utf-8")
    (out_dir / "briefing.txt").write_text(briefing["text"] + "\n", encoding="utf-8")
    print(briefing["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
