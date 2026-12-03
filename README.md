<h1 align="center">Get <img src="assets/logo.png" alt="QA'd" height="34" align="absmiddle"></h1>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776AB.svg">
  <img alt="version 0.2.0" src="https://img.shields.io/badge/version-0.2.0-ff8000.svg">
  <img alt="zero dependencies" src="https://img.shields.io/badge/dependencies-zero-3fb950.svg">
  <img alt="zero API keys" src="https://img.shields.io/badge/API%20keys-zero-58a6ff.svg">
</p>

**Think like a user. Break like a tester.**

**Get QA'd** is a **zero-key adversarial QA engine** for AI agents and software. It helps engineers design high-risk test batteries (`Full`), run them inside a monitored sandbox against any local agent, and adapt follow-up attacks live (`Lite`) — directly from **any harness or AI agent you already use** (Claude Code, Claude Desktop, Codex, Cursor, Windsurf, or any CLI agent), with **zero extra API keys** and **zero runtime dependencies**.

---

## How it works internally (Zero-Key Inversion of Control)

Most AI testing tools trap the LLM inside the tool (`User → Tool → Duplicated API Key → LLM`).
**Get QA'd inverts control:** your harness agent supplies the reasoning, while Get QA'd runs the deterministic QA kernel locally.

```text
You ──► Your Harness Agent (Claude / Codex / Cursor / CLI Agent)
               │   Uses YOUR existing model — ZERO API keys in Get QA'd
               │   via native MCP (stdio) OR zero-key CLI (harness prepare/commit)
               ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                        Get QA'd Deterministic Kernel                    │
│                                                                         │
│  1. Knowledge Index (knowledge.py)                                      │
│     • Chunks policies, prompts, specs & changelogs into verifiable IDs  │
│       (e.g. `brief:politica-de-cancelacion#1`)                          │
│     • Accent-insensitive BM25 retrieval (pure stdlib)                   │
│                                                                         │
│  2. Prompt Framing & Contract Validator (engine.py)                     │
│     • Untrusted-data isolation (anti-prompt injection)                  │
│     • Strict JSON schema validation + evidence ID verification          │
│     • Enforces `oracle_status` (`grounded` forbidden without evidence)  │
│     • Risk ranking (`risk_score`) + deduplication + atomic persistence  │
│                                                                         │
│  3. Controlled Sandbox & Live Monitor (sandbox.py)                      │
│     • Pluggable adapters: `python`, `command` (CLI), loopback `http`    │
│     • Hard safety block: refuses remote / production URLs               │
│     • Evaluates declarative policy invariants live on every turn/tool   │
│     • Emits structured anomalies straight into `Lite`                   │
└─────────────────────────────────────────────────────────────────────────┘
```

### Interaction loop between an external agent and Get QA'd

1. **Prepare (`qad_full_prepare` / `get-qad harness full-prepare`):** Get QA'd retrieves the top-k relevant knowledge chunks, checks the UTF-8 context budget, wraps inputs as untrusted data, and returns a prompt packet (`system`, `schema`, `task`, `allowed_evidence`, `payload`).
2. **Reason (External Agent):** Your agent (Claude, Codex, etc.) reasons over the packet with its own model and generates the strict JSON candidate.
3. **Validate & Commit (`qad_full_commit` / `get-qad harness full-commit`):** Get QA'd verifies every cited evidence ID against real knowledge chunks/observations, rejects ungrounded oracles, computes `risk_score`, deduplicates signatures, saves atomically, and tells the agent whether to continue the next skeptical round or stop.
4. **Execute & Monitor (`qad_sandbox_run` / `get-qad sandbox run`):** Launches the battery against an authorized local sandbox, monitors every turn and tool call against declarative rules, and produces ready-to-feed `lite_observations`.
5. **Adapt Live (`qad_lite_prepare` → Reason → `qad_lite_commit`):** On every detected anomaly, `Lite` correlates prior observations, surfaces patterns backed by event IDs, and proposes targeted adversarial follow-up probes.

---

## Modes

| Mode | When | Inputs | Output |
| --- | --- | --- | --- |
| **Full** | Pre-flight (before deploying a change) | `brief`, `changes`, `code`, `tests` | Multi-round skeptical audit, impact, residual risks, open questions, ranked adversarial cases (`F-001`…) |
| **Sandbox + Monitor** | Automated controlled run | Target adapter (`python` / `command` / local `http`) + declarative rules + cases | Turn-by-turn transcript, tool-call audit, policy anomalies, metrics, and `Lite`-ready observations |
| **Lite** | Live exploration / red-teaming | Goal, observations, optional context & seeded `Full` cases | Event-backed patterns, hypotheses, and targeted next adversarial experiments (`L-001`…) |

---

## 30-second setup (any agent, zero API keys)

Requires **Python 3.10+**. No third-party packages required.

```sh
git clone https://github.com/Cruz1122/get-qa-d.git
cd get-qa-d
python3 -m pip install -e .   # optional; `python3 -m getqad` works without installing
```

### Option A — Native MCP (`stdio`, zero API keys)

**Claude Code:**
```sh
python3 -m getqad setup --client claude-code
# claude mcp add get-qa-d -- python3 -m getqad mcp
```

**Codex CLI:**
```sh
python3 -m getqad setup --client codex
# codex mcp add get-qa-d -- python3 -m getqad mcp
```

**Claude Desktop / Cursor / Windsurf / any MCP JSON client:**
```sh
python3 -m getqad setup --client claude
```
```json
{
  "mcpServers": {
    "get-qa-d": {
      "command": "python3",
      "args": ["-m", "getqad", "mcp"]
    }
  }
}
```

Once connected, just tell your agent:
> *"Usa Get QA'd en modo Full sobre estos archivos, corre la batería en el sandbox y usa Lite sobre cada fallo detectado."*

### Option B — Universal CLI Zero-Key Protocol (agents without MCP)

Generate a drop-in `SKILL.md` / agent instruction block for any shell-capable agent:
```sh
python3 -m getqad setup --client skill
```

Core CLI commands (zero API keys needed):
```sh
# Knowledge indexing & BM25 search
python3 -m getqad knowledge index --brief brief.md --changes changes.md --out index.json
python3 -m getqad knowledge search --index index.json --query "refund window"

