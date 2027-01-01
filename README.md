# Citefield

**Self-hosted document field extraction where every value points to the words it was read from.**

Drop in invoices and receipts (PDF or photos). Citefield reads them with a vision model, ties each extracted value to
the exact words on the page, checks the arithmetic, and sends anything uncertain to a review queue with the reason
written out. What passes every check is approved automatically; what does not waits for a person.

![Review screen: a receipt on the left with each value's words boxed, the values that need review on the right with the reason each check gave](docs/img/review.png)

## Why

Extraction tools return values. Checking them means finding each one on the page again, and a wrong value that
looks plausible goes straight into the books. Citefield's answer is to make every value prove itself:

- **Every value has a box.** The model cites the ids of the OCR (or PDF text-layer) words it read; the box is built
  from those words' real coordinates, never drawn by the model. A citation that does not contain the value is flagged,
  not trusted.
- **Every decision has a reason.** A field goes to review if any check fails, and the reviewer sees which one: the
  second read disagrees, a total does not add up, the citation covers only part of the value, the same printed number
  was used for two roles, or the model itself was unsure.
- **Every number below is reproducible.** `citefield eval` re-runs the measurement on open datasets; the table in this
  README is generated from its output.

There is deliberately no "confidence score". In development a single score could not separate right from wrong values
reliably, so Citefield reports which checks fired instead.

## Accuracy

Measured with `citefield eval` on open, labelled datasets. Two reads per document (image + OCR words, then image
only); cost is the API price of both reads, estimated from Claude's image-token formula.

<!-- eval:start -->
| Data | Model | Values right | Box on the right words | Auto-approved | Errors among auto-approved | Wrong values sent to review | API cost / doc |
|---|---|---|---|---|---|---|---|
| CORD v2 receipts (photos), docs 25-49 | `claude-sonnet-5-5` | 88.7% | 96.3% | 77.3% | 0.8% | 10/12 | $0.0238 |
| FATURA invoices (synthetic), templates 31-50 | `claude-sonnet-5-5` | 100.0% | 100.0% | 96.4% | 4.7% | 3/8 | $0.0183 |
<!-- eval:end -->

How to read it:

- **Values right**: labelled values the extraction got right. **Box on the right words**: of those, the share whose
  box is centred on the labelled words.
- **Auto-approved / Errors among auto-approved**: the share of extracted values that passed every check, and how many
  of those were still wrong. Everything else went to the review queue.
- **Wrong values sent to review**: of all wrong values, how many the checks caught.
- Every auto-approved wrong value was checked by hand. On CORD, both were item names printed over two lines and cut
  to the first line. On FATURA, all five were values printed on the invoice that the dataset does not label (FATURA
  labels only some fields per template), so they count as wrong here although they are right.
- The table was measured in October 2026. To measure the same model again, name it in full: the alias `sonnet` of
  Claude Code has moved to a newer model since. Each report records the model that answered.
- The checks were tuned on documents 0-24 of CORD and templates 1-30 of FATURA. The rows above are the slices that were
  not looked at while tuning.

**Not measured yet**: Turkish and other non-Latin documents, handwriting, multi-page invoices with many line items.

## Quickstart

### Docker

```bash
git clone https://github.com/Scryne/citefield && cd citefield
ANTHROPIC_API_KEY=sk-ant-... docker compose up -d
```

Open http://127.0.0.1:8484, choose a schema (invoice or receipt) and drop files.

### Python

```bash
git clone https://github.com/Scryne/citefield && cd citefield
(cd ui && npm ci && npm run build)   # the review UI; needs Node 24
uv tool install .                    # puts `citefield` on your PATH
export ANTHROPIC_API_KEY=sk-ant-...
citefield serve              # review UI and API on http://127.0.0.1:8484
citefield extract invoice.pdf --schema invoice > fields.json
```

Citefield is not on PyPI: **the package named `citefield` there is another project**, so do not `pip install` it.

Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). OCR runs on the CPU (RapidOCR); no GPU is needed unless you run the model locally.

### Choosing a model

| Provider | Set | Notes |
|---|---|---|
| Anthropic (default) | `ANTHROPIC_API_KEY`, optionally `CITEFIELD_MODEL=claude-haiku-5-5` | Sonnet is the reference. Haiku is about 20x cheaper per token and 11x to 13x per document (it writes longer answers); on the tuning slice it read receipt values better (97.1%) but put fewer boxes on the right words (91.7%). |
| Any OpenAI-compatible API | `CITEFIELD_PROVIDER=openai`, `OPENAI_API_KEY`, `CITEFIELD_BASE_URL`, `CITEFIELD_MODEL` | OpenAI, OpenRouter, vLLM, NVIDIA NIM. Needs a vision model. |
| Ollama (private mode) | `CITEFIELD_PROVIDER=ollama`, `CITEFIELD_MODEL=qwen3-vl:8b` | Nothing leaves the machine. In development `qwen3-vl:8b` matched Claude on values but put about 87% of boxes on the right words on receipts (Claude: 97%). Needs a GPU with 8 GB; on a laptop RTX 4060 one receipt takes about a minute per read. Citefield talks to Ollama's own API (not `/v1`) so it can turn the model's thinking off and size the context window: it starts at 8,192 tokens and doubles, up to 32,768, only when an answer shows the window was too small. Text-only models are not supported: they lose about half the values on receipts. |

