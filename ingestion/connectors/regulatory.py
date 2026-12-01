"""
Regulatory change feeds.

- Federal Register (public API, no key): rules, proposed rules and notices
  by agency, with the full text of each document.
- RSS / Atom: most regulators publish one (bulletins, enforcement actions,
  guidance). Item content is ingested; optionally the linked page as well.

Feeds are ordinary documents in Probative, so contradiction detection can set a
new rule against the internal policy it affects, and drift tracking sees
every amendment.
"""

import html
import re
import xml.etree.ElementTree as ET
from typing import AsyncIterator, List, Optional

from ingestion.connectors.base import Connector, ConnectorError, FieldSpec, SourceDocument

FR_API = "https://www.federalregister.gov/api/v1"
MAX_FEED_BYTES = 5 * 1024 * 1024


class FederalRegisterSource(Connector):
    type = "federal_register"
    display_name = "US Federal Register"
    category = "regulatory"
    allowed_host_suffixes = ["federalregister.gov"]
    fields = [
        FieldSpec("agencies", "Agency slugs, e.g. [\"consumer-financial-protection-bureau\"].", kind="list"),
        FieldSpec("document_types", "RULE, PRORULE, NOTICE, PRESDOCU.", required=False, kind="list",
                  default=["RULE", "PRORULE"]),
        FieldSpec("term", "Optional full-text search term.", required=False),
        FieldSpec("published_since", "YYYY-MM-DD.", required=False),
        FieldSpec("max_documents", "Maximum documents per sync.", required=False, kind="integer", default=100),
    ]

    async def documents(self) -> AsyncIterator[SourceDocument]:
        params: List[tuple] = [("per_page", "50"), ("order", "newest")]
        for agency in self.config["agencies"]:
            params.append(("conditions[agencies][]", agency))
        for kind in self.cfg("document_types", ["RULE", "PRORULE"]):
            params.append(("conditions[type][]", kind))
        if self.cfg("term"):
            params.append(("conditions[term]", self.config["term"]))
        if self.cfg("published_since"):
            params.append(("conditions[publication_date][gte]", self.config["published_since"]))
        for f in ("document_number", "title", "type", "abstract", "html_url", "body_html_url", "publication_date",
                  "agencies", "effective_on", "citation"):
            params.append(("fields[]", f))
        url: Optional[str] = f"{FR_API}/documents.json"
        limit, seen = int(self.cfg("max_documents", 100)), 0
        while url and seen < limit:
            body = (await self.http.get(url, params=params)).json()
            for d in body.get("results", []):
                if seen >= limit:
                    return
                seen += 1
                full = ""
                if d.get("body_html_url"):
                    full = (await self.http.get(d["body_html_url"])).text
                agencies = ", ".join(a.get("name", "") for a in d.get("agencies") or [] if a.get("name"))
                markup = (f"<h1>{html.escape(d.get('title', ''))}</h1>"
                          f"<p>{html.escape(d.get('type', ''))} published {d.get('publication_date')} by "
                          f"{html.escape(agencies)}. Effective {d.get('effective_on') or 'date not stated'}.</p>"
                          f"<h2>Summary</h2><p>{html.escape(d.get('abstract') or '')}</p>{full}")
                yield SourceDocument(
                    external_id=f"federal-register:{d['document_number']}", title=d.get("title") or d["document_number"],
                    html=markup, raw_bytes=markup.encode("utf-8"), url=d.get("html_url"),
                    category_path=f"Federal Register > {agencies}",
                    metadata={"document_type": d.get("type"), "publication_date": d.get("publication_date"),
                              "effective_on": d.get("effective_on"), "citation": d.get("citation")},
                )
            url, params = body.get("next_page_url"), []
            if url and not url.startswith(FR_API):
                raise ConnectorError("Federal Register pagination left the API host")


ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


def parse_feed(xml_bytes: bytes) -> List[dict]:
    """RSS 2.0 and Atom 1.0 items as {id, title, link, content, published}. DTDs are refused."""
    if b"<!DOCTYPE" in xml_bytes[:2048].upper() or b"<!ENTITY" in xml_bytes[:4096].upper():
        raise ConnectorError("Feeds with DTDs or entity declarations are refused")
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.iter("item"):
        items.append({
            "id": (item.findtext("guid") or item.findtext("link") or "").strip(),
            "title": (item.findtext("title") or "").strip(),
            "link": (item.findtext("link") or "").strip(),
            "content": item.findtext(CONTENT) or item.findtext("description") or "",
            "published": item.findtext("pubDate"),
        })
    for entry in root.iter(f"{ATOM}entry"):
        link = entry.find(f"{ATOM}link[@rel='alternate']")
        if link is None:
            link = entry.find(f"{ATOM}link")
        items.append({
            "id": (entry.findtext(f"{ATOM}id") or "").strip(),
            "title": (entry.findtext(f"{ATOM}title") or "").strip(),
            "link": link.get("href", "") if link is not None else "",
            "content": entry.findtext(f"{ATOM}content") or entry.findtext(f"{ATOM}summary") or "",
            "published": entry.findtext(f"{ATOM}updated") or entry.findtext(f"{ATOM}published"),
        })
    return [i for i in items if i["id"] or i["link"]]


class RSSSource(Connector):
    type = "rss"
    display_name = "RSS / Atom feed"
    category = "regulatory"
    fields = [
        FieldSpec("feed_urls", "Feed URLs (https).", kind="list"),
        FieldSpec("fetch_linked_pages", "Also ingest each item's linked page.", required=False, kind="boolean",
                  default=False),
        FieldSpec("max_items", "Maximum items per feed.", required=False, kind="integer", default=50),
    ]

    async def documents(self) -> AsyncIterator[SourceDocument]:
        for feed_url in self.config["feed_urls"]:
            resp = await self.http.get(feed_url)
            if len(resp.content) > MAX_FEED_BYTES:
                raise ConnectorError("Feed too large")
            for item in parse_feed(resp.content)[: int(self.cfg("max_items", 50))]:
                content = item["content"]
                if self.cfg("fetch_linked_pages") and item["link"].startswith("https://"):
                    try:
                        content = (await self.http.get(item["link"])).text
                    except ConnectorError:
                        pass  # keep the feed summary
                body = content if re.search(r"<[a-z][^>]*>", content or "") else f"<p>{html.escape(content or '')}</p>"
                markup = f"<h1>{html.escape(item['title'])}</h1>{body}"
                yield SourceDocument(
                    external_id=f"rss:{item['id'] or item['link']}"[:512], title=item["title"] or item["link"],
                    html=markup, raw_bytes=markup.encode("utf-8"), url=item["link"] or None,
                    category_path=f"Feed > {feed_url}", metadata={"published": item["published"], "feed": feed_url},
                )
