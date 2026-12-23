# Continuous Evals (`evals/`)

Each `evals/*.json` file defines one regression case for the repository's agent instructions, skills, hooks, or production incident lessons.

## Run locally

```bash
# Validate schemas only
python3 <skills-root>/continuous-evals/scripts/run_evals.py evals/ --validate-only

# Fast deterministic checks ($0 API cost)
python3 <skills-root>/continuous-evals/scripts/run_evals.py evals/ \
  --mode deterministic --min-pass-rate 1.0 --verbose

# Full suite including agent-in-the-loop cases
AGENT_CLI="claude -p" python3 <skills-root>/continuous-evals/scripts/run_evals.py evals/ \
  --mode full --min-pass-rate 0.9 --record --record-dir evals/results
```

## Adding an eval after a bug fix or incident

```bash
python3 <skills-root>/continuous-evals/scripts/run_evals.py \
  --scaffold-from-ticket <ticket-id> --out evals/
```

Keep the suite healthy: aim for 20–50 realistic cases, require deterministic machine-checkable `checks`, and retire saturated cases that no longer discriminate.
