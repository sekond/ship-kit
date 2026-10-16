#!/usr/bin/env python3
"""Prove production serves what was just released. Standard library only.

Every URL in the live sitemap must return 200 without a redirect, plus any extra URLs
given on the command line. Run after a deploy, never as a gate before one: it reports
that a bad deploy happened, immediately, instead of weeks later in Search Console.

With --expect-version it also asserts that the live version marker matches the version
being released. Without that check a skipped or failed deploy still passes: the old site
is up and every URL still returns 200, so the release reports green having published
nothing.

Usage: smoke_check.py --base https://example.com [--sitemap /sitemap.xml] [--also /path ...]
                      [--version-url /version.txt --expect-version 1.2.3]
"""
import argparse
import re
import sys
import urllib.error
import urllib.request

TIMEOUT = 20


def fetch(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "smoke-check/1.0"})
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception as exc:  # noqa: BLE001 - a failed connection is a failed check
        return f"error: {exc}", b""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 301 from a sitemap URL is a finding, not a success — surface it as its own status."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="production origin, e.g. https://example.com")
    ap.add_argument("--sitemap", default="/sitemap.xml")
    ap.add_argument("--also", nargs="*", default=[], help="extra paths or absolute URLs")
    ap.add_argument("--version-url", help="path serving the deployed version, e.g. /version.txt")
    ap.add_argument("--expect-version", help="version the live marker must equal")
    args = ap.parse_args()

    base = args.base.rstrip("/")
    urls = []

    status, body = fetch(base + args.sitemap)
    if status != 200:
        print(f"FAIL {status}  {base}{args.sitemap}")
        return 1
    urls += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body.decode("utf-8", "replace"))

    for extra in args.also:
        urls.append(extra if extra.startswith("http") else base + extra)

    failures = 0
    for url in dict.fromkeys(urls):
        status, _ = fetch(url)
        if status != 200:
            print(f"FAIL {status}  {url}")
            failures += 1

    if args.expect_version:
        if not args.version_url:
            print("FAIL --expect-version needs --version-url")
            return 1
        status, body = fetch(base + args.version_url)
        live = body.decode("utf-8", "replace").strip()
        if status != 200 or live != args.expect_version.strip():
            print(f"FAIL version marker: live={live!r} status={status} expected={args.expect_version!r}")
            failures += 1
        else:
            print(f"version marker ok: {live}")

    print(f"checked {len(set(urls))} URLs, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
