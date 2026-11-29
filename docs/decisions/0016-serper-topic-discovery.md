# ADR 0016 — Serper as a topic source for Studio

- **Status:** Accepted (2026-11-29, by the project owner)
- **Context:** Studio (R3) needs stories for many videos a night. Threads keyword search needs
  Meta App Review; Reddit needs a commercial agreement. The owner already pays for serper.dev, a
  Google search results API. AFFILIO's rule is "official APIs only"; Serper is a third party that
  resells Google results, not an official Google API.

## Decision

Serper may be used in Studio **only to discover topics**:

- Queries per channel from its configured keywords: news, "People also ask", related searches,
  autocomplete.
- Stored: query, result title, snippet, question, result URL (internal reference only).
- Not allowed: opening or downloading any result page, using images from image results, putting
  source names or links in videos or captions, using Serper for publishing or analytics.
- A topic is a seed; the script is an original story written by Claude, still checked for word
  overlap against the stored snippet (≤ 15 %) and reviewed by a person before publishing.
- The key is a `SecretStr` setting on the server; queries per night are capped.

## Consequences

- Studio has an automatic story source from R3.3, without waiting for Meta or Reddit.
- The exception is narrow and documented; `scripts`/code reviews must reject any page fetching.
- Replaceable by Google Custom Search JSON API behind the same `TopicSource` interface if the
  owner prefers an official source later.
