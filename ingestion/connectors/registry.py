"""All connector types available to tenants."""

from typing import Dict, Type

from ingestion.connectors.adapters import Document360Source, SharePointSource
from ingestion.connectors.base import Connector
from ingestion.connectors.box import BoxSource
from ingestion.connectors.canvas import CanvasSource
from ingestion.connectors.confluence import ConfluenceSource
from ingestion.connectors.google_drive import GoogleDriveSource
from ingestion.connectors.legal import IManageSource, NetDocumentsSource
from ingestion.connectors.notion import NotionSource
from ingestion.connectors.regulatory import FederalRegisterSource, RSSSource

CONNECTORS: Dict[str, Type[Connector]] = {c.type: c for c in (
    SharePointSource, Document360Source, ConfluenceSource, NotionSource, GoogleDriveSource, BoxSource,
    IManageSource, NetDocumentsSource, CanvasSource, FederalRegisterSource, RSSSource,
)}


def get_connector_class(kind: str) -> Type[Connector]:
    if kind not in CONNECTORS:
        raise KeyError(kind)
    return CONNECTORS[kind]
