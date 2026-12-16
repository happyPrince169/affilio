"""Product catalog tables: products, product_status_events, product_media_links, imports,
ingest batches.

- Estimated commission fields are operator estimates. Actual earned commission arrives with the
  analytics module (M4) in separate tables and is never written here.
- Shopee product identifiers are not assumed stable or present: `platform_product_id` is
  nullable and uniqueness is enforced only when it is known (partial unique index), alongside a
  normalized product URL.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from affilio.core.enums import (
    CategoryAiState,
    CategoryOrigin,
    ImportStatus,
    IngestBatchStatus,
    IngestItemStatus,
    Platform,
    ProductSource,
    ProductStatus,
)
from affilio.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin
from affilio.db.types import str_enum
from affilio.modules.media.models import MediaAsset
from affilio.modules.taxonomy import service as taxonomy_service
from affilio.modules.taxonomy.models import ContentCategory


class Product(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        Index("ix_products_organization_id_status", "organization_id", "status"),
        Index("ix_products_organization_id_created_at", "organization_id", "created_at"),
        Index(
            "uq_products_org_platform_product_id",
            "organization_id",
            "platform",
            "platform_product_id",
            unique=True,
            postgresql_where=text("platform_product_id IS NOT NULL"),
        ),
        Index(
            "uq_products_org_product_url_normalized",
            "organization_id",
            "product_url_normalized",
            unique=True,
            postgresql_where=text("product_url_normalized IS NOT NULL"),
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    platform: Mapped[Platform] = mapped_column(
        str_enum(Platform, "platform"), nullable=False, default=Platform.SHOPEE
    )
    product_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    # Lower-cased scheme/host, no fragment, no trailing slash: duplicate detection key.
    product_url_normalized: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    affiliate_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    platform_product_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    seller_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # The product's place in the organization's product categories (owner, 2026-12-16): what
    # a Page's "product categories" are matched against. Chosen by a person or by AI; ingest
    # never writes it. The free text above stays as it arrived.
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("content_categories.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    category_origin: Mapped[CategoryOrigin | None] = mapped_column(
        str_enum(CategoryOrigin, "category_origin"), nullable=True
    )
    category_ai_state: Mapped[CategoryAiState | None] = mapped_column(
        str_enum(CategoryAiState, "category_ai_state"), nullable=True
    )
    images: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    observed_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Fraction, e.g. 0.0500 == 5 %. Estimates only; actual commission lives in analytics (M4).
    estimated_commission_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    estimated_commission_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    status: Mapped[ProductStatus] = mapped_column(
        str_enum(ProductStatus, "product_status"),
        nullable=False,
        default=ProductStatus.DISCOVERED,
    )
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    research_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Provenance: manual entry or a MeoScout CSV import (with the row's own identifier).
    source: Mapped[ProductSource] = mapped_column(
        str_enum(ProductSource, "product_source"),
        nullable=False,
        default=ProductSource.MANUAL,
        server_default=text("'manual'"),
    )
    source_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("product_imports.id", ondelete="SET NULL"), nullable=True
    )
    # The MeoScout ingest batch that created the product (M3.2-B.2 P1); updates do not move it.
    ingest_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_ingest_batches.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Field ownership for MeoScout ingest (M3.2-B.2 P1.1, ADR 0014): the values ingest itself
    # last wrote, keyed by field. Ingest may refresh a field only while the stored value is
    # still the one recorded here; once anyone else changes it, AFFILIO owns it. NULL for
    # products ingest never wrote to. Internal; never returned by the API.
    ingest_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    category_ref: Mapped[ContentCategory | None] = relationship(lazy="selectin")
    status_events: Mapped[list[ProductStatusEvent]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="ProductStatusEvent.created_at.desc()",
    )
    media_links: Mapped[list[ProductMediaLink]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Product name={self.name!r} status={self.status}>"


class ProductStatusEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Audit trail for manual status transitions."""

    __tablename__ = "product_status_events"
    __table_args__ = (
        Index("ix_product_status_events_product_id_created_at", "product_id", "created_at"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[ProductStatus | None] = mapped_column(
        str_enum(ProductStatus, "product_status_from"), nullable=True
    )
    to_status: Mapped[ProductStatus] = mapped_column(
        str_enum(ProductStatus, "product_status_to"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Free-text actor until authentication exists (e.g. "api", "cli"); becomes a user id in M3.
    actor: Mapped[str] = mapped_column(String(255), nullable=False, default="api")
    confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Clock time at insert, not the transaction start (`now()` in PostgreSQL), so several
    # transitions written in one transaction keep their order in the history.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    product: Mapped[Product] = relationship(back_populates="status_events")


class ProductMediaLink(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Many-to-many between products and media assets; at most one primary product per asset."""

    __tablename__ = "product_media_links"
    __table_args__ = (
        UniqueConstraint("product_id", "media_asset_id"),
        Index("ix_product_media_links_media_asset_id", "media_asset_id"),
        Index("ix_product_media_links_organization_id", "organization_id"),
        Index(
            "uq_product_media_links_primary_per_asset",
            "media_asset_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    media_asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="CASCADE"), nullable=False
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    product: Mapped[Product] = relationship(back_populates="media_links")
    media_asset: Mapped[MediaAsset] = relationship()

    def extra(self) -> dict[str, Any]:  # pragma: no cover - debugging aid
        return {"product_id": str(self.product_id), "asset": str(self.media_asset_id)}


class ProductImport(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One MeoScout CSV import run. The file hash makes re-imports idempotent."""

    __tablename__ = "product_imports"
    __table_args__ = (
        Index("ix_product_imports_organization_id_created_at", "organization_id", "created_at"),
        Index("ix_product_imports_organization_id_file_sha256", "organization_id", "file_sha256"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[ProductSource] = mapped_column(
        str_enum(ProductSource, "product_import_source"), nullable=False
    )
    status: Mapped[ImportStatus] = mapped_column(
        str_enum(ImportStatus, "product_import_status"), nullable=False
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    mapping: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    on_duplicate: Mapped[str] = mapped_column(String(16), nullable=False, default="skip")
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    duplicate_of_import_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("product_imports.id", ondelete="SET NULL"), nullable=True
    )
    actor: Mapped[str] = mapped_column(String(255), nullable=False, default="api")


class ProductIngestBatch(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One `POST /products/ingest` call from an integration (M3.2-B.2 P1, ADR 0013).

    `(organization_id, batch_id)` is unique: a replay of a known batch returns the stored
    results and writes nothing; a different payload under a known batch id is refused. The
    items below are the stored per-candidate results.
    """

    __tablename__ = "product_ingest_batches"
    __table_args__ = (
        UniqueConstraint("organization_id", "batch_id", name="uq_product_ingest_batches_org_batch"),
        Index(
            "ix_product_ingest_batches_organization_id_created_at",
            "organization_id",
            "created_at",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[str] = mapped_column(String(128), nullable=False)
    contract: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_version: Mapped[str] = mapped_column(String(16), nullable=False)
    # SHA-256 over the canonical items + on_conflict: detects a reused batch id.
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    on_conflict: Mapped[str] = mapped_column(String(16), nullable=False, default="keep")
    status: Mapped[IngestBatchStatus] = mapped_column(
        str_enum(IngestBatchStatus, "product_ingest_batch_status"), nullable=False
    )
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unchanged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conflict_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Which credential delivered the batch (NULL for a signed-in editor or a deleted key).
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("integration_api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor: Mapped[str] = mapped_column(String(255), nullable=False, default="api")
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Redacted error text for `failed` batches (processing raised; nothing was written).
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    items: Mapped[list[ProductIngestItem]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="ProductIngestItem.position",
    )


class ProductIngestItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Stored result for one candidate of an ingest batch (what the client was told)."""

    __tablename__ = "product_ingest_items"
    __table_args__ = (
        UniqueConstraint(
            "ingest_batch_id", "client_ref", name="uq_product_ingest_items_batch_client_ref"
        ),
        Index("ix_product_ingest_items_product_id", "product_id"),
    )

    ingest_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_ingest_batches.id", ondelete="CASCADE"),
        nullable=False,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    client_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[IngestItemStatus] = mapped_column(
        str_enum(IngestItemStatus, "product_ingest_item_status"), nullable=False
    )
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    changed_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # [{"field": "affiliate_url", "code": "affiliate_url_differs", "resolution": "kept"}, …]
    conflicts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # Fields kept because AFFILIO owns the stored value (ADR 0014); reported, not a conflict.
    preserved_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # MeoScout's research evidence, kept verbatim (bounded) and never merged into the product.
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    batch: Mapped[ProductIngestBatch] = relationship(back_populates="items")


taxonomy_service.register_reference("products", "category_id")
