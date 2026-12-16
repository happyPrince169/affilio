"""Per-Page autopilot settings (R1): limits, posting window and caption template rules.

The settings live on `social_accounts`. Everything defaults to OFF: a Page takes part in
autopilot only after an admin switches it on. This module holds the validation shared by the
API and, from R1.2, the planner; it never writes.
"""

from __future__ import annotations

from string import Formatter

DEFAULT_DAILY_POST_LIMIT = 3
MAX_DAILY_POST_LIMIT = 30  # Meta's documented cap: 30 API-published Reels per Page per 24 h
DEFAULT_WINDOW_START_HOUR = 8
DEFAULT_WINDOW_END_HOUR = 22
MAX_CAPTION_TEMPLATE_CHARS = 2_000
# A post carries at most five link comments (publishing.link_delivery.MAX_LINK_COMMENTS).
MAX_PRODUCTS_PER_POST = 5

# Placeholders a caption template may use. Filled from the product by the planner (R1.2).
CAPTION_PLACEHOLDERS: frozenset[str] = frozenset(
    {"product_name", "price", "category", "hashtags", "title"}
)


def template_placeholders(template: str) -> set[str]:
    """Names used in `{...}` fields. Raises ValueError for malformed braces."""
    names: set[str] = set()
    for _literal, field, spec, conversion in Formatter().parse(template):
        if field is None:
            continue
        if not field or spec or conversion or not field.isidentifier():
            msg = "Placeholders must look like {product_name}, without format options"
            raise ValueError(msg)
        names.add(field)
    return names


def validate_caption_template(template: str) -> str:
    unknown = template_placeholders(template) - CAPTION_PLACEHOLDERS
    if unknown:
        allowed = ", ".join(f"{{{name}}}" for name in sorted(CAPTION_PLACEHOLDERS))
        msg = f"Unknown placeholder {', '.join(sorted(unknown))}; allowed: {allowed}"
        raise ValueError(msg)
    return template


# R1.8: placeholders for videos posted without an affiliate link.
NO_LINK_PLACEHOLDERS: frozenset[str] = frozenset({"title"})


def validate_no_link_template(template: str) -> str:
    unknown = template_placeholders(template) - NO_LINK_PLACEHOLDERS
    if unknown:
        allowed = ", ".join(f"{{{name}}}" for name in sorted(NO_LINK_PLACEHOLDERS))
        msg = f"Unknown placeholder {', '.join(sorted(unknown))}; allowed: {allowed}"
        raise ValueError(msg)
    return template


def validate_window(start_hour: int, end_hour: int) -> None:
    if not 0 <= start_hour < end_hour <= 24:
        msg = "The posting window must start before it ends, within 0-24 h"
        raise ValueError(msg)
