"""Emails the latest report: the ranked summary in the email body, plus the pages of your
named stocks as attachments. Uses Gmail's free SMTP server with an app password.

Needs three GitHub secrets (Settings > Secrets and variables > Actions):
  GMAIL_USER          the Gmail address that sends the email
  GMAIL_APP_PASSWORD  a 16-character app password for that address (not the normal password)
  REPORT_EMAIL_TO     who receives it, comma-separated
Without them, nothing is sent and the run carries on.

Command line:  python -m ngx_reports.emailer [--force]
"""
import argparse
import os
import re
import smtplib
import sys
from datetime import date
from email.message import EmailMessage
from html import escape
from pathlib import Path

import yaml

SEND_DAYS = {"weekdays": {0, 1, 2, 3, 4}, "weekly": {0}, "off": set()}   # 0 = Monday


def md_to_html(md):
    """Small Markdown-to-HTML converter for the report's own format (headings, tables, lists)."""
    def inline(t):
        t = escape(t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"(?<![\w*])_(.+?)_(?![\w*])", r"<i>\1</i>", t)
        t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", t)          # links point to repo files; keep text
        return t

    out, lines, i = [], md.splitlines(), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r"-+", c or "-") for c in cells):
                    rows.append(cells)
                i += 1
            out.append('<table style="border-collapse:collapse;font-size:13px">')
            for n, r in enumerate(rows):
                tag = "th" if n == 0 else "td"
                out.append("<tr>" + "".join(
                    f'<{tag} style="border:1px solid #ccc;padding:4px 6px;text-align:left">{inline(c)}</{tag}>'
                    for c in r) + "</tr>")
            out.append("</table>")
            continue
        m = re.match(r"(#{1,3}) (.*)", ln)
        if m:
            n = len(m.group(1))
            out.append(f"<h{n + 1}>{inline(m.group(2))}</h{n + 1}>")
        elif ln.startswith("- "):
            out.append("<ul>")
            while i < len(lines) and lines[i].startswith("- "):
                out.append(f"<li>{inline(lines[i][2:])}</li>")
                i += 1
            out.append("</ul>")
            continue
        elif ln.strip():
            out.append(f"<p>{inline(ln)}</p>")
        i += 1
    return '<div style="font-family:Arial,sans-serif;max-width:900px">' + "\n".join(out) + "</div>"


def build(report_dir, named, today, repo_url=""):
    summary = (report_dir / "README.md").read_text()
    msg = EmailMessage()
    m = re.search(r"\d{4}-\d{2}-\d{2}", summary.splitlines()[0] if summary else "")
    data_day = f" (prices to {date.fromisoformat(m.group()):%a %d %b})" if m else ""
    msg["Subject"] = f"NGX stock report, {today:%a %d %b %Y}{data_day}"
    link = f"\n\nFull report with every stock: {repo_url}/blob/main/reports/latest/README.md" if repo_url else ""
    msg.set_content(summary + link)
    html = md_to_html(summary)
    if repo_url:
        html += (f'<p><a href="{repo_url}/blob/main/reports/latest/README.md">Open the full report '
                 f'(every stock) on GitHub</a></p>')
    msg.add_alternative(html, subtype="html")
    for sym in named:
        page = report_dir / f"{sym}.md"
        if page.exists():
            body = f"<!doctype html><meta charset='utf-8'><title>{sym}</title>{md_to_html(page.read_text())}"
            msg.add_attachment(body.encode(), maintype="text", subtype="html", filename=f"{sym}.html")
    return msg


def repo_url():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    return f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}" if repo else ""


def main(argv=None):
    p = argparse.ArgumentParser(prog="ngx_reports.emailer")
    p.add_argument("--force", action="store_true", help="send even if today is not a sending day")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--report-config", default="report_config.yaml")
    args = p.parse_args(argv)

    rcfg = yaml.safe_load(Path(args.report_config).read_text())
    cfg = yaml.safe_load(Path(args.config).read_text())
    freq = (rcfg.get("email") or {}).get("frequency", "weekly")
    today = date.today()
    if not args.force and today.weekday() not in SEND_DAYS.get(freq, set()):
        print(f"Email: not a sending day (frequency: {freq}).")
        return 0
    creds = credentials()
    if creds is None:
        return 0
    report_dir = Path(rcfg.get("reports_dir", "reports")) / "latest"
    if not (report_dir / "README.md").exists():
        print("Email: no report to send.")
        return 1
    msg = build(report_dir, cfg.get("watchlist", []), today, repo_url())
    return 0 if send(msg, creds) else 1


def credentials():
    """(user, password, recipients) from the GitHub secrets, or None (with a printed reason)."""
    user = (os.environ.get("GMAIL_USER") or "").strip()
    pwd = re.sub(r"\s", "", os.environ.get("GMAIL_APP_PASSWORD") or "")
    to = [a.strip() for a in os.environ.get("REPORT_EMAIL_TO", "").split(",") if a.strip()]

    def mask(a):
        name, _, dom = a.partition("@")
        return f"{name[:3]}***@{dom}" if dom else f"(not an address: {len(a)} chars)"
    print(f"Email: sender {mask(user)}{' (contains a comma or space!)' if re.search(r'[,\s;]', user) else ''}; "
          f"app password length {len(pwd)} (should be 16), letters only: {pwd.isalpha()}; "
          f"recipients: {', '.join(mask(a) for a in to)}.")
    if not (user and pwd and to):
        print("Email: skipped, the GMAIL_USER, GMAIL_APP_PASSWORD or REPORT_EMAIL_TO secret is not set.")
        return None
    return user, pwd, to


def send(msg, creds):
    """Send through Gmail. AUTH LOGIN first: Gmail drops AUTH PLAIN from GitHub's runners."""
    user, pwd, to = creds
    msg["From"] = user
    msg["To"] = ", ".join(to)
    errors = []
    for attempt in (_send_ssl_login, _send_ssl, _send_starttls):
        try:
            attempt(user, pwd, msg)
            print(f"Email: sent to {len(to)} recipient(s).")
            return True
        except smtplib.SMTPAuthenticationError as exc:
            print(f"Email: Gmail refused the login ({exc.smtp_code}). Check GMAIL_USER and that "
                  f"GMAIL_APP_PASSWORD is a 16-letter app password, not the normal password.")
            return False
        except smtplib.SMTPServerDisconnected as exc:
            errors.append(f"{attempt.__name__}: Gmail closed the connection during sign-in ({exc})")
        except (smtplib.SMTPException, OSError) as exc:
            errors.append(f"{attempt.__name__}: {type(exc).__name__}: {exc}")
    print("Email: could not send. " + " | ".join(errors))
    return False


def _send_ssl(user, pwd, msg):
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pwd)
        s.send_message(msg)


def _send_ssl_login(user, pwd, msg):
    """Same as _send_ssl, but signs in with AUTH LOGIN instead of AUTH PLAIN."""
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.ehlo()
        print("Email: server offers", s.esmtp_features.get("auth", "?"))
        s.user, s.password = user, pwd
        s.auth("LOGIN", s.auth_login)
        s.send_message(msg)


def _send_starttls(user, pwd, msg):
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=60) as s:
        s.ehlo()
        s.starttls()
        s.ehlo()
        s.login(user, pwd)
        s.send_message(msg)


if __name__ == "__main__":
    sys.exit(main())
