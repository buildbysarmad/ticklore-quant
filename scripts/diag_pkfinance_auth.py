"""
Standalone diagnostic script for pkfinance.info authentication.
Run with:  uv run python scripts/diag_pkfinance_auth.py

Does NOT import the full app. Uses httpx directly.
Prints the full login page HTML + POST response details so we can
understand exactly what the server expects and returns.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

# Load .env manually so we don't need the full app stack
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent.parent / ".env")
except ImportError:
    pass

import httpx

EMAIL = os.getenv("PKFINANCE_EMAIL", "")
PASSWORD = os.getenv("PKFINANCE_PASSWORD", "")
BASE_URL = os.getenv("PKFINANCE_BASE_URL", "https://pkfinance.info")
LOGIN_URL = f"{BASE_URL}/loginPage"

SEP = "=" * 70


async def main() -> None:
    if not EMAIL or not PASSWORD:
        print("ERROR: PKFINANCE_EMAIL and PKFINANCE_PASSWORD must be set in .env")
        sys.exit(1)

    print(SEP)
    print(f"TARGET  : {LOGIN_URL}")
    print(f"EMAIL   : {EMAIL}")
    print(SEP)

    # ------------------------------------------------------------------ #
    # Step 1: GET the login page
    # ------------------------------------------------------------------ #
    print("\n>>> STEP 1: GET login page\n")
    async with httpx.AsyncClient(follow_redirects=True, timeout=30.0) as client:
        get_resp = await client.get(LOGIN_URL)

    print(f"Status  : {get_resp.status_code}")
    print(f"URL     : {get_resp.url}")
    print(f"Cookies : {dict(get_resp.cookies)}")
    print(f"Headers : {dict(get_resp.headers)}")
    print("\n--- Full HTML (first 3000 chars) ---")
    print(get_resp.text[:3000])
    print("\n--- Full HTML (last 1000 chars) ---")
    print(get_resp.text[-1000:])

    pre_cookies = dict(get_resp.cookies)

    # Parse form with BeautifulSoup if available
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(get_resp.text, "html.parser")
        forms = soup.find_all("form")
        print(f"\n--- Forms found: {len(forms)} ---")
        for idx, form in enumerate(forms):
            print(f"  Form #{idx}: action={form.get('action')!r}  method={form.get('method')!r}")
            for inp in form.find_all("input"):
                print(f"    input name={inp.get('name')!r}  type={inp.get('type')!r}  value={str(inp.get('value',''))[:40]!r}")
    except ImportError:
        print("(BeautifulSoup not available — install beautifulsoup4 to see parsed form)")

    # ------------------------------------------------------------------ #
    # Step 2: POST credentials
    # ------------------------------------------------------------------ #
    print(f"\n{SEP}")
    print(">>> STEP 2: POST credentials\n")

    # pkfinance.info is Zope/CookieCrumbler — uses __ac_name / __ac_password
    post_data = {
        "__ac_name": EMAIL,
        "__ac_password": PASSWORD,
    }

    print(f"\nPOST data keys: {list(post_data.keys())}")
    print(f"Pre-auth cookies: {pre_cookies}")

    async with httpx.AsyncClient(
        cookies=pre_cookies,
        follow_redirects=False,
        timeout=30.0,
    ) as client:
        post_resp = await client.post(LOGIN_URL, data=post_data)

    print(f"\nStatus         : {post_resp.status_code}")
    print(f"Location hdr   : {post_resp.headers.get('location', '(none)')}")
    print(f"Set-Cookie hdr : {post_resp.headers.get('set-cookie', '(none)')}")
    print(f"Cookies on resp: {dict(post_resp.cookies)}")
    print(f"History        : {post_resp.history}")
    print("\n--- Response body (first 2000 chars) ---")
    print(post_resp.text[:2000])

    # ------------------------------------------------------------------ #
    # Step 3: Follow redirect manually if it's a 302
    # ------------------------------------------------------------------ #
    if post_resp.status_code in (301, 302, 303, 307, 308):
        location = post_resp.headers.get("location", "")
        print(f"\n{SEP}")
        print(f">>> STEP 3: Following redirect to {location!r}\n")
        all_cookies = {**pre_cookies, **dict(post_resp.cookies)}
        async with httpx.AsyncClient(cookies=all_cookies, follow_redirects=True, timeout=30.0) as client:
            redirect_resp = await client.get(location)
        print(f"Status  : {redirect_resp.status_code}")
        print(f"Cookies : {dict(redirect_resp.cookies)}")
        print(f"Body (first 500): {redirect_resp.text[:500]}")

    print(f"\n{SEP}")
    print("DONE — paste this entire output into the chat.")
    print(SEP)


asyncio.run(main())
