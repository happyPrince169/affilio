# ADR 0029: An AI job names what it needs; which provider and model answer is a choice the server allows and an admin makes

Status: accepted (product owner, 2026-12-14: "start building AI1"). Decisions 1 to 3 are
implemented for one provider; 5 (counting every job) and the other providers are not yet.
Specification:
`docs/milestones/AI1-switchable-ai-providers.md`. Follows ADR 0008 (credentials stay on the
server), 0015 (a switch in Settings capped by the server), 0022 (the worker asks the server)
and 0026 (what AI costs is counted and shown).

## Context

AFFILIO asks a language model to do five things (captions, categories of sources, Vietnamese
scripts, sorting text on screen, proposing cuts), and PM1 adds a sixth. All go to one provider,
through four hand-written copies of the same call, with the model named in two settings.
Only the script's cost is counted.

The owner wants to change model and provider freely, for all of them.

## Decisions

1. **One layer talks to providers**, in `affilio/core` so that every module may use it. A job
   states what it needs: a system text, content with images, a schema for the answer, a size.
   It does not name a provider. A provider is an adapter behind the layer.
2. **The server says what may be used; an admin says what is used.** The server's settings
   list provider and model pairs with their prices, and hold the keys. An organization picks,
   per job, one of the pairs listed. A pair the server does not list cannot be picked; a key
   is never shown.
3. **Per job, not one switch for all.** The jobs differ in what a worse answer costs. A
   category from a list is corrected by a click; a script that breaks its rules is paid for
   again and delays a video.
4. **Switchable is not proven.** A job's prompts and checks were tuned on one model. The
   layer checks every answer against the job's schema whoever answered, because not every
   provider enforces one; a choice states whether it takes images, and a job that sends
   them is offered only those. Running a candidate beside the current model before a switch
   was specified and put off by the owner (2026-12-14); until then Settings says in words
   what moving the script risks.
5. **Every request is counted**, at the prices of the pair that answered, whichever job made
   it. Captions and categorising, uncounted today, are counted from then on.
6. **No silent fallback to another provider.** A failed request is retried on the same choice
   or fails. A different model is a different answer, and changing it is a person's act.
7. **The models on the PC are not part of this.** Speech recognition, the voice and the reader
   already sit behind interfaces with a name in settings; changing one means another image
   and a new measurement of GPU memory, not a choice in Settings.

## Consequences

- The first step changes nothing a user can see and removes four copies of one call. It is
  the step with the most risk to what works, so it is done alone.
- One more adapter (the request format OpenAI, Gemini, DeepSeek, Mistral, xAI and Qwen
  share), a key and a bill per provider used, and product and video data sent to each
  company whose models are chosen. Where that data is kept is shown beside the choice.
- Settings gains a page that says, per job, what does it and what it cost.
- PM1's product categorising needs no provider code of its own.
- A model withdrawn by its provider breaks only the jobs that chose it, and the default is one
  click away.

## Alternatives considered

- **A provider-neutral gateway or library in front of everything.** One more dependency that
  decides how each provider's features are reached; the two features these jobs rely on
  (an answer by schema, images in) are small enough to adapt directly, and the refusal
  handling differs by provider in ways a common layer hides badly.
- **One global choice.** Simpler to explain, and it moves the script whenever the caption
  model is changed to save money.
- **Model names in `.env` only, as now.** Changing one is a deployment, and nothing says what
  a change did to quality or cost.
- **Automatic fallback across providers.** Hides failures and makes two videos of one batch
  sound as if two writers wrote them.
