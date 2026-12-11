"""Cloudflare helpers for the sync server (sync-worker/). Reads the API token from CF_TOKEN.

  python tools/cf_sync.py setup   Prints account=<id> and url=<worker url> for GitHub Actions outputs,
                                  registering a workers.dev subdomain first if the account has none.
  python tools/cf_sync.py json    Prints {"api": "<worker url>"} for site/sync.json if the worker is deployed;
                                  exits 1 (print nothing) if there's no token or no worker yet.
"""
import json
import os
import secrets
import sys
import urllib.error
import urllib.request

API = "https://api.cloudflare.com/client/v4"
WORKER = "wf-ah-sync"


def call(path, method="GET", body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {os.environ['CF_TOKEN']}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except Exception:
            return {"success": False, "errors": [{"message": f"HTTP {e.code}"}]}


def account():
    r = call("/accounts?per_page=5")
    accts = r.get("result") or []
    if not r.get("success") or not accts:
        sys.exit(f"The Cloudflare token can't list an account: {r.get('errors')}. Use the 'Edit Cloudflare Workers' template.")
    return accts[0]["id"]


def subdomain(acct, create):
    r = call(f"/accounts/{acct}/workers/subdomain")
    sub = (r.get("result") or {}).get("subdomain") if r.get("success") else None
    if sub or not create:
        return sub
    for _ in range(5):
        name = f"wf-ah-{secrets.token_hex(3)}"
        r = call(f"/accounts/{acct}/workers/subdomain", "PUT", {"subdomain": name})
        if r.get("success"):
            return r["result"]["subdomain"]
    sys.exit(f"Couldn't register a workers.dev subdomain: {r.get('errors')}")


def main():
    if not os.environ.get("CF_TOKEN"):
        sys.exit(1)
    acct = account()
    if sys.argv[1:] == ["setup"]:
        sub = subdomain(acct, create=True)
        print(f"account={acct}")
        print(f"url=https://{WORKER}.{sub}.workers.dev")
    elif sys.argv[1:] == ["json"]:
        if not call(f"/accounts/{acct}/workers/scripts/{WORKER}/settings").get("success"):
            sys.exit(1)  # not deployed yet
        sub = subdomain(acct, create=False)
        if not sub:
            sys.exit(1)
        print(json.dumps({"api": f"https://{WORKER}.{sub}.workers.dev"}))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
