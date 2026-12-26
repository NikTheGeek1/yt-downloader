"""Manage the dedicated diagnostics instance using the operator's Google Cloud login."""

import argparse
import json
import subprocess
import urllib.request
from pathlib import Path

INSTANCE = "https://yt-downloader-diagnostics.europe-west1.firebasedatabase.app"


def api(path, body=None, method=None):
    token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
    req = urllib.request.Request(
        INSTANCE + path,
        data=body,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as reply:
        return json.load(reply)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deploy-rules", action="store_true")
    parser.add_argument("--device")
    args = parser.parse_args()
    if args.deploy_rules:
        rules = Path(__file__).with_name("database.rules.json").read_bytes()
        print(api("/.settings/rules.json", rules, "PUT"))
    else:
        query = '?orderBy="received"&limitToLast=100'
        if args.device:
            import re

            if not re.fullmatch("[a-f0-9]{12}", args.device):
                parser.error("Expected a 12-digit hexadecimal diagnostic ID")
            query = f'?orderBy="device"&equalTo="{args.device}"&limitToLast=100'
        events = api("/events.json" + query) or {}
        for record in sorted(events.values(), key=lambda event: event["received"], reverse=True):
            print(json.dumps(record, ensure_ascii=True))
