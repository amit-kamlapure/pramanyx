# Trial: Hindsight as the coworker's memory (audit R10b, 2026-12-09/10)

[Hindsight](https://github.com/hindsightai/hindsight) (MIT) is an agent-memory server: retain, recall and reflect,
background "observations", and standing "mental models", on Postgres with pgvector. The trial asked whether it should
replace the coworker's memory of each person. The scope was personal memory only, never the governed answer path.
It ran on the scratch copy (API :8010, web :3010, coworker :3093), never on the live install.

**Outcome:** the platform side is built and tested. Hindsight itself could not be installed on this machine within
the time box (the network gave 40–120 KB/s; see "What was downloaded"). The five measurements were therefore taken for
the platform's own memory only. Hindsight's side is reported from its source code, marked as such, and its live
numbers are **not taken**. The owner decides.

## What was built (it stays, off by default)

- **One door, two backends** (`pramanyx/memory/person.py`). `LedgerMemory` is the platform's own memory: the person's
  rows in the ambiguity ledger, as before, and the default. `HindsightMemory` keeps one bank per person
  (`pramanyx-<person>`; `pramanyx-<org>-<person>` outside the install's own organisation). Each remembered sentence is
  one document. Each bank has a "preferences" mental model that Hindsight refreshes in the background after
  consolidation.
  - Every call to the service goes through one seam (`_send`), using the platform's own HTTP client. The
    `hindsight-client` package is not used.
- **An organisation setting, not a flag** (`coworker_memory_hindsight` in `orgsettings/allows.py`, plus `hindsight_url`,
  default `http://127.0.0.1:8888`). It is off by default and an admin's choice.
  - Settings ▸ Organization ▸ What Pramanyx may do: "Keep what each person asks the coworker to remember in
    Hindsight (a trial)". The hint names the service URL and says the remembered words go to it and to its model.
  - When on, Hindsight REPLACES the ledger for memories (one store per concept). The ledger's memory rows are neither
    written nor read, and `/me/memories` says how many it left unread (`not_read`).
  - Nothing is mirrored on switch-on: a person starts with an empty bank, and the setting's hint says so.
- **The same doors either way.**
  - `GET/POST /me/memories` say `kept_by`. `GET` gains `about`: Hindsight's ranked recall, or every memory when the
    platform keeps them (it has no ranked recall). The coworker's `my_memories` tool passes `about`.
  - `DELETE /me/memories/{id}` and Withdraw erase the memory in the bank, and say so: Hindsight keeps no withdrawn or
    replaced state, so supersede-don't-delete cannot hold there. The Memory page's dialog and toast say "erased from
    Hindsight".
  - Forget everything deletes the person's bank and reads it again to check it is empty. It does this whenever the
    organisation has ever turned the setting on, so a person who forgets after an admin turned it off is forgotten
    there too.
  - A replace deletes the old document before the platform says it is done.
- **Preferences in each question without a model call.** `grounding.person_memory` reads the backend's
  `preferences()`. For Hindsight that is a GET of the mental model, a database read. Until the model's first refresh
  has run, the remembered sentences themselves are read, and the block says which source it used.
- **A service that does not answer is said, never shown as no memories.**
  - Doors answer 503: "Your memories could not be read: the memory service at … did not answer".
  - The question's context says the preferences were not read.
  - Proven in the UI: with the setting on and no service, Memory ▸ Yours showed exactly that sentence with Retry.
- **Connection removal:** memories are not tied to a connection (`connection_id = ""`). A memory is read on every
  connection, so removing a connection has no memory to take. This was checked in `remember_for`.
- **Governed stores never reach the backend.** `tests/unit/test_person_memory_backends.py` seeds a shared ledger
  reading, a reviewer's correction and a person's meaning, each with a unique word. It then uses every memory door
  with the service on, and asserts that none of those words reached the service. A structural test pins the backend's
  importers to the memory doors and the question's context. Both were mutation-checked: mirroring the person's ledger
  rows into the bank fails both.

## What was downloaded

| What | From | Size | Kept |
|---|---|---|---|
| `hindsight_api_slim-1.3.1-py3-none-any.whl`, `hindsight_client-1.3.1-py3-none-any.whl` (read, not installed) | files.pythonhosted.org | 2.68 MB, 0.55 MB | `~/pramanyx-scratch-1208/hindsight/src-read/` |
| `uv pip install hindsight-api==1.3.1 hindsight-client==1.3.1` into its own venv | pypi.org | resolution finished (150+ packages). Two runs reached the wheel downloads, which come from files.pythonhosted.org. The second, given a 30-minute time box (2026-12-09 23:57 to 2026-12-10 00:27), finished 3 of the 27 large wheels (`uvloop`, `google-genai`, `beartype`) at 25–45 KB/s and was stopped there. The large wheels alone total ≈500 MB, including `claude-agent-sdk` 169 MB, `mlx-metal` 77 MB, torch and transformers. Nothing was installed. | venv `~/pramanyx-scratch-1208/hindsight/.venv` (empty); uv's own cache |
| Docker `images.hindsight.ai/hindsight`, arm64 manifest `sha256:c67d67700737c391d69e8f99a3a68f6937694bb2bb83f821a63cff7aeb0862fa` | images.hindsight.ai | 1.99 GB compressed, 20 layers. 16 small layers (≈117 MB) were done when the pull was stopped; the 666 MB and 1,162 MB layers were not. | no image was created; the pull was stopped (about 1.8 GB left at ~80 KB/s) |

Rates measured: about 40 KB/s from pypi.org's index, and 40–120 KB/s on the wheel and image downloads. At those rates
the remaining downloads were hours away.

## The five measurements

Model: the scratch install's free fallback (nvidia/nemotron-3-ultra-550b-a55b) for every role. Driven through the UI
(coworker reached by the web app's nine dots ▸ Coworker), with tokens read from the platform's model-call record over
each window.

| | Platform's own memory (setting off) | Hindsight (setting on) |
|---|---|---|
| **1. Preference applied in a new conversation** | **No.** "Remember this: always show revenue in EUR with no decimals" → Allow once → "Done — I'll show revenue in EUR with no decimals from now on." In a new conversation, "What was total revenue last month?" answered "Revenue from 2026-11-01 to 2026-12-01 was $468,783.39": dollars, with cents. The memory is in that question's context (Memory ▸ Yours said "read into each of your questions"). The figure comes from the governed Revenue metric and is formatted by the platform, and there is no exchange rate in theLook to show EUR honestly. So this test cannot pass by changing the store. | **Not taken** (no service). It would read the same block into the same question, so the same result is expected. |
| **2. Tokens and seconds per remembered item** | The coworker turn: 8 min 29 s on the fallback, 6 model calls, **80,859 tokens** (2 calls retried). The store write itself: 0 model calls, milliseconds. Nearly all the cost is the coworker's turn (its prompt), not the store. | **Not taken.** From the source: each retain makes ≥1 extraction call, then a consolidation call (up to 8 facts per call), then a preferences refresh, which is a reflect run of up to 10 model calls. That is all on top of the same ~80K-token coworker turn. |
| **3. Forget everything** | Memory ▸ Yours ▸ Forget everything: the dialog said "This ERASES 1 memory and 1 meaning of yours … cannot be undone"; after it, "Forgotten — nothing of yours is remembered", "0 memories", and `GET /me/memories` was empty. It was not re-asked in a new conversation: the preference had never been applied. | **Not taken** live. In tests the bank is deleted and read again (404, `left: 0`), including after the setting is turned off. |
| **4. Recall on 20 seeded memories, one replaced** | Seeded through the platform's own remember route (not the coworker: on the fallback that would have been about 20 × 8 min). 19 memories plus "Show revenue in USD" replacing "Show revenue in EUR". 0 model calls, < 0.1 s in total. The platform has no ranked recall: all 19 live memories are read into every question (recall 19/19, precision 1/19 per probe; `about` hit@1 1/19, hit@3 3/19, which is just newest-first). **The replaced EUR never came back:** it is superseded and kept as history. | **Not taken.** Recall itself needs no model call (local embeddings `BAAI/bge-small-en-v1.5` and reranker `hindsight-ai/hs-rerank-1`, both from Hugging Face at first start). A replaced value is erased by our backend (document delete). The mental model still names the old value until its next refresh. |
| **5. Running cost** | Nothing extra: the ledger is a SQLite table in the API's state home. | **Not measured** (never started). From the package: ≈500 MB+ of wheels (torch, transformers, mlx, three model SDKs), or a 1.99 GB image. Its own Postgres with pgvector (pg0 fetches a Postgres binary on first start), plus two model downloads. The API listens on 0.0.0.0 unless `HINDSIGHT_API_HOST` is set. Its provider list includes ones that read a person's local ChatGPT/Codex login, so the provider must be pinned (the start script pins `openai` at the model door). |

Model calls spent: 11 on the fallback (6 for the remember turn, 5 for the revenue question), within the ~20 budget.

## Recommendation

**Borrow two ideas natively, and do not adopt Hindsight now.** The measurements point away from the premise. The
~60–80K tokens per remembered sentence is the coworker's turn, not the store. The store write costs nothing, and
Hindsight would add model calls per item: extraction, consolidation, and a reflect refresh of up to 10 calls. The
preference failed for a reason no store fixes: a governed figure is formatted by the platform, which never reads the
person's display preferences (and EUR needs a rate the data does not have). Hindsight would also bring a Postgres, a
torch-sized install or a 2 GB image, model-authored facts, and no history for a replaced memory.

The two ideas worth building natively:

1. A per-person **preferences record the answer's own formatting reads** (currency symbol where the data allows it,
   rounding, units), applied without a model call. This is what measurement 1 actually needs.
2. **Ranked recall** (meaning, words, links and time, then re-ranked) for stores that outgrow "read everything", first
   the saved SQL examples. The memory backend door built here lets a second backend be tried again on a faster network
   without touching the coworker.

The live Hindsight numbers can be taken later with `sh ~/pramanyx-scratch-1208/hindsight/start_hindsight.sh` once
its venv installs (steps in `~/pramanyx-scratch-1208/R3-reverify.md` under R10b).
