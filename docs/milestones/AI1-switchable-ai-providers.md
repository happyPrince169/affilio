# AI1: Every AI job in AFFILIO can change its provider and model

Status: **steps 1 to 3 built** (2026-12-14, local; not deployed). Steps 4 and 5 are not
started. Asked for by the product owner ("for all the AI jobs in AFFILIO") while PM1 was
specified. Decision: ADR 0029. The owner's answers are under "Decided"; the providers were
looked up in their own documentation (see "Providers considered").

## Built so far

| Step | What | State |
|---|---|---|
| 1 | `affilio/core/llm.py`: one request, one answer, one kind of error; the four hand-written calls use it | Built. No existing test was edited |
| 2 | The server's choices: the two models in settings plus `AI_CHOICES` (`provider:model@in/out`, `!text` for no images), with prices; a malformed list stops the start | Built |
| 3 | `ai_job_choices` (migration 0043), `GET /ai/jobs`, `PUT /ai/jobs/{job}`, Settings → AI models | Built for `caption`, `source_category`, `cut` |
| 4 | `ai_calls`: every request counted | Not started |
| 5 | The adapter for OpenAI, Gemini and DeepSeek | Not started |

**The script and the text-on-screen job are shown but cannot be changed yet.** The Studio PC
asks the server for them and then estimates and records their cost at the prices in its own
settings, and names the model from its own settings in the record and in the cache key. A
choice made on the server would be answered by one model and counted at another's prices.
Before they can move, the server's answer has to carry the model and the cost, and the
PC's estimate has to ask the server for the prices. That is a change on both sides of the
worker exchange and its own piece of work; it is also the job the owner agreed should move
last.

Differences from the text below, decided while building:

- The choice per job and its API live in a small module `ai`, right after `identity`, so
  every module that asks a model may read the choice. `core` cannot own a table.
- `product_category` is not in the list of jobs yet: PM1 adds it with the job itself.
- The cost of a job this month is not on its line: nothing counts captions and categories
  until step 4.
- Content keeps the shape the jobs already build (text and base64 image blocks); the adapter
  of another provider translates it. No prompt and no check was touched.
- A cut is now counted at the prices of the model chosen for it.

## Goal

For each thing AFFILIO asks a language model to do, an admin can choose which provider and
which model does it, from what the server allows, without a deployment; what each choice
costs is recorded; and a job is not moved to a model that does it worse without someone
seeing that first.

## What exists today (read in the repository, 2026-12-15)

Five jobs ask a language model, in four files, each building its own client:

| Job | Where | Model setting | Sends | Checks the answer | Cost recorded |
|---|---|---|---|---|---|
| Caption of a planned post | `modules/autopilot/captions.py:193-212` | `AI_CAPTION_MODEL` (`claude-opus-5-5`) | product, title, a thumbnail | yes | no |
| Category of a Reup source | `modules/studio/categorize.py:123-147` | the caption model | title, page text, a thumbnail | answer must be in the list | no |
| Vietnamese script | `modules/studio/providers.py:494-515` | `STUDIO_SCRIPT_MODEL` (`claude-sonnet-5-5`) | numbered phrases, budgets, frames | `check_script` (count, length, no Chinese, shorter when asked) | yes, `studio_provider_calls` |
| What each text on screen is | `modules/studio/providers.py:550-559` | the script model | places, frames | `check_look` | yes |
| Where to cut a long version | `modules/studio/cut_plans.py:164-185` | the script model | numbered lines with times | parts made whole whatever is answered | yes |