## Using it

**Review.** A document opens on the first value that needs a person, with a summary of which checks flagged what.
`j`/`k` move, `a` approves, `e` edits the value, `c` re-cites it by clicking the right words on the page, `Enter`
saves, `Esc` cancels, `[`/`]` go to the previous or next document that needs review, `?` lists the shortcuts. Corrections keep the
value as it was read next to the new one. Line items have their own grid; schema fields neither read found are listed
as not found instead of silently missing.

**Overview and documents.** The overview shows what waits for you, how many values passed every check, and which
checks send values to review. The documents list filters by status and schema, and exports several documents into one
Excel, CSV or JSON file; every row keeps its page and box. A document that failed to read (a rejected key, a quota) can
be read again once the provider works.

**Schemas.** Bundled schemas are read-only and can be duplicated; your own are created and edited in the app (fields,
line-item groups, arithmetic rules, check digits, or the raw JSON) and saved as files in the data directory.

**Settings.** The provider, model and paths this instance runs with (set by environment variables), whether the API
key is set (never the key), and a light or dark theme.

| Overview | Documents |
|---|---|
| ![Overview: values waiting for review, the share that passed every check, documents per day](docs/img/overview.png) | ![Documents: filters by status, values to review per document](docs/img/documents.png) |

**API.** OpenAPI docs at `/docs`.

```bash
curl -F file=@invoice.pdf -F schema=invoice http://127.0.0.1:8484/api/documents   # -> {"id": ...}
curl http://127.0.0.1:8484/api/documents/<id>                                      # fields, boxes, reasons, checks
curl -o out.xlsx "http://127.0.0.1:8484/api/documents/<id>/export?format=xlsx"
```

**Schemas.** `invoice` and `receipt` are bundled. Your own is a JSON file in `<data dir>/schemas/` (default data dir
`~/.citefield`): typed fields, optional line-item groups, arithmetic rules and check digits.

```json
{
  "name": "utility-bill",
  "description": "electricity bill",
  "fields": [
    {"name": "account", "kind": "id", "description": "customer account number"},
    {"name": "line.name", "kind": "text", "group": "line", "anchor": true},
    {"name": "line.amount", "kind": "amount", "group": "line"},
    {"name": "total", "kind": "amount", "description": "amount due"},
    {"name": "iban", "kind": "id", "check": "iban"}
  ],
  "rules": [{"type": "sum", "of": "line.amount", "equals": "total"}]
}
```

Kinds: `text`, `amount`, `count`, `date`, `id`. Rules: `sum` (a group adds up to a field), `add` (terms minus
deductions equal a field), `product` (per line item, e.g. quantity x unit price). Checks: `iban`, `luhn`, `tckn`,
`vkn`.

## How it works

```
PDF / image
  -> pages: text layer when the PDF has one, RapidOCR otherwise; every word gets an id and a box
  -> read 1: page images + the words with ids; the model returns values and the ids it read them from
  -> read 2: page images only, no OCR words
  -> evidence: keep only cited words that occur in the value; the box is their union
  -> checks: second read agrees? arithmetic holds? check digits? citation complete? one value, one role?
  -> auto-approve or review, with reasons -> SQLite -> review UI -> export
```

Why the second read uses the same model rather than a different one: in development a different model reading the
same images repeated the same misreads, while the same model without the OCR words caught most of them.

## Limits

- **No login.** v1 is single-user and binds to `127.0.0.1`. Put it behind an authenticating proxy before exposing it,
  and list the public host name in `CITEFIELD_ALLOWED_HOSTS` (comma-separated); requests for other names and writes from
  other sites are refused.
- English-language and Latin-script documents only have been measured.
- A document has at most 50 pages (`CITEFIELD_MAX_PAGES`) and 25 MB. Encrypted PDFs are refused with a message.
- Run one server per data directory. A second one does not undo reviews, but it may read a document twice.
- A model answer that holds no field list or none of the schema's fields, or that was cut short, fails the document with
  a message instead of finishing it empty; read it again from the documents list.
- The `anthropic` provider is covered by unit tests but has not yet been run against the live API; the published
  numbers were measured through Claude Code (`--provider claude-code`, same Sonnet and Haiku models).

## Development

```bash
uv sync                      # Python 3.13, dev tools included
uv run pytest                # unit and API tests
cd ui && npm ci && npm run build && npx playwright test   # UI end to end against the real app, fake model
uv run --extra eval citefield eval cord 25 --start 25 anthropic claude-sonnet-5-5   # measure a row again (data: see below)
```

Evaluation data is not in the repository. Put the CORD v2 validation parquet in `.veri/cord/validation.parquet` and the
FATURA archive in `.veri/fatura/FATURA2.zip`.

## Credits

- [CORD v2](https://huggingface.co/datasets/naver-clova-ix/cord-v2) receipts, CC BY 4.0.
- [FATURA](https://zenodo.org/records/10371464) synthetic invoices, CC BY 4.0.
- [RapidOCR](https://github.com/RapidAI/RapidOCR), [pdfplumber](https://github.com/jsvine/pdfplumber),
  [pypdfium2](https://github.com/pypdfium2-team/pypdfium2).

## License

[AGPL-3.0](LICENSE).