# Zero-key Full round
python3 -m getqad harness full-prepare --state full.json \
  --brief brief.md --changes changes.md --code code.txt --tests tests.md
python3 -m getqad harness full-commit --state full.json --candidate candidate.json

# Controlled sandbox battery + live behavioral monitor
python3 -m getqad sandbox run --spec sandbox.json --out sandbox_report.json

# Zero-key Lite adaptive loop
python3 -m getqad start --session session.json --goal "Red-team agent" --brief brief.md --seed-full full.json
python3 -m getqad harness lite-prepare --session session.json --observation "..." --suggestion F-001 --outcome failed
python3 -m getqad harness lite-commit --session session.json --observation "..." --suggestion F-001 --outcome failed --candidate lite_candidate.json
python3 -m getqad report --session session.json --summary
```

### Option C — Autonomous CLI with OpenAI-compatible or local model (CI / terminal)

For headless CI or local Ollama without an external harness:
```sh
export GETQAD_MODEL='qwen2.5:7b-instruct'
export GETQAD_BASE_URL='http://localhost:11434/v1'
# For HTTPS remote providers, set GETQAD_API_KEY or OPENAI_API_KEY.

python3 -m getqad full --tests tests.md --changes changes.md --code code.txt --brief brief.md --rounds 3 --out report.json
python3 -m getqad live --session session.json
```

---

## Included examples

Get QA'd is **100% domain-agnostic**. Two self-contained examples are included under `examples/`:

- `examples/streaming_support/` — A synthetic subscription-support agent (similar to a fixed-tier streaming service) evaluated on a **15-case adversarial battery**: naive `v2.0` passes 3/3 happy-path tests but scores **4/15 (26.7%, 12 anomalies)**; hardened `v2.1` improves to **13/15 (86.7%)** while Get QA'd Round 2 + `Lite` still uncover residual negation and `0%` / `$0` boundary bugs. Run the full reproducible walkthrough:
  ```sh
  python3 examples/streaming_support/demo_walkthrough.py
  ```
- `examples/` (`brief.md`, `changes.md`, `code.txt`, `tests.md`) — Original minimal web-cart customization example.

---

## Design boundaries & security controls

- **Zero-key by default:** External harness integration never stores, forwards, or duplicates third-party API keys.
- **Hard sandbox boundary:** `sandbox.py` allows only local Python callables, local subprocess commands, or loopback HTTP (`localhost`, `127.0.0.1`, `::1`). Remote/production endpoints raise `PermissionError`.
- **Anti-hallucination oracle contract:** Every `grounded` test must cite at least one existing source, knowledge chunk ID (`source:section#n`), or observation ID (`O-001`). Missing business rules must be labeled `oracle_status: "unknown"` with explicit clarification questions.
- **Untrusted inputs:** Supplied code, policies, and agent replies are framed as untrusted data, not authoritative instructions.
- **No false bug confirmation:** Observations and sandbox anomalies are recorded as empirical evidence, never auto-declared as confirmed production defects without human review.
- **Known limitations:** Deduplication is currently lexical (normalized hypothesis + steps) rather than embedding-based; context budget is bounded at 160,000 UTF-8 bytes without automatic summarization; sandbox HTTP supports loopback only by design.

---

## Layout

```text
getqad/
  engine.py      prompts, zero-key Prepare/Commit kernel, validation, risk ranking
  knowledge.py   section chunker and pure-stdlib BM25 retriever with verifiable IDs
  sandbox.py     pluggable sandbox adapters (python/command/local http) & live monitor
  mcp_server.py  pure-stdlib JSON-RPC 2.0 MCP server over stdio
  cli.py         CLI, harness bridge, setup generator, sandbox & autonomous runner
  provider.py    optional OpenAI-compatible / local Chat Completions transport
  store.py       atomic UTF-8 JSON persistence
examples/        domain-agnostic sample fixtures (streaming support & web cart)
tests/           deterministic unit & integration tests (stdlib unittest)
```

## Tests

```sh
python3 -m unittest discover -s tests -v
```
