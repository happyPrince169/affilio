"""Douyin links for Reup (R1, first part): what was pasted, which videos it names, which of them
the workspace already has.

Nothing here downloads a video. Douyin serves video data only to its own web client, through
signed requests made by obfuscated anti-bot code; reproducing that would circumvent an access
control, so acquiring the file is left to a separate decision
(docs/milestones/R1-douyin-importer.md).
When a file is acquired, it enters through the ordinary source import (R0B) with the metadata
built here, and the existing uniqueness of (workspace, platform, video id) keeps it single.

Only share links (`v.douyin.com`) are fetched, and only to read their redirect: never a body, never
another host, never a private address.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import uuid
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from affilio.core.enums import SourceClass
from affilio.modules.identity import workspaces
from affilio.modules.identity.workspaces import Actor
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import StudioAsset

PLATFORM = "douyin"
MAX_LINKS = 100
MAX_HOPS = 5
TIMEOUT = httpx.Timeout(5.0, connect=3.0)
PARALLEL = 4
# Exact names only: a look-alike (douyin.com.example.net) or a sub-domain nobody checked is not
# Douyin.
VIDEO_HOSTS = frozenset(
    {
        "douyin.com",
        "www.douyin.com",
        "m.douyin.com",
        "iesdouyin.com",
        "www.iesdouyin.com",
        "m.iesdouyin.com",
    }
)
SHORT_HOSTS = frozenset({"v.douyin.com"})
OTHER_HOSTS = frozenset({"live.douyin.com"})  # never a single video
# Share text separates the link with Chinese punctuation or spaces, never inside it.
URL_IN_TEXT = re.compile(
    "https?://[^\\s<>\"'\uff0c\u3002\u3001\uff1b\uff01\uff1f\uff08\uff09()\u3010\u3011\u300c\u300d]+",
    re.IGNORECASE,
)
VIDEO_PATH = re.compile(r"^/(?:share/)?video/(\d{15,21})/?$")
NOTE_PATH = re.compile(r"^/(?:share/)?note/\d+/?$")
VIDEO_ID = re.compile(r"^\d{15,21}$")

State = Literal["new", "in_library", "repeated", "invalid", "unsupported", "unresolved"]
MESSAGES: dict[str, str] = {
    "in_library": "Already in this workspace",
    "repeated": "Listed more than once",
    "invalid": "Not a Douyin link",
    "unsupported": "Not a video (photo post, live stream, profile or expired share link)",
    "unresolved": "The share link could not be opened; try again later",
}


@dataclass(frozen=True, slots=True)
class Link:
    text: str
    state: State
    video_id: str | None = None

    @property
    def url(self) -> str | None:
        return canonical_url(self.video_id) if self.video_id else None

    @property
    def message(self) -> str | None:
        return MESSAGES.get(self.state)


class UnresolvedError(Exception):
    """Temporary: the share link did not answer as expected. Trying later may work."""


class UnsupportedError(Exception):
    """Definite: the link leads to something that is not a Douyin video."""


def canonical_url(video_id: str) -> str:
    return f"https://www.douyin.com/video/{video_id}"


def links_in(text: str, limit: int = MAX_LINKS) -> list[str]:
    """Links in pasted text (one or many, bare or inside share text), in order, trailing
    punctuation removed. Bare video ids count as links."""
    found: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if VIDEO_ID.match(line):
            found.append(line)
            continue
        found.extend(match.rstrip(".,;:!?") for match in URL_IN_TEXT.findall(line))
    return found[:limit]


def _parts(url: str):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return None
    if port not in (None, 80, 443):
        return None
    return parts, host


def video_id_of(url: str) -> str | None:
    """The video id a Douyin URL names without fetching anything. None when it names none;
    raises UnsupportedError for Douyin pages that are not videos."""
    if VIDEO_ID.match(url):
        return url
    parsed = _parts(url)
    if parsed is None:
        return None
    parts, host = parsed
    if host in OTHER_HOSTS:
        raise UnsupportedError(url)
    if host not in VIDEO_HOSTS:
        return None
    match = VIDEO_PATH.match(parts.path)
    if match:
        return match.group(1)
    # A video opened over another page: /user/…?modal_id=…, /discover?modal_id=…
    modal = parse_qs(parts.query).get("modal_id", [])
    if modal and VIDEO_ID.match(modal[0]):
        return modal[0]
    raise UnsupportedError(url)


def is_short(url: str) -> bool:
    parsed = _parts(url)
    return parsed is not None and parsed[1] in SHORT_HOSTS


def _public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(info[4][0]).is_global for info in infos)


class Resolver:
    """Follows a share link's redirects by hand, one hop at a time, until a video URL.

    Every hop must be https (the first may be http), on a Douyin host, on a public address,
    and within MAX_HOPS. Bodies are never read."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        is_public: Callable[[str], bool] = _public,
    ) -> None:
        self.client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
        self.is_public = is_public

    def resolve(self, url: str) -> str:
        current = url
        for hop in range(MAX_HOPS + 1):
            parsed = _parts(current)
            if parsed is None:
                raise UnsupportedError(current)
            parts, host = parsed
            if host in VIDEO_HOSTS:
                if video_id_of(current):
                    return current
                raise UnsupportedError(current)
            if host not in SHORT_HOSTS:
                raise UnsupportedError(current)  # live streams, other apps, anything else
            if hop and parts.scheme != "https":
                raise UnsupportedError(current)
            if hop == MAX_HOPS:
                break
            if not self.is_public(host):
                raise UnresolvedError(current)
            try:
                with self.client.stream(
                    "GET", current, headers={"User-Agent": "Mozilla/5.0"}
                ) as response:
                    location = response.headers.get("location")
                    status = response.status_code
            except httpx.HTTPError as exc:
                raise UnresolvedError(current) from exc
            if status not in (301, 302, 303, 307, 308) or not location:
                raise UnresolvedError(current)
            current = urljoin(current, location)
        raise UnresolvedError(url)


