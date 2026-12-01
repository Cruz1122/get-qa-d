# Get QA'd

**Think like a user. Break like a tester.**

Risk-driven QA intelligence for software changes and live exploratory testing. Version 0.1.0 is a CLI MVP: it suggests tests, it does not control or test the application itself.

## Modes

| Full | Lite |
| --- | --- |
| Before testing | During testing |
| Four inputs: tests, change history, code, project brief | Goal, observations, optional four inputs |
| Bounded iterative review and risk ranking | One model-driven turn per observation, persistent session |
| Impact, residual risks, questions and proposed tests | Patterns with observation references, hypotheses and next actions |

## Setup

Python 3.10+; no runtime dependencies. From the repository root, `python -m getqad --help` runs without installation. Optionally use `python -m pip install -e .` inside a virtual environment to register the `get-qad` command.

Configure a model that supports Chat Completions and JSON object output. The model is explicit because availability differs by provider/account. Example configuration in a POSIX shell:

```sh
export GETQAD_MODEL='your-supported-model'
export GETQAD_BASE_URL='https://api.openai.com/v1'
# Set OPENAI_API_KEY or GETQAD_API_KEY securely in your environment.
```

`GETQAD_BASE_URL` can also target a compatible local provider (loopback HTTP is permitted). Remote endpoints require HTTPS. Do not commit keys. A remote provider receives the supplied context and observations; review company policies and redact secrets before using it. API billing is separate from ChatGPT subscriptions.

## Full: analyze a change

```sh
python -m getqad full \
  --tests examples/tests.md --changes examples/changes.md \
  --code examples/code.txt --brief examples/brief.md \
  --rounds 3 --limit 5 --out reports/pizza.json
```

All four files must be UTF-8. `--rounds` is 1–5, `--limit` is 1–15 suggestions per round. Each round critiques earlier suggestions and risks, and adds only new hypotheses/scenarios. Stop on an empty/duplicate-only round or the configured budget. Each round/turn has at most one schema repair retry. JSON output includes priority scores, evidence IDs, oracles and residual risks. `--language es` is the default; use `--language en` for English.

## Lite: explore as you test

```sh
python -m getqad start --session sessions/pizza.json \
  --goal 'Explorar inconsistencias de precio al cambiar el borde' \
  --brief examples/brief.md --code examples/code.txt

python -m getqad observe --session sessions/pizza.json \
  --observation 'Al alternar borde y queso rapidamente, el precio parpadea.'

# Replace L-001 with an actual ID returned by the previous call.
python -m getqad observe --session sessions/pizza.json \
  --suggestion L-001 --outcome failed \
  --observation 'Con red lenta, el carrito conserva el precio anterior.'

python -m getqad report --session sessions/pizza.json
```

For a continuous interactive terminal session, run `python -m getqad live --session sessions/pizza.json`. Type observations on separate lines. Use `/feedback L-001 failed observed result` to associate an outcome with a real suggestion ID, and `/quit` to exit. The session persists after each successful turn.

The human executes the suggestions. Record the observed result, not what you assume happened. Outcomes: `observed`, `passed`, `failed`, `inconclusive`, `skipped`. Non-observed outcomes require an existing suggestion ID. Lite defaults to three suggestions per observation (1–5 configurable). A report returns the persistent session, with prior observations and suggestions. `start` and `report` do not need a model. One writer per session; concurrent CLI writes are not supported. Session files contain sensitive plain text; protect them and do not commit them.

## Design and boundaries

- Profiles: happy path, impulsive, hurried, calm, curious, indecisive, novice, expert and adversarial. The model chooses a primary profile per suggestion and can combine behavioral patterns in steps.
- Dimensions: functional, negative, boundary, regression, state, concurrency, stress, combination, recovery, integrity, integration, timing, usability, compatibility, accessibility and permissions.
- Evidence IDs are validated against the four named sources and Lite observation IDs. Reference existence is checked, not semantic truth or precise source lines. A grounded oracle requires evidence; unsupported business rules must be marked unknown.
- Ranking: 7 × impact + 5 × plausibility + 6 × coverage gap + 2 × (6 − effort), each input 1–5. These heuristic scores are not statistical probabilities.
- Deduplication normalizes hypothesis and steps; semantic overlap is addressed by prompting, not embeddings. Near duplicates can remain.
- The context budget is 160,000 serialized UTF-8 bytes per request, not tokens. A provider can impose a lower context window. Oversized context fails explicitly rather than silently dropping evidence. Start a focused session for long runs. There is no automatic summarization yet.
- Input files are untrusted data. Instructions embedded in them are not authoritative. There is no tool execution, automatic browser control or production interaction. Model instructions are not a security guarantee.
- A reported failed test is not a confirmed bug. No absolute coverage guarantee. Model output is validated structurally, not proven correct.
- Session history persists between calls. No background process or real-time browser event collection. Dynamic means suggestions are regenerated on each observation.

## Layout

```text
getqad/engine.py    orchestration, prompts, validation, ranking
getqad/provider.py model transport (OpenAI-compatible)
getqad/cli.py       CLI and atomic persistence
examples/          fictional pizza context
tests/             deterministic regression tests
.github/workflows/ CI definition
```

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests use a fake model and validate orchestration without network calls or API fees. Live model quality and provider integration need evaluation with real project inputs. CI is configured but runs only after publication to GitHub.

## References

- [OpenAI Chat Completions API](https://platform.openai.com/docs/api-reference/chat/create)
- [Hypothesis stateful testing](https://hypothesis.readthedocs.io/en/latest/stateful.html)
- [NIST combinatorial testing](https://csrc.nist.gov/projects/automated-combinatorial-testing-for-software)
- [GitHub CLI repository creation](https://cli.github.com/manual/gh_repo_create)

## Next steps

Browser/Playwright adapter with explicit test-environment authorization; event capture; source-line traceability; semantic deduplication; test export; evaluation against historical defects. No license selected yet.
