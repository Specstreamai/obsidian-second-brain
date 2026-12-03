# SPDX-FileCopyrightText: 2026 Eugeniu Ghelbur and contributors
# SPDX-License-Identifier: MIT
# Author: Eugeniu Ghelbur (AI Automation Engineer working on agent memory), https://github.com/eugeniughelbur/obsidian-second-brain
# Questions or consulting: e.ghelbur@gmail.com | https://www.linkedin.com/in/eugeniu-ghelbur/ | More: https://theaioperator.io | https://x.com/eugeniu_ghelbur
"""SpecStream search source. Opt-in keyed extra for the free-mode pool, off by default.

Joins the aggregation pool only when RESEARCH_SPECSTREAM=1 and
SPECSTREAM_API_KEY are both set (the caller checks; see
research._free_sources, and the constructor refuses otherwise). Unset means it
never runs and makes no request, and SPECSTREAM_API_KEY alone never switches
it on, so a key kept in the shell for another tool does not start paid calls.
SpecStream runs the API and bills per search: the fast tier used here is
$1/1,000 searches, with $2 of credit for new accounts (as of 2026-12,
specstream.ai). The query text is what gets sent. Plain requests against the
REST API, no SDK, so the dependency list stays unchanged and the test suite
never needs a vendor package.
"""

from __future__ import annotations

import os
import re

from .. import cache, http
from ..result import Result
from ..source_config import load

API_URL = "https://api.specstream.ai/v1/web-search"
MAX_RESULTS = 20
# Snippets and highlights are page text; collapse whitespace and cap them so
# the aggregated JSON stays the same size it is for every other source.
MAX_SNIPPET_CHARS = 500


def _preview(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    collapsed = re.sub(r"\s+", " ", text).strip()
    if not collapsed:
        return None
    if len(collapsed) > MAX_SNIPPET_CHARS:
        return collapsed[:MAX_SNIPPET_CHARS].rstrip()
    return collapsed


def _snippet(item: dict) -> str | None:
    text = item.get("snippet")
    if not text:
        highlights = item.get("highlights") or []
        text = " ".join(h for h in highlights if isinstance(h, str))
    return _preview(text)


def _error_message(resp) -> str:
    """The API's own `error.message`, else the HTTP reason."""
    try:
        err = resp.json().get("error") or {}
        message = err.get("message") if isinstance(err, dict) else None
    except ValueError:
        message = None
    return message or resp.reason or "request failed"


class SpecStreamSource:
    name = "specstream"

    def __init__(self, retries: int = 1) -> None:
        if os.environ.get("RESEARCH_SPECSTREAM", "").strip() != "1":
            raise RuntimeError("SpecStreamSource requires RESEARCH_SPECSTREAM=1")
        key = os.environ.get("SPECSTREAM_API_KEY", "").strip()
        if not key:
            raise RuntimeError("SpecStreamSource requires SPECSTREAM_API_KEY")
        self._key = key
        self._session = http.get_session(retries=retries, backoff=1.0)
        self._ttl = load().cache_ttl_hours

    def search(self, query: str, n: int = 10) -> list[Result]:
        cached = cache.get(self.name, query, ttl_hours=self._ttl)
        if cached is not None:
            return [Result(**r) for r in cached]

        # The shared session's User-Agent carries RESEARCH_CONTACT_EMAIL for the
        # arXiv/CrossRef/OpenAlex polite pools. SpecStream gets the bare toolkit
        # name instead, so nothing about the user goes out with the query.
        resp = self._session.get(
            API_URL,
            params={"q": query, "num": max(1, min(n, MAX_RESULTS)), "speed": "fast"},
            headers={
                "Authorization": f"Bearer {self._key}",
                "Accept": "application/json",
                "User-Agent": http.USER_AGENT_BASE,
            },
            timeout=http.DEFAULT_TIMEOUT,
        )
        if not resp.ok:
            # 401 bad key, 402 out of credit, 429 busy. The aggregator turns
            # this into a `specstream: ...` warning; the key is never in it.
            raise RuntimeError(f"HTTP {resp.status_code}: {_error_message(resp)}")
        payload = resp.json()

        # Results live under `data.sources`, not at the top level.
        sources = (payload.get("data") or {}).get("sources") or []
        results = [
            Result(
                source=self.name,
                title=item.get("title") or "",
                url=item.get("url") or "",
                snippet=_snippet(item),
                posted_at=item.get("published") or None,
            )
            for item in sources
            if isinstance(item, dict) and item.get("url")
        ]
        if results:
            cache.put(self.name, query, results)
        return results


__all__ = ["SpecStreamSource"]
