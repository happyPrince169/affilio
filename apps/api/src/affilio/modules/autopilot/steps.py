"""The next step of each product in the workflow (R2.1).

Product → sample (when needed) → video → approved video → published. One label per product,
computed from what already exists; nothing is stored.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from affilio.modules.autopilot.schemas import ProductStep, ProductStepList
from affilio.modules.media import service as media_service
from affilio.modules.procurement import service as procurement_service
from affilio.modules.products import service as products_service
from affilio.modules.publishing import service as publishing_service

# In workflow order. `needs_link` blocks everything: autopilot never plans a product without it.
STEPS = (
    "needs_link",
    "needs_video",
    "waiting_sample",
    "video_not_approved",
    "ready",
    "published",
)


def product_steps(session: Session, organization_id: uuid.UUID) -> ProductStepList:
    products = products_service.active_products(session, organization_id)
    videos = products_service.media_by_product(session, organization_id)
    approved = {a.id for a in media_service.list_approved_finals(session, organization_id)}
    waiting = procurement_service.products_waiting_for_samples(session, organization_id)
    published = publishing_service.published_counts_by_media(session, organization_id)
    items: list[ProductStep] = []
    for product in products:
        linked = videos.get(product.id, [])
        ready = [v for v in linked if v in approved]
        posts = sum(published.get(v, 0) for v in linked)
        items.append(
            ProductStep(
                product_id=product.id,
                step=_step(
                    bool(product.affiliate_url), linked, ready, posts, product.id in waiting
                ),
                videos=len(linked),
                approved_videos=len(ready),
                published_posts=posts,
            )
        )
    return ProductStepList(items=items)


def _step(has_link: bool, linked: list, ready: list, posts: int, waiting: bool) -> str:
    if not has_link:
        return "needs_link"
    if posts:
        return "published"
    if ready:
        return "ready"
    if linked:
        return "video_not_approved"
    if waiting:
        return "waiting_sample"
    return "needs_video"
