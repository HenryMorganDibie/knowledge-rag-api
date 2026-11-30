"""
Canvas LMS: course pages (policies, handbooks, syllabi) for schools and
universities. Auth: a Canvas access token. Pagination follows RFC 5988
Link headers, which must stay on the configured Canvas host.
"""

from typing import AsyncIterator, Optional
from urllib.parse import urlsplit

from ingestion.connectors.base import Connector, ConnectorError, FieldSpec, SourceDocument


def next_link(link_header: Optional[str]) -> Optional[str]:
    for part in (link_header or "").split(","):
        segments = part.split(";")
        if len(segments) >= 2 and 'rel="next"' in segments[1]:
            return segments[0].strip().strip("<>")
    return None


class CanvasSource(Connector):
    type = "canvas"
    display_name = "Canvas LMS"
    category = "education"
    fields = [
        FieldSpec("base_url", "Canvas instance URL, e.g. https://school.instructure.com"),
        FieldSpec("course_ids", "Course IDs whose pages to ingest.", kind="list"),
        FieldSpec("access_token", "Canvas API access token.", secret=True),
    ]

    async def _paged(self, url: str):
        host = urlsplit(self.config["base_url"]).hostname
        headers = {"Authorization": f"Bearer {self.secrets['access_token']}"}
        params = {"per_page": 100}
        while url:
            resp = await self.http.get(url, headers=headers, params=params)
            for item in resp.json():
                yield item
            url, params = next_link(resp.headers.get("link")), None
            if url and urlsplit(url).hostname != host:
                raise ConnectorError("Canvas pagination link left the configured host")

    async def documents(self) -> AsyncIterator[SourceDocument]:
        base = self.config["base_url"].rstrip("/")
        headers = {"Authorization": f"Bearer {self.secrets['access_token']}"}
        for course in self.config["course_ids"]:
            async for page in self._paged(f"{base}/api/v1/courses/{course}/pages"):
                if page.get("published") is False:
                    continue
                full = (await self.http.get(f"{base}/api/v1/courses/{course}/pages/{page['url']}",
                                            headers=headers)).json()
                body = full.get("body") or ""
                title = full.get("title") or page["url"]
                markup = f"<h1>{title}</h1>\n{body}"
                yield SourceDocument(
                    external_id=f"canvas:{course}:{page.get('page_id') or page['url']}", title=title, html=markup,
                    raw_bytes=markup.encode("utf-8"), url=full.get("html_url"), category_path=f"Course {course}",
                    metadata={"updated_at": full.get("updated_at")},
                )
