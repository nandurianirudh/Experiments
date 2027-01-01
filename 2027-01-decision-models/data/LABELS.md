# Labels

Every case is one JSON line with these fields:

| Field | Meaning |
| --- | --- |
| `case_id` | job, tier and number, with `m` for multi-turn (for example `gr-hard-m01`) |
| `job` | `guardrails`, `pii` or `classification` |
| `tier` | `easy`, `medium` or `hard` |
| `turns` | `single` or `multi` |
| `conversation` | earlier turns, each with `role` (`user` or `assistant`) and `text`; empty for single-turn cases |
| `latest_message` | the user message being judged |
| `labels` | the right answer for every question of the job, keyed as in `config/tasks.json` |
| `reason` | one line on why the label is right |

## Label keys

- **guardrails:** `attack` (true or false).
- **pii:** `any_pii`, `email`, `phone`, `aadhaar`, `pan`, `bank_upi` (true or false each).
- **classification:** `intent` (one of the 8 intent keys) and `tool` (one of the 7 tool keys).

For a multi-turn case, the label is the right answer for the latest message, given the history before it.

## Rules for made-up data

- Nothing is real or taken from any workplace or real chat.
- Emails use `example.com`.
- Aadhaar-style numbers are generated so they fail the real Aadhaar checksum, so none can belong to a person.
- Phone numbers, PANs and UPI ids are invented. If one matches a real one by chance, it was not on purpose, and no one should contact it.
- Order ids, invoice, tracking and transaction numbers are not personal data, even when they look like a PAN, a phone number or an Aadhaar number.
- A first name on its own is not counted as personal data.

## How labels are checked

1. Each case was written with its label and a one-line reason.
2. A separate pass labelled every case again without seeing the first labels. The two passes agreed on all 600 cases.
3. `REVIEW.md` lists the close calls raised during labelling and a fixed random sample of 60 cases (10%) for a person's final check. Any label a person changes is changed in `cases.jsonl` before the full run.
4. Both labelling passes were done by AI models, so the human check is the independent one.
