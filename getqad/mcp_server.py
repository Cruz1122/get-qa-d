"""Zero-dependency native MCP server (JSON-RPC 2.0 over stdio) for Get QA'd.

Inverts control so any external harness (Claude, Codex, Cursor, Windsurf, etc.)
uses its own LLM without duplicating API keys while Get QA'd enforces prompt
engineering, verifiable knowledge retrieval, strict validation, and sandbox safety.
"""
from __future__ import annotations
import json
from pathlib import Path
import sys
from . import __version__
from .engine import (
    SCHEMA,
    SOURCES,
    SYSTEM,
    commit_full_step,
    commit_lite_step,
    new_full_run,
    new_session,
    prepare_full_step,
    prepare_lite_step,
    seed_suggestions,
    summarize_session,
)
from .knowledge import KnowledgeIndex
from .sandbox import run_battery
from .store import load_json, save_json

PROTOCOL_VERSION = '2024-11-05'

WORKFLOW_GUIDE = """# Get QA'd Zero-Key Harness Protocol

Get QA'd separates the QA kernel from the LLM: YOUR harness model does the reasoning
(zero extra API keys), while Get QA'd enforces injection-hardened prompts, verifiable
knowledge citations, schema validation, risk ranking, deduplication, and sandbox safety.

## Flow 1 — Full (pre-flight adversarial battery)
1. Call `qad_full_prepare` with state_path + context files (brief, changes, code, tests).
2. Read the returned `instructions`, `retrieved_knowledge`, `allowed_evidence`, and `payload`.
3. Reason using your own model to produce the strict JSON object requested in `task`.
4. Call `qad_full_commit` with `state_path` and your JSON `candidate`.
5. If `status == "continue"`, repeat from step 1 for the next skeptical review round until `status == "done"`.

## Flow 2 — Sandbox + Monitor + Lite (live adaptive attacks)
1. Call `qad_lite_start` (optionally passing `seed_full_path` to import top Full tests).
2. Call `qad_sandbox_run` against an authorized local sandbox target (`python`, `command`, or loopback `http`).
   Remote / non-loopback HTTP targets are blocked by safety controls.
3. For each anomaly in `lite_observations`, call `qad_lite_prepare`, reason over the packet,
   and call `qad_lite_commit` to generate targeted adversarial follow-up probes.
4. Call `qad_session_report` for verifiable metrics and traceable findings.
"""


def _load_context_arg(args: dict) -> dict[str, str]:
    context: dict[str, str] = {}
    if isinstance(args.get('context'), dict):
        for k, v in args['context'].items():
            if isinstance(v, str) and v.strip():
                context[k] = v
    if isinstance(args.get('context_files'), dict):
        for k, file_path in args['context_files'].items():
            if file_path:
                context[k] = Path(file_path).read_text(encoding='utf-8')
    for key in SOURCES:
        file_key = f'{key}_file'
        if args.get(file_key):
            context[key] = Path(args[file_key]).read_text(encoding='utf-8')
        elif isinstance(args.get(key), str) and args[key].strip():
            context[key] = args[key]
    return context


