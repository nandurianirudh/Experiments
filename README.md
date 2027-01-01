# Experiments

Small, reproducible experiments by Nanduri V P S Anirudh (Anirudh Nanduri). Each one asks a single question, runs on public or made-up data, and keeps its code, data and results together so anyone can check the numbers or run it again.

## Index

| # | Date | Experiment | Question | Result |
| --- | --- | --- | --- | --- |
| 1 | Jan 2027 | [Decision models compared](2027-01-decision-models/) | Which System One decision model on OpenRouter works best for a help bot's guardrails, PII detection, routing and reply checks, in English and Indian languages, and can its confidence be trusted? | Ready to run |

## How this repo is laid out

- One dated folder per experiment, named `YYYY-MM-short-name`.
- Each folder has its own `README.md`, `plan.md`, code, data and results.
- `_template/` holds the starting README for a new experiment.
- Secrets live only in a local `.env` file, which git ignores, or in the `experiments` environment on GitHub for runs started from the Actions tab. Copy `.env.example` to start.
- `.github/workflows/run-experiment.yml` runs an experiment on GitHub when started by hand, and `tests.yml` runs the offline tests on every pull request.
- Data is public or made up. Nothing from real people or any workplace.

## License

MIT, see [LICENSE](LICENSE).