def read_links(text: str, resolver: Resolver) -> list[Link]:
    """Each pasted link once, with its video id or why it has none. Share links are resolved a
    few at a time."""
    raw = links_in(text)
    resolved: dict[str, Link] = {}

    def one(item: str) -> Link:
        try:
            video_id = video_id_of(item)
            if video_id is None and is_short(item):
                video_id = video_id_of(resolver.resolve(item))
        except UnsupportedError:
            return Link(item, "unsupported")
        except UnresolvedError:
            return Link(item, "unresolved")
        return Link(item, "new", video_id) if video_id else Link(item, "invalid")

    unique = list(dict.fromkeys(raw))
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        for item, link in zip(unique, pool.map(one, unique), strict=True):
            resolved[item] = link
    seen: set[str] = set()
    result: list[Link] = []
    for item in raw:
        link = resolved[item]
        if item in seen or (link.video_id and link.video_id in seen):
            link = Link(item, "repeated", link.video_id)
        seen.update({item, *([link.video_id] if link.video_id else [])})
        result.append(link)
    return result


def known_ids(session: Session, workspace_id: uuid.UUID, ids: Iterable[str]) -> set[str]:
    """Video ids this workspace already holds. Other workspaces are never consulted."""
    wanted = list(set(ids))
    if not wanted:
        return set()
    return set(
        session.scalars(
            select(StudioAsset.source_video_id).where(
                StudioAsset.workspace_id == workspace_id,
                StudioAsset.source_platform == PLATFORM,
                StudioAsset.source_video_id.in_(wanted),
            )
        )
    )


def check(
    session: Session, actor: Actor, workspace_id: uuid.UUID, text: str, resolver: Resolver
) -> list[Link]:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    links = read_links(text, resolver)
    have = known_ids(session, workspace.id, [x.video_id for x in links if x.video_id])
    return [
        Link(x.text, "in_library", x.video_id) if x.state == "new" and x.video_id in have else x
        for x in links
    ]


def import_item(link: Link, *, creator_name: str | None = None) -> s.ManifestItem:
    """The R0B import metadata for a video acquired from this link. Third party by default."""
    if link.video_id is None:
        raise ValueError("Only a link with a video id has import metadata")
    return s.ManifestItem(
        source_platform=PLATFORM,
        source_url=canonical_url(link.video_id),
        source_video_id=link.video_id,
        creator_name=creator_name,
        source_class=SourceClass.THIRD_PARTY,
    )