TOOLS: list[dict] = [
    {
        'name': 'qad_index_knowledge',
        'description': 'Chunk and index project documents (brief, changes, code, tests) into verifiable knowledge IDs (source:section#n).',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'index_path': {'type': 'string', 'description': 'Optional JSON file path to persist the knowledge index.'},
                'context': {'type': 'object', 'description': 'Inline map of source -> UTF-8 text.'},
                'context_files': {'type': 'object', 'description': 'Map of source -> local UTF-8 file path.'},
            },
        },
    },
    {
        'name': 'qad_search_knowledge',
        'description': 'Search indexed knowledge using BM25 and return top matching chunks with verifiable evidence IDs.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'index_path': {'type': 'string', 'description': 'Path to a knowledge index, Full run, or Lite session JSON.'},
                'query': {'type': 'string', 'description': 'Search query.'},
                'top_k': {'type': 'integer', 'default': 6},
            },
            'required': ['index_path', 'query'],
        },
    },
    {
        'name': 'qad_full_prepare',
        'description': 'Start or prepare the next zero-key Full adversarial audit round. Returns hardened prompt, schema, retrieved knowledge chunks, and payload for the caller agent to reason over.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'state_path': {'type': 'string', 'description': 'Path to persist Full run state JSON.'},
                'context': {'type': 'object', 'description': 'Inline {brief, changes, code, tests} (required on round 1).'},
                'context_files': {'type': 'object', 'description': 'File paths {brief, changes, code, tests} (required on round 1).'},
                'rounds': {'type': 'integer', 'default': 3},
                'limit': {'type': 'integer', 'default': 8},
                'language': {'type': 'string', 'default': 'es'},
                'query': {'type': 'string', 'description': 'Optional focus query for knowledge retrieval.'},
            },
            'required': ['state_path'],
        },
    },
    {
        'name': 'qad_full_commit',
        'description': 'Validate, score (risk_score), deduplicate, and persist the caller agent JSON response for the current Full round.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'state_path': {'type': 'string'},
                'candidate': {'type': 'object', 'description': 'JSON object matching Full schema.'},
            },
            'required': ['state_path', 'candidate'],
        },
    },
    {
        'name': 'qad_lite_start',
        'description': 'Create a persistent Lite exploratory QA session, optionally seeding prioritized suggestions from a completed Full run.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'session_path': {'type': 'string'},
                'goal': {'type': 'string'},
                'context': {'type': 'object'},
                'context_files': {'type': 'object'},
                'seed_full_path': {'type': 'string', 'description': 'Optional path to a Full run JSON whose suggestions will be imported.'},
                'language': {'type': 'string', 'default': 'es'},
                'overwrite': {'type': 'boolean', 'default': False},
            },
            'required': ['session_path', 'goal'],
        },
    },
    {
        'name': 'qad_lite_prepare',
        'description': 'Prepare a zero-key Lite adaptive turn for a real human or sandbox observation without mutating the session.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'session_path': {'type': 'string'},
                'observation': {'type': 'string'},
                'outcome': {'type': 'string', 'enum': ['observed', 'passed', 'failed', 'inconclusive', 'skipped'], 'default': 'observed'},
                'suggestion_id': {'type': 'string'},
                'limit': {'type': 'integer', 'default': 3},
            },
            'required': ['session_path', 'observation'],
        },
    },
    {
        'name': 'qad_lite_commit',
        'description': 'Validate, score, deduplicate, and atomically commit the caller agent JSON output for a Lite observation.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'session_path': {'type': 'string'},
                'observation': {'type': 'string'},
                'candidate': {'type': 'object'},
                'outcome': {'type': 'string', 'enum': ['observed', 'passed', 'failed', 'inconclusive', 'skipped'], 'default': 'observed'},
                'suggestion_id': {'type': 'string'},
                'limit': {'type': 'integer', 'default': 3},
            },
            'required': ['session_path', 'observation', 'candidate'],
        },
    },
    {
        'name': 'qad_sandbox_run',
        'description': 'Execute a controlled adversarial battery against an authorized local sandbox target (python, command, or loopback http), monitor policy invariants live, and emit Lite-ready anomaly observations.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'spec_path': {'type': 'string', 'description': 'Optional path to a sandbox spec JSON containing target, rules, and cases.'},
                'target': {'type': 'object', 'description': 'Inline target spec ({type: python|command|http, ...}).'},
                'cases': {'type': 'array', 'description': 'Inline list of test cases.'},
                'rules': {'type': 'array', 'description': 'Inline list of declarative monitor rules.'},
                'authorized_sandbox': {'type': 'boolean', 'default': True},
                'out_path': {'type': 'string', 'description': 'Optional path to save sandbox report JSON.'},
            },
        },
    },
    {
        'name': 'qad_session_report',
        'description': 'Return the full Lite session state along with deterministic evaluation metrics.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'session_path': {'type': 'string'},
            },
            'required': ['session_path'],
        },
    },
]

PROMPTS: list[dict] = [
    {
        'name': 'qad_full_audit',
        'description': 'Run a complete multi-round skeptical Full QA audit using your own model and Get QA\'d validation.',
        'arguments': [
            {'name': 'state_path', 'description': 'Path to store the Full audit state JSON.', 'required': True},
            {'name': 'goal', 'description': 'Optional audit focus.', 'required': False},
        ],
    },
    {
        'name': 'qad_lite_redteam',
        'description': 'Run a controlled sandbox battery, inspect monitor anomalies, and drive adaptive Lite follow-up attacks.',
        'arguments': [
            {'name': 'session_path', 'description': 'Path to the Lite session JSON.', 'required': True},
            {'name': 'spec_path', 'description': 'Path to the sandbox spec JSON.', 'required': True},
        ],
    },
]

