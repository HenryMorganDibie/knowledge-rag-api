from tests.conftest import SERVICE_KEY

ADMIN = {"X-API-Key": SERVICE_KEY}


def create_tenant(client, slug: str) -> tuple[str, dict]:
    r = client.post("/v1/admin/tenants", json={"slug": slug, "name": slug.title()}, headers=ADMIN)
    assert r.status_code == 201, r.text
    body = r.json()
    return body["tenant"]["id"], {"X-API-Key": body["api_key"]["api_key"]}


def put_doc(client, headers, external_id, title, content, groups=None, fmt="markdown"):
    r = client.post("/v1/documents", headers=headers, json={
        "external_id": external_id, "title": title, "content": content, "content_format": fmt,
        "acl_groups": groups or [],
    })
    assert r.status_code == 201, r.text
    return r.json()
