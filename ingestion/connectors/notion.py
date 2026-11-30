"""
Notion (API version 2022-06-28). Pages shared with the integration are found
with /v1/search; their block trees are converted to structural HTML.
"""

import html
from typing import AsyncIterator, List

from ingestion.connectors.base import Connector, FieldSpec, SourceDocument

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
MAX_DEPTH = 3


def _rich(items: List[dict]) -> str:
    return html.escape("".join(i.get("plain_text", "") for i in items or []))


def blocks_to_html(blocks: List[dict]) -> str:
    out = []
    for b in blocks:
        kind = b.get("type")
        data = b.get(kind) or {}
        text = _rich(data.get("rich_text", []))
        if kind in ("heading_1", "heading_2", "heading_3"):
            out.append(f"<h{kind[-1]}>{text}</h{kind[-1]}>")
        elif kind in ("paragraph", "quote", "callout", "bulleted_list_item", "numbered_list_item", "to_do", "toggle"):
            if text:
                out.append(f"<p>{text}</p>")
        elif kind == "code":
            out.append(f"<pre>{text}</pre>")
        elif kind == "table":
            rows = b.get("_children", [])
            cells = ["".join(f"<td>{_rich(c)}</td>" for c in (r.get("table_row") or {}).get("cells", [])) for r in rows]
            out.append("<table>" + "".join(f"<tr>{c}</tr>" for c in cells) + "</table>")
            continue
        if b.get("_children") and kind != "table":
            out.append(blocks_to_html(b["_children"]))
    return "\n".join(out)


class NotionSource(Connector):
    type = "notion"
    display_name = "Notion"
    category = "knowledge base"
    allowed_host_suffixes = ["api.notion.com"]
    fields = [
        FieldSpec("integration_token", "Internal integration secret. Share the pages to ingest with it.", secret=True),
        FieldSpec("max_pages", "Maximum pages per sync.", required=False, kind="integer", default=500),
    ]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.secrets['integration_token']}", "Notion-Version": VERSION}

    async def _children(self, block_id: str, depth: int) -> List[dict]:
        out, cursor = [], None
        while True:
            params = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
            body = (await self.http.get(f"{API}/blocks/{block_id}/children", params=params,
                                        headers=self._headers())).json()
            for block in body.get("results", []):
                if block.get("has_children") and depth < MAX_DEPTH and block.get("type") != "child_page":
                    block["_children"] = await self._children(block["id"], depth + 1)
                out.append(block)
            if not body.get("has_more"):
                return out
            cursor = body.get("next_cursor")

    async def documents(self) -> AsyncIterator[SourceDocument]:
        cursor, seen, limit = None, 0, int(self.cfg("max_pages", 500))
        while seen < limit:
            payload = {"filter": {"property": "object", "value": "page"}, "page_size": 100,
                       **({"start_cursor": cursor} if cursor else {})}
            body = (await self.http.post(f"{API}/search", json=payload, headers=self._headers())).json()
            for page in body.get("results", []):
                if seen >= limit:
                    break
                props = page.get("properties") or {}
                title = next((_rich(p.get("title", [])) for p in props.values() if p.get("type") == "title"), "")
                markup = f"<h1>{title}</h1>\n" + blocks_to_html(await self._children(page["id"], 1))
                seen += 1
                yield SourceDocument(
                    external_id=f"notion:{page['id']}", title=html.unescape(title) or page["id"], html=markup,
                    raw_bytes=markup.encode("utf-8"), url=page.get("url"),
                    metadata={"last_edited_time": page.get("last_edited_time")},
                )
            if not body.get("has_more"):
                return
            cursor = body.get("next_cursor")
