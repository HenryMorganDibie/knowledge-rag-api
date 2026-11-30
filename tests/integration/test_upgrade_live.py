"""A database created by the single-tenant release upgrades in place on startup."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.conftest import app_url, execute, fetch, requires_db, run
from tests.integration.helpers import ADMIN

pytestmark = requires_db

LEGACY_DDL = [
    "CREATE TYPE source_type_enum AS ENUM ('document360', 'sharepoint')",
    """CREATE TABLE document_sources (id uuid PRIMARY KEY, source_type source_type_enum NOT NULL,
        external_id varchar(512) NOT NULL UNIQUE, title text NOT NULL, url text, acl_groups json,
        content_fingerprint varchar(64), last_ingested_at timestamp, is_active boolean, metadata json)""",
    """CREATE TABLE document_revisions (id uuid PRIMARY KEY, source_id uuid REFERENCES document_sources(id),
        revision_number int NOT NULL, content_fingerprint varchar(64) NOT NULL, ingested_at timestamp,
        change_summary text, s3_raw_key text, chunk_count int)""",
    "INSERT INTO document_sources VALUES ('11111111-1111-4111-8111-111111111111', 'document360', 'art-1', "
    "'Legacy Article', null, '[]', 'fp', now(), true, '{}')",
    "INSERT INTO document_revisions VALUES ('22222222-2222-4222-8222-222222222222', "
    "'11111111-1111-4111-8111-111111111111', 1, 'fp', now(), null, null, 0)",
]


async def _create_legacy():
    engine = create_async_engine(app_url())
    async with engine.begin() as conn:
        for ddl in LEGACY_DDL:
            await conn.execute(text(ddl))
    await engine.dispose()


def test_legacy_rows_move_to_default_tenant(live_settings, request):
    run(_create_legacy())
    client = request.getfixturevalue("client")      # app startup runs init_db + upgrade
    docs = client.get("/v1/documents", headers=ADMIN).json()["documents"]
    assert [(d["external_id"], d["title"], d["source_type"]) for d in docs] == [("art-1", "Legacy Article", "document360")]
    cols = run(fetch("SELECT data_type FROM information_schema.columns "
                     "WHERE table_name = 'document_sources' AND column_name = 'source_type'", as_app=False))
    assert cols[0][0] == "character varying"


def test_private_schema_via_search_path_and_migrate_endpoint(live_settings, monkeypatch, request):
    run(execute("CREATE SCHEMA IF NOT EXISTS warrant AUTHORIZATION warrant_app"))
    monkeypatch.setattr(live_settings, "DATABASE_SEARCH_PATH", "warrant,public")
    client = request.getfixturevalue("client")
    assert client.post("/v1/admin/migrate", headers=ADMIN).json() == {"status": "ok"}
    tables = run(fetch("SELECT table_schema FROM information_schema.tables WHERE table_name = 'answer_receipts'",
                       as_app=False))
    assert [t[0] for t in tables] == ["warrant"]
    assert client.post("/v1/admin/tenants", headers=ADMIN, json={"slug": "acme", "name": "Acme"}).status_code == 201
