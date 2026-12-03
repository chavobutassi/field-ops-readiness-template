#!/usr/bin/env python3
"""Mirror critical alerts as GitHub Issues: open one per new critical alert, close it when resolved.

Needs GITHUB_TOKEN and GITHUB_REPOSITORY (both provided inside GitHub Actions).
Issue title format:  [ALERT:<key>] <title>
"""
import json
import os
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app" / "data"
TOKEN, REPO = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
API = f"https://api.github.com/repos/{REPO}"


def call(method: str, path: str, payload=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def main() -> None:
    if not (TOKEN and REPO):
        print("issues: skipped (no token / repository)")
        return
    state = json.loads((OUT / "state.json").read_text(encoding="utf-8"))
    if state.get("mode") == "demo":
        print("issues: skipped (demo mode, to keep the public repo clean)")
        return
    critical = {a["key"]: a for a in state["alerts"] if a["severity"] == "critical"}
    existing = {}
    for issue in call("GET", "/issues?state=open&labels=readiness-alert&per_page=100"):
        if issue["title"].startswith("[ALERT:") and "pull_request" not in issue:
            existing[issue["title"][7:issue["title"].index("]")]] = issue
    for key, a in critical.items():
        if key not in existing:
            body = f"{a['detail']}\n\n**Action:** {a['action']}\n\nZone: {a['zone']} · first seen {a['since']}\n\n_Opened automatically; closes itself when the alert clears._"
            call("POST", "/issues", {"title": f"[ALERT:{key}] {a['title']}", "body": body, "labels": ["readiness-alert"]})
            print("opened", key)
    for key, issue in existing.items():
        if key not in critical:
            call("POST", f"/issues/{issue['number']}/comments", {"body": "Alert cleared in the latest run. Closing."})
            call("PATCH", f"/issues/{issue['number']}", {"state": "closed"})
            print("closed", key)


if __name__ == "__main__":
    main()
