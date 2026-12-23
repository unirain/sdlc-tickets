# `sdlc-tickets` Plugin Continuous Evals

Deterministic regression evals for the plugin's own manifests, skills, agents, hooks, guardrails, and readiness rubrics.

Run locally:

```bash
python3 skills/continuous-evals/scripts/run_evals.py evals/ \
  --validate-only --rubrics-glob 'skills/*/evals/cases.json'

python3 skills/continuous-evals/scripts/run_evals.py evals/ \
  --mode deterministic --min-pass-rate 1.0 --verbose
```