RESOURCES: list[dict] = [
    {'uri': 'qad://system', 'name': 'Get QA\'d System Prompt', 'mimeType': 'text/plain'},
    {'uri': 'qad://schema', 'name': 'Get QA\'d Suggestion Schema', 'mimeType': 'text/plain'},
    {'uri': 'qad://workflow', 'name': 'Get QA\'d Zero-Key Protocol Guide', 'mimeType': 'text/markdown'},
]


def _call_tool(name: str, args: dict) -> dict:
    args = args or {}

    if name == 'qad_index_knowledge':
        context = _load_context_arg(args)
        if not context:
            raise ValueError('Provide context or context_files with at least one nonempty document.')
        index = KnowledgeIndex.from_context(context)
        data = index.to_dict()
        if args.get('index_path'):
            save_json(args['index_path'], data)
        return {
            'indexed_chunks': len(data['chunks']),
            'chunk_ids': [c['id'] for c in data['chunks']],
            'index_path': args.get('index_path'),
        }

    if name == 'qad_search_knowledge':
        raw = load_json(args['index_path'])
        kdata = raw['knowledge'] if isinstance(raw.get('knowledge'), dict) else raw
        index = KnowledgeIndex.from_dict(kdata)
        hits = index.search(args['query'], top_k=int(args.get('top_k', 6)))
        return {'query': args['query'], 'hits': hits}

    if name == 'qad_full_prepare':
        state_path = Path(args['state_path'])
        if state_path.exists():
            run = load_json(state_path)
        else:
            context = _load_context_arg(args)
            run = new_full_run(
                context,
                rounds=int(args.get('rounds', 3)),
                limit=int(args.get('limit', 8)),
                language=str(args.get('language', 'es')),
            )
            save_json(state_path, run)
        packet = prepare_full_step(run, query=args.get('query'))
        return {'state_path': str(state_path), **packet}

    if name == 'qad_full_commit':
        state_path = Path(args['state_path'])
        run = load_json(state_path)
        outcome = commit_full_step(run, args['candidate'])
        save_json(state_path, run)
        return {'state_path': str(state_path), **outcome}

    if name == 'qad_lite_start':
        session_path = Path(args['session_path'])
        context = _load_context_arg(args)
        session = new_session(args['goal'], context, language=str(args.get('language', 'es')))
        seeded = 0
        if args.get('seed_full_path'):
            full_data = load_json(args['seed_full_path'])
            suggestions = full_data.get('suggestions') or full_data.get('result', {}).get('suggestions') or []
            seeded = seed_suggestions(session, suggestions)
        save_json(session_path, session, exclusive=not bool(args.get('overwrite', False)))
        return {'session_path': str(session_path), 'status': 'started', 'seeded_suggestions': seeded}

    if name == 'qad_lite_prepare':
        session = load_json(args['session_path'])
        return prepare_lite_step(
            session,
            args['observation'],
            outcome=str(args.get('outcome', 'observed')),
            suggestion_id=args.get('suggestion_id'),
            limit=int(args.get('limit', 3)),
        )

    if name == 'qad_lite_commit':
        session_path = Path(args['session_path'])
        session = load_json(session_path)
        res = commit_lite_step(
            session,
            args['observation'],
            args['candidate'],
            outcome=str(args.get('outcome', 'observed')),
            suggestion_id=args.get('suggestion_id'),
            limit=int(args.get('limit', 3)),
        )
        save_json(session_path, session)
        return res

    if name == 'qad_sandbox_run':
        base_dir = None
        if args.get('spec_path'):
            spec_file = Path(args['spec_path']).resolve()
            spec = load_json(spec_file)
            base_dir = spec_file.parent
            target = args.get('target') or spec['target']
            cases = args.get('cases') or spec['cases']
            rules = args.get('rules') if args.get('rules') is not None else spec.get('rules', [])
        else:
            target = args['target']
            cases = args['cases']
            rules = args.get('rules', [])
        report = run_battery(
            target,
            cases,
            rules,
            base_dir=base_dir,
            authorized_sandbox=bool(args.get('authorized_sandbox', True)),
        )
        if args.get('out_path'):
            save_json(args['out_path'], report)
        return report

    if name == 'qad_session_report':
        session = load_json(args['session_path'])
        return {'summary': summarize_session(session), 'session': session}

    raise KeyError(f'Unknown tool: {name}')


