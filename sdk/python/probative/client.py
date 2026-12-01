"""HTTP client for the Probative API."""

from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional, Union

import httpx


class ProbativeError(Exception):
    def __init__(self, status: int, detail: Any):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class Probative:
    """
    Probative(base_url, api_key="prb_...")  for server-side use
    Probative(base_url, token="<user token>") for browsers/agents acting for one user
    http_client: optionally inject a configured httpx.Client (proxies, retries, tests).
    """

    def __init__(self, base_url: str, api_key: Optional[str] = None, token: Optional[str] = None,
                 timeout: float = 60.0, http_client: Optional[httpx.Client] = None):
        if not (api_key or token):
            raise ValueError("api_key or token is required")
        headers = {"X-API-Key": api_key} if api_key else {"Authorization": f"Bearer {token}"}
        headers["User-Agent"] = "probative-sdk-python/0.1.0"
        self._client = http_client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)
        self._headers = headers

    def _request(self, method: str, path: str, **kwargs) -> Any:
        resp = self._client.request(method, path, headers={**self._headers, **kwargs.pop("headers", {})}, **kwargs)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise ProbativeError(resp.status_code, detail)
        return resp.json() if resp.content else None

    # ------------------------------------------------------------------ answers
    def ask(self, query: str, top_k: int = 5, acl_groups: Optional[List[str]] = None,
            verification: Optional[str] = None, sources: Optional[List[str]] = None, as_of: Optional[str] = None,
            reconcile: str = "auto", refresh_live: bool = True) -> Dict:
        body = {"query": query, "top_k": top_k, "reconcile": reconcile, "refresh_live": refresh_live}
        if acl_groups is not None:
            body["acl_groups"] = acl_groups
        if verification:
            body["verification"] = verification
        if sources:
            body["sources"] = sources
        if as_of:
            body["as_of"] = as_of
        return self._request("POST", "/v1/ask", json=body)

    def retrieve(self, query: str, top_k: int = 5, acl_groups: Optional[List[str]] = None,
                 diagnostics: bool = False, sources: Optional[List[str]] = None, as_of: Optional[str] = None) -> Dict:
        body = {"query": query, "top_k": top_k, "diagnostics": diagnostics}
        if acl_groups is not None:
            body["acl_groups"] = acl_groups
        if sources:
            body["sources"] = sources
        if as_of:
            body["as_of"] = as_of
        return self._request("POST", "/v1/retrieve", json=body)

    # ------------------------------------------------------------------ sources and provenance
    def create_source(self, key: str, name: str, kind: str = "documents", authority: int = 50, **fields) -> Dict:
        """Register a source. kind: documents | records | web | connector. Higher authority wins conflicts."""
        return self._request("POST", "/v1/sources", json={"key": key, "name": name, "kind": kind,
                                                          "authority": authority, **fields})

    def list_sources(self) -> Dict:
        return self._request("GET", "/v1/sources")

    def update_source(self, key: str, **fields) -> Dict:
        return self._request("PATCH", f"/v1/sources/{key}", json=fields)

    def push_records(self, source_key: str, records: List[Dict], mode: str = "upsert",
                     upstream_version: Optional[str] = None) -> Dict:
        """records: [{"id": ..., "title": ..., "fields": {...}}]. mode 'replace' withdraws missing records."""
        return self._request("POST", f"/v1/sources/{source_key}/records",
                             json={"records": records, "mode": mode, "upstream_version": upstream_version})

    def refresh_source(self, source_key: str) -> Dict:
        return self._request("POST", f"/v1/sources/{source_key}/refresh")

    def receipt_lineage(self, receipt_id: str) -> Dict:
        return self._request("GET", f"/v1/receipts/{receipt_id}/lineage")

    def evidence(self, chunk_id: str) -> Dict:
        return self._request("GET", f"/v1/evidence/{chunk_id}")

    # ------------------------------------------------------------------ documents
    def put_document(self, external_id: str, title: str, content: str, content_format: str = "markdown",
                     acl_groups: Optional[List[str]] = None, url: Optional[str] = None,
                     metadata: Optional[dict] = None, source: Optional[str] = None,
                     effective_from: Optional[str] = None, effective_to: Optional[str] = None,
                     supersedes: Optional[List[str]] = None) -> Dict:
        return self._request("POST", "/v1/documents", json={
            "external_id": external_id, "title": title, "content": content, "content_format": content_format,
            "acl_groups": acl_groups or [], "url": url, "metadata": metadata or {}, "source": source,
            "effective_from": effective_from, "effective_to": effective_to, "supersedes": supersedes or []})

    def upload_document(self, file: Union[str, Path, BinaryIO], filename: Optional[str] = None,
                        external_id: Optional[str] = None, title: Optional[str] = None,
                        acl_groups: Optional[List[str]] = None, url: Optional[str] = None) -> Dict:
        if isinstance(file, (str, Path)):
            path = Path(file)
            handle, filename = path.open("rb"), filename or path.name
        else:
            handle, filename = file, filename or getattr(file, "name", "document")
        data = {k: v for k, v in {"external_id": external_id, "title": title, "url": url,
                                  "acl_groups": ",".join(acl_groups) if acl_groups else None}.items() if v}
        try:
            return self._request("POST", "/v1/documents/upload", files={"file": (Path(filename).name, handle)},
                                 data=data)
        finally:
            if isinstance(file, (str, Path)):
                handle.close()

    def list_documents(self, limit: int = 50, offset: int = 0) -> Dict:
        return self._request("GET", "/v1/documents", params={"limit": limit, "offset": offset})

    def withdraw_document(self, document_id: str) -> Dict:
        return self._request("DELETE", f"/v1/documents/{document_id}")

    # ------------------------------------------------------------------ receipts
    def get_receipt(self, receipt_id: str) -> Dict:
        return self._request("GET", f"/v1/receipts/{receipt_id}")

    def list_receipts(self, **filters) -> Dict:
        return self._request("GET", "/v1/receipts", params=filters)

    def verify_receipt(self, receipt: Dict, query: Optional[str] = None, answer: Optional[str] = None) -> Dict:
        """Server-side check: signature, optional hash match, and whether cited passages are still current."""
        body = {k: receipt[k] for k in ("payload", "signature", "key_id") if k in receipt}
        if query is not None:
            body["query"] = query
        if answer is not None:
            body["answer"] = answer
        return self._request("POST", "/v1/receipts/verify", json=body)

    def public_keys(self) -> Dict:
        return self._request("GET", "/v1/receipts/public-keys")

    def receipt_anchor(self, receipt_id: str) -> Dict:
        return self._request("GET", f"/v1/receipts/{receipt_id}/anchor")

    # ------------------------------------------------------------------ drift and analysis
    def drift_events(self, **filters) -> Dict:
        return self._request("GET", "/v1/drift/events", params=filters)

    def drift_report(self, since: Optional[str] = None) -> Dict:
        return self._request("GET", "/v1/drift/report", params={"since": since} if since else None)

    def contradictions(self, topic: Optional[str] = None, limit: int = 25) -> Dict:
        return self._request("POST", "/v1/analysis/contradictions", json={"topic": topic, "limit": limit})

    def coverage_gaps(self, since: Optional[str] = None) -> Dict:
        return self._request("GET", "/v1/analysis/gaps", params={"since": since} if since else None)

    # ------------------------------------------------------------------ identity and webhooks
    def create_user_token(self, subject: str, groups: Optional[List[str]] = None, ttl_seconds: int = 3600) -> Dict:
        return self._request("POST", "/v1/auth/user-tokens",
                             json={"subject": subject, "groups": groups or [], "ttl_seconds": ttl_seconds})

    def create_webhook(self, url: str, events: Optional[List[str]] = None, description: str = "") -> Dict:
        return self._request("POST", "/v1/webhooks",
                             json={"url": url, "events": events or ["drift.detected"], "description": description})

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