- One provider (`anthropic>=2.14.0` in `apps/api/pyproject.toml`), one key
  (`ANTHROPIC_API_KEY`). Every call asks for a JSON answer by schema and uses that provider's
  own refusal fallback (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`).
- The same call is written out four times. `categorize.py` says why: `studio` comes before
  `autopilot` in the module order, so it could not import the caption writer's.
- Prices exist for the script model only
  (`STUDIO_SCRIPT_INPUT_MICRO_USD_PER_TOKEN`, `…_OUTPUT_…`). Captions and categorising cost
  money that nothing in AFFILIO counts; Settings → AI costs shows localization only.
- A worker on the PC never calls a provider: it asks the server (ADR 0022).
- Three more "models" run on the PC and are not language models behind an API: speech
  recognition (`STUDIO_TRANSCRIBER=whisper-local`), the Vietnamese voice
  (`STUDIO_SPEAKER=vieneu-local`) and the reader of text on screen (RapidOCR). Each already
  sits behind an interface with a name in settings.
- PM1 adds a sixth job, the category of a product, and uses it for the product category of
  an approved final too (same job, same choice).

## Scope

In this order. Each step leaves everything working.

1. **One place that talks to providers.** `affilio/core/llm.py` (cross-cutting, so every module
   may use it): a request is a system text, content (text and images), a JSON schema, a size
   and an effort; an answer is the JSON, the tokens in and out, and who answered. Errors are
   one kind with a code and "retry or not". The four hand-written calls become one adapter
   for the provider in use. Nothing changes for anyone: same model, same prompts, same checks,
   the existing tests stay green without being edited.
2. **Choices and prices are the server's.** `AI_CHOICES`: the provider:model pairs the server
   has a key for, each with its input and output price. A provider without a key is not a
   choice. Today's models are the defaults.
3. **Which choice does which job is the organization's.** One row per job
   (`caption`, `source_category`, `product_category`, `script`, `screen_text`, `cut`); empty
   means the server's default for that job. Settings → AI models: one line per job with what
   it does, what it uses now, what it cost this month, and a select of the choices. Admins
   only; every change audited.
4. **Every request is counted.** `ai_calls`: job, provider, model, tokens, cost at that
   choice's prices, and what it was for. Captions and categorising are counted from this step
   on; Settings → AI costs shows all jobs, by job and by provider.
5. **Other providers.** One adapter for the "OpenAI format" of requests, which OpenAI, Google
   Gemini, DeepSeek, Mistral, xAI and Qwen all offer, with an address and a short list of
   abilities per provider (see "Providers considered"). First: OpenAI, Gemini and DeepSeek,
   each admitted only after the contract tests pass against it. The others are an entry in
   settings and a run of the same tests, when wanted.

Not in the first delivery (owner, 2026-12-14): **"Try another model"**, running a candidate on
recent real inputs beside the current model before switching. Until it exists, a switch is
judged by what the job's own checks and the cost page show afterwards, and the default is one
click away.

## How each job is moved

A job is switchable when step 3 is done. It is not thereby proven on another model: the
prompts and checks were tuned on one. So:

| Job | Risk of moving | Why |
|---|---|---|
| Category of a product, of a source | Low | One answer from a list; a wrong one is visible and corrected |
| Where to cut | Low | The parts are made whole whatever is answered, and a person confirms |
| Caption | Medium | A matter of voice; the checks cannot judge it |
| What a text on screen is | Medium | Decides what is blurred |
| Vietnamese script | **High** | One line per phrase within a budget, no claim added, shorter on demand; a weaker model fails `check_script` often, and every failure is paid for and delays the video |

Without "Try another model" in the first delivery, the script's line in Settings says this
in words before a change is saved: a model that fails the checks is paid for again and
delays videos. The first move of the script is best made on one short video, watched.

## Providers considered (looked up 2026-12-14)

What AFFILIO's jobs need from a provider: an answer that follows a JSON schema; images in
(captions, both categorisers, the script and the screen-text job send them; the cut job does
not); Chinese read and Vietnamese written; a price per token; and a known place where the
data goes.

Read on each provider's own pages on the date above. Prices are USD per million tokens, in /
out, standard rate. "Not found" means the page did not say, not that the answer is no.

| Provider | Answer by schema | Images in | Prices seen | Where data goes, notes |
|---|---|---|---|---|
| Anthropic (in use) | yes, in use | yes, in use | in the server's settings | Has its own refusal fallback, used today |
| OpenAI | yes, `json_schema` strict | not stated on the pages read | 6.3-astra 8 / 40; 6.2-sol 2 / 10; 6.1-terra 1 / 5; 6-luna 0.10 / 0.50 | Batch about half price |
| Google Gemini | yes, "a subset of JSON Schema" | yes on the OpenAI-format address | 3.1 Pro 2 / 12; 3.8 Flash 0.75 / 3.75 until 2026-12-31, then 1.50 / 7.50; 3.1 Flash-Lite 0.25 / 1.50 | Free tier exists and **its data is used to improve Google's products; paid is not**. AFFILIO must use a paid key |
| DeepSeek | **`json_object` only**: valid JSON, no schema enforced; the page warns of answers that are blank | `deepseek-flash` yes, `deepseek-v4-pro` no | flash 0.30 / 1.20 at peak, half off-peak; v4-pro 1.32 / 3.96 at peak | **Stored and processed in China** (its privacy policy). Policy lists training as a use, with an opt-out; nothing specific to the API found |
| Mistral | yes, all models but one | yes | Large 4 0.70 / 2.10; Small 4 0.15 / 0.60 | European company |
| xAI | yes | yes, models not named on the page | grok-4.7 2 / 6; grok-4.3 1.25 / 2.50 | |
| Alibaba Qwen | yes on some models; **not together with images** (from a summary of the page) | yes | not on the pages read | Singapore address exists; needs a workspace |
| OpenRouter (a reseller of all of these) | passes it through; "support is determined per endpoint", some only treat it as a hint | depends on the model | adds its margin | One more company sees every request; ADR 0029 already declines a gateway |

Not verified here, to verify while building: any model's quality on AFFILIO's Vietnamese
scripts; OpenAI's image limits and whether its schema mode accepts images in the same
request; whether Gemini's OpenAI-format address enforces a schema or only its own format
does; whether DeepSeek's API inputs are used for training.

What the survey changes in the design:

- **The layer checks every answer against the schema itself**, whoever answered. Where a
  provider enforces the schema the check never fails; where it does not (DeepSeek, some
  resold endpoints) the check is what makes the answer safe to use. A blank or malformed
  answer is a failed request, retried on the same choice.
- **Each choice states what it can do**: `images` yes or no, `schema` enforced or only
  checked. A job that sends images is offered only choices that take them. The cut job, which
  sends text alone, may use any.
- **One adapter serves six providers.** They share a request format, so a provider is an
  address, a key and its abilities, not new code. Anthropic keeps its own adapter because of
  its refusal fallback.
- **Prices that change by the hour or by date** (DeepSeek's peak hours, Gemini's price from
  January) are counted at the higher figure, so AFFILIO's count never understates.
- **Where the data goes is shown beside the choice**, in words, in Settings. Choosing
  DeepSeek sends product names, images and video frames to servers in China; that is the
  owner's call, made knowingly.

A first reading of fit, to be confirmed by use and not a promise of quality:

| Job | Cheapest sensible candidates | Remark |
|---|---|---|
| Category of a product, of a source | Gemini Flash-Lite, OpenAI luna, Mistral Small | Short answer from a list; the smallest models suit |
| Where to cut | the same, or DeepSeek flash | Text only |
| Caption | middle models (Gemini Flash, OpenAI terra) | Voice matters; judge by reading |
| What a text on screen is | models with images and an enforced schema | Decides what is blurred |
| Vietnamese script | stays where it is until tried on a watched video | The costly one to get wrong |

## Data model (one migration, with downgrade)

```
ai_job_choices   organization_id, job (caption|source_category|product_category|script|
                 screen_text|cut), choice VARCHAR(128) (provider:model), UNIQUE (organization_id, job),
                 changed_by_user_id -> users (SET NULL), changed_at
ai_calls         organization_id, job, provider, model, status (succeeded|failed),
                 input_tokens, output_tokens, cost_micro_usd, entity_type, entity_id, error,
                 created_at
```

- `studio_provider_calls` stays: the PC's worker writes it (transcription and voice are
  recorded there too) and it is what a localization's cost is summed from. The script's and
  the cut's requests are written there as now, with the provider and model that answered.
- Enum-like columns are VARCHAR + CHECK. No key, no address and no price is in the database:
  those are the server's settings.

## API

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/ai/jobs` | admin | Each job: what it does, the choice in use, the choices allowed, cost this month |
| PUT | `/ai/jobs/{job}` | admin | `{choice}`; refused if the server does not list it |
| GET | `/studio/costs` | admin | gains every job, by job and by provider |

## Rights

- Keys are in the server's settings only (`SecretStr`), never returned by any endpoint, never
  given to a worker or an integration key. The PC's worker keeps asking the server.
- Choosing is for admins.
- The Studio worker's database account gets nothing on `ai_job_choices` or `ai_calls`.

## Tests

- Step 1 changes no behaviour: the suite passes with no test edited.
- One contract test file run against every adapter with stand-in transports: a JSON answer
  by schema, an image in, tokens out, a refusal, a timeout, a malformed answer, a rate limit.
- A job with no choice uses the server's default; a choice the server stops listing falls
  back to the default and says so on the job's line.
- A change of choice is audited and takes effect on the next request, not on one in flight.
- Each request is in `ai_calls` with the cost at the prices of the choice that answered.
- An answer that does not follow the schema is a failed request on every adapter, including
  one whose provider does not enforce it; a blank answer likewise.
- A job that sends images is not offered a choice without `images`, and the API refuses one.
- No endpoint returns a key; the restricted worker account is refused on both tables.
- Migration up, down, up; models and migration agree.

## To verify while building (not assumed)

- The points listed as not verified under "Providers considered".
- What stands in for the first provider's refusal fallback on another: a refusal there is an
  answer like any other and must be told apart.
- Whether every model offered accepts the frames the script sends (up to four, about 2 MB each).

## Excluded

- The three models on the PC (speech recognition, the voice, the reader). Changing one means
  another image on the PC and a new measurement of GPU memory, not a choice in Settings.
- Falling back to another provider when one fails. A different model gives a different
  answer; that is a decision per job, not a retry.
- Rewriting prompts for another model. A prompt changed for one model is a change for all,
  with its own test.
- "Try another model" (later, see Scope).
- A reseller in front of the providers (OpenRouter and the like).
- Gemini's free tier: its data is used to improve Google's products.

## Risks

- **A cheaper model that fails the checks costs more**, in retries and in videos that end as
  "needs attention". The cost page by job is where it shows.
- **More parties see the data**: product names and images, video frames, scripts. Each
  provider added is one more.
- **Two bills.** AFFILIO's figures are its own count at list prices, as now.
- **A model is withdrawn.** A choice that stops working fails its job; the job's line says so
  and the default is one click away.
- Step 1 touches four working files. It is done first and alone so that any difference shows
  before anything else is added.

## Decided (owner, 2026-12-14)

1. One choice per job, as specified.
2. "Try another model" is not needed in the first delivery.
3. Every usable provider is to be considered, Gemini and DeepSeek among them: surveyed above.
4. Costs by job are for admins only.
5. DeepSeek is offered for the cut job only (text of a video that will be public anyway), and
   is not a choice for jobs that send product data, until the owner says otherwise.
6. Order of work, left to the builder: AI1 steps 1 to 3 (the shared layer, the server's
   choices, the choice per job), then PM1, then AI1 steps 4 and 5 (counting every job, the
   other providers). PM1's categorising needs the first three and nothing needs the last two.

## Open questions

None.
