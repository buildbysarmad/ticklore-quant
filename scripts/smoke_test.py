"""
Smoke test for ticklore-quant.

Requires a running app (uvicorn app.main:app --port 28402) and a populated DB.

Usage:
    python scripts/smoke_test.py [--base-url http://localhost:28402]
"""

from __future__ import annotations

import argparse
import sys

import httpx


def _check(label: str, passed: bool, detail: str = "") -> bool:
    status = "[✓]" if passed else "[✗]"
    msg = f"  {status} {label}"
    if detail:
        msg += f" — {detail}"
    print(msg)
    return passed


def _screener_items(payload: object) -> list:
    if isinstance(payload, dict):
        items = payload.get("items")
        if isinstance(items, list):
            return items
        companies = payload.get("companies")
        if isinstance(companies, list):
            return companies
    if isinstance(payload, list):
        return payload
    return []


def run_smoke_test(base_url: str) -> bool:
    client = httpx.Client(base_url=base_url, timeout=15.0)
    all_passed = True

    print(f"\nSmoke test against: {base_url}\n")

    # [✓] Health endpoint responds 200
    try:
        r = client.get("/analyzer/health")
        passed = r.status_code == 200
        _check("Health endpoint responds 200", passed, f"status={r.status_code}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Health endpoint responds 200", False, str(exc))
        all_passed = False

    _json = {"Accept": "application/json"}

    # [✓] Screener returns > 0 companies
    companies: list = []
    try:
        r = client.get("/analyzer/screener", headers=_json)
        data = r.json()
        companies = _screener_items(data)
        count = len(companies)
        passed = r.status_code == 200 and count > 0
        _check("Screener returns > 0 companies", passed, f"count={count}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Screener returns > 0 companies", False, str(exc))
        all_passed = False

    # [✓] At least 1 BUY signal exists
    buy_companies: list = []
    try:
        r = client.get("/analyzer/screener?signal=BUY", headers=_json)
        data = r.json()
        buy_companies = _screener_items(data)
        passed = r.status_code == 200 and len(buy_companies) > 0
        _check("At least 1 BUY signal exists", passed, f"buys={len(buy_companies)}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("At least 1 BUY signal exists", False, str(exc))
        all_passed = False

    # [✓] Company detail for first BUY company loads
    first_buy_symbol: str | None = None
    if buy_companies:
        first = buy_companies[0]
        first_buy_symbol = first.get("symbol") if isinstance(first, dict) else None
    if first_buy_symbol:
        try:
            r = client.get(
                f"/analyzer/companies/{first_buy_symbol}",
                headers=_json,
            )
            passed = r.status_code == 200
            _check(
                f"Company detail for {first_buy_symbol} loads",
                passed,
                f"status={r.status_code}",
            )
            all_passed = all_passed and passed
        except Exception as exc:
            _check("Company detail for first BUY company loads", False, str(exc))
            all_passed = False
    else:
        _check("Company detail for first BUY company loads", False, "no BUY company found")
        all_passed = False

    # [✓] Market strip returns HTML
    try:
        r = client.get(
            "/analyzer/partials/market-strip",
            headers={"Accept": "text/html"},
        )
        passed = r.status_code == 200 and "text/html" in r.headers.get("content-type", "")
        _check(
            "Market strip returns HTML",
            passed,
            f"content-type={r.headers.get('content-type', 'none')}",
        )
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Market strip returns HTML", False, str(exc))
        all_passed = False

    # [✓] Company search typeahead
    try:
        q = (first_buy_symbol or "EN")[:2]
        r = client.get(f"/analyzer/companies/search?q={q}", headers=_json)
        results = r.json() if r.status_code == 200 else []
        passed = r.status_code == 200 and isinstance(results, list) and len(results) > 0
        _check("Company search returns results", passed, f"q={q!r} count={len(results)}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Company search returns results", False, str(exc))
        all_passed = False

    # [✓] Changes feed
    try:
        r = client.get("/analyzer/changes", headers=_json)
        passed = r.status_code == 200 and isinstance(r.json(), dict)
        detail = ""
        if passed:
            body = r.json()
            detail = (
                f"flips={len(body.get('signal_flips', []))} "
                f"movers={len(body.get('top_movers', []))}"
            )
        else:
            detail = f"status={r.status_code}"
        _check("Changes feed responds", passed, detail)
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Changes feed responds", False, str(exc))
        all_passed = False

    # [✓] Watchlist list endpoint (JSON via Accept)
    try:
        r = client.get("/analyzer/watchlist", headers=_json)
        passed = r.status_code == 200 and isinstance(r.json(), list)
        _check(
            "Watchlist JSON endpoint responds",
            passed,
            f"status={r.status_code} items={len(r.json()) if passed else 0}",
        )
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Watchlist JSON endpoint responds", False, str(exc))
        all_passed = False

    # [✓] Coverage report partial
    try:
        r = client.get(
            "/analyzer/partials/coverage-report",
            headers={"Accept": "text/html"},
        )
        passed = r.status_code == 200 and "text/html" in r.headers.get("content-type", "")
        _check("Coverage report returns HTML", passed, f"status={r.status_code}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Coverage report returns HTML", False, str(exc))
        all_passed = False

    # [✓] Scheduler shows 6 jobs registered
    try:
        r = client.get("/analyzer/scheduler/jobs")
        jobs = r.json() if r.status_code == 200 else []
        passed = r.status_code == 200 and len(jobs) == 6
        _check("Scheduler shows 6 jobs registered", passed, f"jobs={len(jobs)}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Scheduler shows 6 jobs registered", False, str(exc))
        all_passed = False

    # [✓] Today page renders
    try:
        r = client.get("/analyzer/", headers={"Accept": "text/html"})
        body = r.text.lower() if r.status_code == 200 else ""
        passed = r.status_code == 200 and ("today" in body or "conviction" in body)
        _check("Today page renders", passed, f"status={r.status_code}")
        all_passed = all_passed and passed
    except Exception as exc:
        _check("Today page renders", False, str(exc))
        all_passed = False

    print()
    if all_passed:
        print("All checks passed.")
    else:
        print("One or more checks FAILED.")
    return all_passed


def main() -> None:
    parser = argparse.ArgumentParser(description="ticklore-quant smoke test")
    parser.add_argument(
        "--base-url",
        default="http://localhost:28402",
        help="Base URL of the running app (default: http://localhost:28402)",
    )
    args = parser.parse_args()
    passed = run_smoke_test(args.base_url)
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
