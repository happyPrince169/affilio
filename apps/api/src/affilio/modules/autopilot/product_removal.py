"""Removing products a person added and does not want (owner, 2026-12-16).

A product is deleted for good only when nothing uses it. One that was bought, is named by a
production job, or has its link on a post that is not cancelled is kept, with the reason:
deleting it would take that history with it, or leave a post without its product. Such a
product can be archived instead. It lives here because the answer needs what procurement,
production and publishing know, which the products module cannot see.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from affilio.api.deps import Identity
from affilio.modules.autopilot.schemas import ProductKept, ProductRemoval
from affilio.modules.procurement import service as procurement_service
from affilio.modules.production import service as production_service
from affilio.modules.products import service as products_service
from affilio.modules.publishing import service as publishing_service

# In the order they are said; the first that applies is the reason given.
REASONS = ("on_posts", "purchased", "in_production")


def remove(
    session: Session, organization_id: uuid.UUID, product_ids: list[uuid.UUID], identity: Identity
) -> ProductRemoval:
    ids = sorted(set(product_ids), key=str)
    known = {p.id: p for p in products_service.products_by_ids(session, organization_id, ids)}
    wanted = [i for i in ids if i in known]
    used = {
        "on_posts": publishing_service.products_on_posts(session, organization_id, wanted),
        "purchased": procurement_service.products_with_purchases(session, organization_id, wanted),
        "in_production": production_service.products_in_jobs(session, organization_id, wanted),
    }
    kept = []
    free = []
    for product_id in wanted:
        reason = next((name for name in REASONS if product_id in used[name]), None)
        if reason is None:
            free.append(product_id)
        else:
            kept.append(
                ProductKept(product_id=product_id, name=known[product_id].name, reason=reason)
            )
    deleted = products_service.delete_products(session, organization_id, free, identity=identity)
    return ProductRemoval(
        deleted=[p.id for p in deleted], kept=kept, not_found=[i for i in ids if i not in known]
    )
