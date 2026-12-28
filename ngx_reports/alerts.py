"""Opportunity alerts: after each weekday run, email only the opportunities that are NEW since the
last alert (from reports/latest/opportunities.json, written by python -m ngx_reports).

What counts as new: an opportunity key not seen on the previous run. Keys are per stock and kind
(a dividend also includes its qualification date, an upgrade its new label and score), so a
stock that stays in the buy zone is reported once, and again only after it has left and come back.
Seen keys are kept in data/alerts_seen.json (saved with the database).

The first run seeds that file without sending, because everything would look new.
Settings: `alerts:` in report_config.yaml.

Command line:  python -m ngx_reports.alerts [--dry-run]
"""
import argparse
import json
import sys
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import yaml

from .emailer import credentials, md_to_html, repo_url, send

STATE = Path("data/alerts_seen.json")


def new_items(items, seen, categories):
    return [i for i in items if i["key"] not in seen and i["category"] in categories]


def build(items, report_date, today, url=""):
    msg = EmailMessage()
    n = len(items)
    msg["Subject"] = f"NGX alert: {n} new opportunit{'y' if n == 1 else 'ies'} ({today:%a %d %b})"
    lines = [f"# New opportunities, {today:%A %d %B %Y}", "",
             f"Found in the report on prices to {report_date}. The market is closed now (it trades "
             f"10 AM to 2:30 PM Lagos time), so these are for the next trading day.", ""]
    cat = None
    for i in items:
        if i["category"] != cat:
            cat = i["category"]
            lines += ["", f"**{cat}**", ""]
        lines.append(f"- {i['text']}")
    lines += ["", "_Leads from the agent's own data, not advice. Read the stock's page before you buy._"]
    md = "\n".join(lines)
    msg.set_content(md + (f"\n\nFull report: {url}/blob/main/reports/latest/README.md" if url else ""))
    html = md_to_html(md)
    if url:
        html += f'<p><a href="{url}/blob/main/reports/latest/README.md">Open the full report</a></p>'
    msg.add_alternative(html, subtype="html")
    return msg


def main(argv=None):
    p = argparse.ArgumentParser(prog="ngx_reports.alerts")
    p.add_argument("--report-config", default="report_config.yaml")
    p.add_argument("--dry-run", action="store_true", help="print what would be sent; change nothing")
    args = p.parse_args(argv)
    rcfg = yaml.safe_load(Path(args.report_config).read_text())
    acfg = rcfg.get("alerts") or {}
    if not acfg.get("enabled", True):
        print("Alerts: switched off in report_config.yaml.")
        return 0
    cats = set(acfg.get("categories") or [])
    src = Path(rcfg.get("reports_dir", "reports")) / "latest" / "opportunities.json"
    if not src.exists():
        print("Alerts: no opportunities.json; run python -m ngx_reports first.")
        return 1
    data = json.loads(src.read_text())
    items = data["items"]
    first_run = not STATE.exists()
    seen = json.loads(STATE.read_text()) if not first_run else {}
    fresh = new_items(items, seen, cats)
    today = date.today()
    now_keys = {i["key"]: seen.get(i["key"], today.isoformat()) for i in items}
    print(f"Alerts: {len(items)} opportunities today, {len(fresh)} new.")
    if args.dry_run:
        for i in fresh:
            print(" -", i["text"])
        return 0
    if first_run:
        print("Alerts: first run, remembering today's list without sending (it is all in the report).")
    elif fresh:
        creds = credentials()
        if creds is None:
            return 0                      # keep the old state so the alert goes out once secrets are set
        if not send(build(fresh, data["date"], today, repo_url()), creds):
            return 1                      # not sent: keep the old state and try again next run
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(now_keys, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
