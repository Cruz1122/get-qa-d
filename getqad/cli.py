"""CLI, zero-key harness protocol, MCP launcher, sandbox runner, and atomic persistence."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
from .engine import (
    SOURCES,
    commit_full_step,
    commit_lite_step,
    full,
    lite,
    new_full_run,
    new_session,
    prepare_full_step,
    prepare_lite_step,
    seed_suggestions,
    summarize_session,
)
from .knowledge import KnowledgeIndex
from .mcp_server import WORKFLOW_GUIDE, run_stdio
from .provider import ChatModel
from .sandbox import run_battery
from .store import load_json, save_json

# Keep alias for backwards compatibility with existing callers/tests.
save = save_json


def read_context(args) -> dict[str, str]:
    return {key: Path(getattr(args, key)).read_text(encoding='utf-8') for key in SOURCES if getattr(args, key, None)}


def _read_candidate(spec: str) -> dict:
    raw = sys.stdin.read() if spec == '-' else Path(spec).read_text(encoding='utf-8')
    return json.loads(raw)


def _setup_output(client: str) -> str:
    py = sys.executable or 'python3'
    mcp_entry = {'command': py, 'args': ['-m', 'getqad', 'mcp']}
    if client == 'claude':
        return json.dumps({'mcpServers': {'get-qa-d': mcp_entry}}, indent=2)
    if client == 'claude-code':
        return f'claude mcp add get-qa-d -- {py} -m getqad mcp'
    if client == 'codex':
        return f'codex mcp add get-qa-d -- {py} -m getqad mcp'
    if client == 'cursor':
        return json.dumps({'mcpServers': {'get-qa-d': mcp_entry}}, indent=2)
    if client == 'skill':
        return (
            "---\n"
            "name: get-qa-d\n"
            "description: Zero-key adversarial QA engine for testing AI agents and software in Full, Sandbox, and Lite modes.\n"
            "---\n\n"
            + WORKFLOW_GUIDE
            + "\n## CLI Fallback (no MCP required)\n"
            "```sh\n"
            "# 1. Prepare a Full round (Get QA'd emits hardened prompt + knowledge chunks)\n"
            f"{py} -m getqad harness full-prepare --state run.json --brief brief.md --changes changes.md --code code.txt --tests tests.md\n"
            "# 2. Reason with your own LLM and commit JSON via stdin\n"
            f"{py} -m getqad harness full-commit --state run.json --candidate -\n"
            "# 3. Execute controlled sandbox battery & monitor anomalies\n"
            f"{py} -m getqad sandbox run --spec sandbox.json --out sandbox_report.json\n"
            "# 4. Feed anomalies into Lite for adaptive adversarial follow-ups\n"
            f"{py} -m getqad start --session session.json --goal 'Red-team agent' --brief brief.md --seed-full run.json\n"
            f"{py} -m getqad harness lite-prepare --session session.json --observation '...' --suggestion F-001 --outcome failed\n"
            f"{py} -m getqad harness lite-commit --session session.json --observation '...' --suggestion F-001 --outcome failed --candidate -\n"
            "```\n"
        )
    return json.dumps(
        {
            'mcp_stdio': mcp_entry,
            'claude_code_cli': f'claude mcp add get-qa-d -- {py} -m getqad mcp',
            'codex_cli': f'codex mcp add get-qa-d -- {py} -m getqad mcp',
            'cli_zero_key_commands': [
                f'{py} -m getqad harness full-prepare',
                f'{py} -m getqad harness full-commit',
                f'{py} -m getqad sandbox run',
                f'{py} -m getqad harness lite-prepare',
                f'{py} -m getqad harness lite-commit',
            ],
            'zero_api_keys_required': True,
        },
        indent=2,
    )


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='get-qad', description="Get QA'd — adversarial QA engine for agents and software")
    sub = p.add_subparsers(dest='command', required=True)

    def inputs(q, required=False):
        for key in SOURCES:
            q.add_argument('--' + key, required=required, help='UTF-8 text file')
        q.add_argument('--language', default='es')

    # --- Autonomous (API / local ChatModel) commands ---
    f = sub.add_parser('full', help='Run Full audit using configured ChatModel')
    inputs(f, True)
    f.add_argument('--rounds', type=int, default=5)
    f.add_argument('--limit', type=int, default=8)
    f.add_argument('--out')

    start = sub.add_parser('start', help='Start a persistent Lite session')
    inputs(start)
    start.add_argument('--session', required=True)
    start.add_argument('--goal', required=True)
    start.add_argument('--seed-full', help='Optional Full run JSON to seed initial suggestions')

    o = sub.add_parser('observe', help='Run one Lite turn using configured ChatModel')
    o.add_argument('--session', required=True)
    o.add_argument('--observation', required=True)
    o.add_argument('--suggestion')
    o.add_argument('--outcome', choices=['observed', 'passed', 'failed', 'inconclusive', 'skipped'], default='observed')
    o.add_argument('--limit', type=int, default=3)

    live_parser = sub.add_parser('live', help='Interactive Lite session')
    live_parser.add_argument('--session', required=True)
    live_parser.add_argument('--limit', type=int, default=3)

    r = sub.add_parser('report', help='Export session state or summary metrics')
    r.add_argument('--session', required=True)
    r.add_argument('--summary', action='store_true', help='Print deterministic evaluation summary metrics')
    r.add_argument('--out')

    # --- Native Zero-Key MCP & Universal Setup ---
    sub.add_parser('mcp', help='Start native zero-key MCP server over stdio')

    setup = sub.add_parser('setup', help='Print drop-in zero-key integration config for any harness/agent')
    setup.add_argument('--client', choices=['generic', 'claude', 'claude-code', 'codex', 'cursor', 'skill'], default='generic')

    # --- Verifiable Knowledge CLI ---
    know = sub.add_parser('knowledge', help='Index and query traceable knowledge chunks')
    know_sub = know.add_subparsers(dest='knowledge_cmd', required=True)
    ki = know_sub.add_parser('index', help='Chunk and index context files into verifiable IDs')
    inputs(ki)
    ki.add_argument('--out', required=True)
    ks = know_sub.add_parser('search', help='BM25 search over indexed knowledge')
    ks.add_argument('--index', required=True, help='Knowledge index, Full run, or Lite session JSON')
    ks.add_argument('--query', required=True)
    ks.add_argument('--top-k', type=int, default=6)

    # --- Zero-Key Harness Prepare / Commit CLI (no MCP, no API keys) ---
    harness = sub.add_parser('harness', help='Zero-key Prepare/Commit CLI protocol for any external agent')
    h_sub = harness.add_subparsers(dest='harness_cmd', required=True)

    hfp = h_sub.add_parser('full-prepare', help='Emit hardened prompt packet for next Full round')
    inputs(hfp)
    hfp.add_argument('--state', required=True)
    hfp.add_argument('--rounds', type=int, default=3)
    hfp.add_argument('--limit', type=int, default=8)
    hfp.add_argument('--query')

    hfc = h_sub.add_parser('full-commit', help='Validate and commit agent JSON for current Full round')
    hfc.add_argument('--state', required=True)
    hfc.add_argument('--candidate', required=True, help='JSON file path or - for stdin')

    hlp = h_sub.add_parser('lite-prepare', help='Emit hardened prompt packet for a Lite observation')
    hlp.add_argument('--session', required=True)
    hlp.add_argument('--observation', required=True)
    hlp.add_argument('--suggestion')
    hlp.add_argument('--outcome', choices=['observed', 'passed', 'failed', 'inconclusive', 'skipped'], default='observed')
    hlp.add_argument('--limit', type=int, default=3)

    hlc = h_sub.add_parser('lite-commit', help='Validate and commit agent JSON for a Lite observation')
    hlc.add_argument('--session', required=True)
    hlc.add_argument('--observation', required=True)
    hlc.add_argument('--candidate', required=True, help='JSON file path or - for stdin')
    hlc.add_argument('--suggestion')
    hlc.add_argument('--outcome', choices=['observed', 'passed', 'failed', 'inconclusive', 'skipped'], default='observed')
    hlc.add_argument('--limit', type=int, default=3)

    # --- Controlled Sandbox Runner & Monitor ---
    sbx = sub.add_parser('sandbox', help='Execute monitored adversarial batteries in a controlled sandbox')
    sbx_sub = sbx.add_subparsers(dest='sandbox_cmd', required=True)
    sbx_run = sbx_sub.add_parser('run', help='Run a sandbox spec JSON against an authorized local target')
    sbx_run.add_argument('--spec', required=True, help='Sandbox spec JSON (target, rules, cases)')
    sbx_run.add_argument('--out', help='Optional output file for sandbox report JSON')

    return p


def interactive(model, session, path, limit):
    print("Get QA'd Lite | Enter observations; /feedback ID OUTCOME observation; /quit", file=sys.stderr)
    while True:
        try:
            line = input('qa> ').strip()
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return 0
        if line == '/quit':
            return 0
        if not line:
            continue
        try:
            if line.startswith('/feedback '):
                parts = line.split(maxsplit=3)
                if len(parts) != 4:
                    raise ValueError('Use /feedback ID OUTCOME observation')
                _, suggestion_id, outcome, observation = parts
            elif line.startswith('/'):
                raise ValueError('Unknown command; use /feedback or /quit')
            else:
                suggestion_id = None
                outcome = 'observed'
                observation = line
            result = lite(model, session, observation, outcome=outcome, suggestion_id=suggestion_id, limit=limit)
            save(path, session)
            print(json.dumps(result, ensure_ascii=False, indent=2))
        except (ValueError, RuntimeError, KeyError, TypeError, OSError) as exc:
            session = json.loads(Path(path).read_text(encoding='utf-8'))
            print(f"Get QA'd: {exc}", file=sys.stderr)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == 'mcp':
            return run_stdio()
        if args.command == 'setup':
            print(_setup_output(args.client))
            return 0

        if args.command == 'knowledge':
            if args.knowledge_cmd == 'index':
                ctx = read_context(args)
                if not ctx:
                    raise ValueError('Provide at least one input file (--brief, --changes, --code, --tests)')
                index = KnowledgeIndex.from_context(ctx)
                save(args.out, index.to_dict())
                result = {'index': args.out, 'chunks': len(index.chunks), 'chunk_ids': sorted(index.ids())}
            else:
                raw = load_json(args.index)
                kdata = raw['knowledge'] if isinstance(raw.get('knowledge'), dict) else raw
                index = KnowledgeIndex.from_dict(kdata)
                result = {'query': args.query, 'hits': index.search(args.query, top_k=args.top_k)}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        if args.command == 'harness':
            if args.harness_cmd == 'full-prepare':
                state_path = Path(args.state)
                if state_path.exists():
                    run = load_json(state_path)
                else:
                    run = new_full_run(read_context(args), rounds=args.rounds, limit=args.limit, language=args.language)
                    save(state_path, run)
                result = prepare_full_step(run, query=args.query)
            elif args.harness_cmd == 'full-commit':
                run = load_json(args.state)
                result = commit_full_step(run, _read_candidate(args.candidate))
                save(args.state, run)
            elif args.harness_cmd == 'lite-prepare':
                session = load_json(args.session)
                result = prepare_lite_step(
                    session,
                    args.observation,
                    outcome=args.outcome,
                    suggestion_id=args.suggestion,
                    limit=args.limit,
                )
            else:
                session = load_json(args.session)
                result = commit_lite_step(
                    session,
                    args.observation,
                    _read_candidate(args.candidate),
                    outcome=args.outcome,
                    suggestion_id=args.suggestion,
                    limit=args.limit,
                )
                save(args.session, session)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        if args.command == 'sandbox':
            spec_path = Path(args.spec).resolve()
            spec = load_json(spec_path)
            result = run_battery(
                spec['target'],
                spec['cases'],
                spec.get('rules', []),
                base_dir=spec_path.parent,
                authorized_sandbox=bool(spec.get('authorized_sandbox', True)),
            )
            if args.out:
                save(args.out, result)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        if args.command == 'full':
            result = full(ChatModel(), read_context(args), rounds=args.rounds, limit=args.limit, language=args.language)
        elif args.command == 'start':
            session = new_session(args.goal, read_context(args), args.language)
            seeded = 0
            if args.seed_full:
                fdata = load_json(args.seed_full)
                seeded = seed_suggestions(session, fdata.get('suggestions') or fdata.get('result', {}).get('suggestions') or [])
            save(args.session, session, exclusive=True)
            result = {'session': args.session, 'status': 'started'}
            if seeded:
                result['seeded_suggestions'] = seeded
        else:
            session = load_json(args.session)
            if args.command == 'live':
                return interactive(ChatModel(), session, args.session, args.limit)
            if args.command == 'observe':
                result = lite(
                    ChatModel(),
                    session,
                    args.observation,
                    outcome=args.outcome,
                    suggestion_id=args.suggestion,
                    limit=args.limit,
                )
                save(args.session, session)
            else:
                result = summarize_session(session) if args.summary else session

        if getattr(args, 'out', None):
            save(args.out, result, exclusive=True)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, PermissionError) as exc:
        print(f"Get QA'd: {exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