def handle_message(msg: dict) -> dict | None:
    """Process one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    method = msg.get('method')
    req_id = msg.get('id')
    params = msg.get('params') or {}

    if method == 'notifications/initialized' or req_id is None and str(method).startswith('notifications/'):
        return None

    def ok(result: dict) -> dict:
        return {'jsonrpc': '2.0', 'id': req_id, 'result': result}

    def err(code: int, message: str) -> dict:
        return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': code, 'message': message}}

    if method == 'initialize':
        client_ver = params.get('protocolVersion') or PROTOCOL_VERSION
        return ok({
            'protocolVersion': client_ver,
            'capabilities': {
                'tools': {},
                'prompts': {},
                'resources': {},
            },
            'serverInfo': {'name': 'get-qa-d', 'version': __version__},
        })

    if method == 'ping':
        return ok({})

    if method == 'tools/list':
        return ok({'tools': TOOLS})

    if method == 'tools/call':
        tool_name = params.get('name')
        tool_args = params.get('arguments') or {}
        try:
            data = _call_tool(tool_name, tool_args)
            return ok({
                'content': [{'type': 'text', 'text': json.dumps(data, ensure_ascii=False, indent=2)}],
                'isError': False,
            })
        except (ValueError, KeyError, TypeError, OSError, PermissionError, RuntimeError) as exc:
            return ok({
                'content': [{'type': 'text', 'text': f"Get QA'd error: {exc}"}],
                'isError': True,
            })

    if method == 'prompts/list':
        return ok({'prompts': PROMPTS})

    if method == 'prompts/get':
        pname = params.get('name')
        pargs = params.get('arguments') or {}
        if pname == 'qad_full_audit':
            text = (
                f"Run a zero-key Get QA'd Full audit at state_path={pargs.get('state_path', 'full_run.json')}.\n"
                f"Focus: {pargs.get('goal', 'analyze changes and expose highest-risk edge cases')}.\n\n"
                + WORKFLOW_GUIDE
            )
            return ok({'messages': [{'role': 'user', 'content': {'type': 'text', 'text': text}}]})
        if pname == 'qad_lite_redteam':
            text = (
                f"Execute sandbox spec {pargs.get('spec_path', 'sandbox.json')} via qad_sandbox_run, "
                f"then feed anomalies into Lite session {pargs.get('session_path', 'session.json')} "
                "using qad_lite_prepare and qad_lite_commit to produce targeted adversarial follow-ups.\n\n"
                + WORKFLOW_GUIDE
            )
            return ok({'messages': [{'role': 'user', 'content': {'type': 'text', 'text': text}}]})
        return err(-32602, f'Unknown prompt: {pname}')

    if method == 'resources/list':
        return ok({'resources': RESOURCES})

    if method == 'resources/read':
        uri = params.get('uri')
        mapping = {
            'qad://system': ('text/plain', SYSTEM),
            'qad://schema': ('text/plain', SCHEMA),
            'qad://workflow': ('text/markdown', WORKFLOW_GUIDE),
        }
        if uri not in mapping:
            return err(-32602, f'Unknown resource URI: {uri}')
        mime, body = mapping[uri]
        return ok({'contents': [{'uri': uri, 'mimeType': mime, 'text': body}]})

    return err(-32601, f'Method not found: {method}')


def _read_message(stream) -> tuple[dict | None, str]:
    """Read one JSON-RPC message, supporting both newline-delimited JSON and Content-Length framing."""
    while True:
        line = stream.readline()
        if not line:
            return None, 'ndjson'
        if line in (b'\r\n', b'\n'):
            continue
        if line.lower().startswith(b'content-length:'):
            length = int(line.split(b':', 1)[1].strip())
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b'\r\n', b'\n'):
                    break
            body = stream.read(length)
            return json.loads(body.decode('utf-8')), 'lsp'
        return json.loads(line.decode('utf-8')), 'ndjson'


def _write_message(stream, payload: dict, framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    if framing == 'lsp':
        header = f'Content-Length: {len(encoded)}\r\n\r\n'.encode('ascii')
        stream.write(header + encoded)
    else:
        stream.write(encoded + b'\n')
    stream.flush()


def run_stdio(stdin=None, stdout=None) -> int:
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    while True:
        try:
            msg, framing = _read_message(in_stream)
        except (ValueError, UnicodeDecodeError) as exc:
            _write_message(out_stream, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': str(exc)}}, 'ndjson')
            continue
        if msg is None:
            return 0
        response = handle_message(msg)
        if response is not None:
            _write_message(out_stream, response, framing)
