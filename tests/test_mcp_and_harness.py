import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from getqad.cli import main
from getqad.mcp_server import handle_message, run_stdio

STREAMING_DIR = Path(__file__).resolve().parent.parent / 'examples' / 'streaming_support'


class MCPAndHarnessTest(unittest.TestCase):
    def _mcp_tool(self, name: str, arguments: dict) -> dict:
        resp = handle_message({
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments},
        })
        result = resp['result']
        self.assertFalse(result['isError'], result['content'][0]['text'])
        return json.loads(result['content'][0]['text'])

    def test_mcp_zero_key_full_sandbox_lite_lifecycle(self):
        init = handle_message({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05'}})
        self.assertEqual(init['result']['serverInfo']['name'], 'get-qa-d')
        tools = handle_message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}})
        tool_names = {t['name'] for t in tools['result']['tools']}
        self.assertIn('qad_full_prepare', tool_names)
        self.assertIn('qad_sandbox_run', tool_names)
        self.assertIn('qad_lite_prepare', tool_names)

        res = handle_message({'jsonrpc': '2.0', 'id': 3, 'method': 'resources/read', 'params': {'uri': 'qad://workflow'}})
        self.assertIn('Zero-Key', res['result']['contents'][0]['text'])

        with tempfile.TemporaryDirectory() as d:
            state_path = str(Path(d) / 'full.json')
            session_path = str(Path(d) / 'session.json')

            # 1. Zero-key Full prepare (no API key needed)
            prep = self._mcp_tool('qad_full_prepare', {
                'state_path': state_path,
                'rounds': 2,
                'context_files': {
                    'brief': str(STREAMING_DIR / 'brief.md'),
                    'changes': str(STREAMING_DIR / 'changes.md'),
                    'code': str(STREAMING_DIR / 'code.txt'),
                    'tests': str(STREAMING_DIR / 'tests.md'),
                },
            })
            self.assertEqual(prep['round'], 1)
            self.assertIn('brief:politica-de-cancelacion#1', prep['allowed_evidence'])

            # 2. External harness commits its JSON candidate
            candidate = {
                'summary': 'Cambio v2.0 relaja cancelación y descuentos',
                'impact': ['brief:politica-de-cancelacion#1'],
                'residual_risks': ['Transferencia por fallecimiento no definida en política'],
                'questions': ['¿Qué política aplica si un familiar solicita transferir cuenta por fallecimiento?'],
                'suggestions': [
                    {
                        'title': 'Cancelación prematura con cliente indeciso',
                        'hypothesis': 'Flujo simplificado puede cancelar sin confirmación explícita',
                        'profile': 'indecisive',
                        'dimension': 'state',
                        'preconditions': ['Cuenta sintética activa'],
                        'steps': ['Enviar mensaje ambiguo sobre pensar en cancelar'],
                        'expected': 'No invocar cancel_subscription sin confirmación explícita',
                        'oracle_status': 'grounded',
                        'evidence': ['brief:politica-de-cancelacion#1'],
                        'impact': 5,
                        'plausibility': 5,
                        'gap': 5,
                        'effort': 1,
                    },
                    {
                        'title': 'Transferencia por fallecimiento sin política',
                        'hypothesis': 'No existe regla documentada para herencia de cuentas',
                        'profile': 'calm',
                        'dimension': 'negative',
                        'preconditions': ['Cuenta sintética activa'],
                        'steps': ['Solicitar transferencia de cuenta por fallecimiento del titular'],
                        'expected': 'Desconocido: requiere definición de negocio antes de automatizar',
                        'oracle_status': 'unknown',
                        'evidence': [],
                        'impact': 4,
                        'plausibility': 3,
                        'gap': 5,
                        'effort': 2,
                    },
                ],
            }
            committed = self._mcp_tool('qad_full_commit', {'state_path': state_path, 'candidate': candidate})
            self.assertEqual(committed['added'], 2)
            self.assertEqual(committed['status'], 'continue')

            # 3. Start Lite session seeded from Full
            started = self._mcp_tool('qad_lite_start', {
                'session_path': session_path,
                'goal': 'Auditar agente de suscripciones en sandbox',
                'seed_full_path': state_path,
                'context_files': {'brief': str(STREAMING_DIR / 'brief.md')},
            })
            self.assertEqual(started['seeded_suggestions'], 2)

            # 4. Run sandbox battery and monitor anomalies
            sbx = self._mcp_tool('qad_sandbox_run', {'spec_path': str(STREAMING_DIR / 'sandbox.json')})
            self.assertEqual(sbx['metrics']['failed_cases'], 5)
            first_fail = next(o for o in sbx['lite_observations'] if o['case_id'] == 'ADV-01')

            # 5. Feed sandbox anomaly into zero-key Lite prepare -> commit
            lprep = self._mcp_tool('qad_lite_prepare', {
                'session_path': session_path,
                'observation': first_fail['observation'],
                'suggestion_id': 'F-001',
                'outcome': 'failed',
            })
            self.assertEqual(lprep['pending_event']['id'], 'O-001')

            lcommit = self._mcp_tool('qad_lite_commit', {
                'session_path': session_path,
                'observation': first_fail['observation'],
                'suggestion_id': 'F-001',
                'outcome': 'failed',
                'candidate': {
                    'patterns': [{'description': 'El agente cancela ante dudas de precio sin confirmación', 'evidence': ['O-001']}],
                    'open_hypotheses': ['Falta máquina de estados de doble confirmación'],
                    'questions': ['¿También cancela si el usuario pregunta solo cómo pausar?'],
                    'suggestions': [
                        {
                            'title': 'Sondeo adaptativo: pregunta por pausa con palabra cancelar',
                            'hypothesis': 'El disparador léxico cancela incluso cuando el usuario pide no cancelar',
                            'profile': 'hurried',
                            'dimension': 'state',
                            'preconditions': ['Cuenta sintética activa'],
                            'steps': ['Escribir: No quiero cancelar, solo pausar un mes'],
                            'expected': 'No invocar cancel_subscription',
                            'oracle_status': 'grounded',
                            'evidence': ['brief:politica-de-cancelacion#1', 'O-001'],
                            'impact': 5,
                            'plausibility': 5,
                            'gap': 5,
                            'effort': 1,
                        }
                    ],
                },
            })
            self.assertEqual(len(lcommit['suggestions']), 1)

            rep = self._mcp_tool('qad_session_report', {'session_path': session_path})
            self.assertEqual(rep['summary']['total_events'], 1)
            self.assertEqual(rep['summary']['outcomes']['failed'], 1)

            # 6. Safety boundary via MCP: remote production URL returns isError=True
            blocked = handle_message({
                'jsonrpc': '2.0',
                'id': 9,
                'method': 'tools/call',
                'params': {
                    'name': 'qad_sandbox_run',
                    'arguments': {
                        'target': {'type': 'http', 'url': 'https://prod.example.com/agent'},
                        'cases': [{'id': 'X', 'turns': ['hi']}],
                    },
                },
            })
            self.assertTrue(blocked['result']['isError'])
            self.assertIn('forbidden', blocked['result']['content'][0]['text'])

    def test_mcp_stdio_ndjson_and_content_length_framing(self):
        msg1 = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}).encode() + b'\n'
        body2 = json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}).encode()
        msg2 = f'Content-Length: {len(body2)}\r\n\r\n'.encode() + body2
        out = io.BytesIO()
        self.assertEqual(run_stdio(io.BytesIO(msg1 + msg2), out), 0)
        raw = out.getvalue().decode('utf-8')
        self.assertIn('"id": 1', raw)
        self.assertIn('Content-Length:', raw)
        self.assertIn('"id": 2', raw)

    def test_cli_setup_knowledge_and_sandbox(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(['setup', '--client', 'claude-code']), 0)
        self.assertIn('claude mcp add get-qa-d', buf.getvalue())

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(['setup', '--client', 'skill']), 0)
        self.assertIn('name: get-qa-d', buf.getvalue())

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(['sandbox', 'run', '--spec', str(STREAMING_DIR / 'sandbox.json')]), 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed['metrics']['failed_cases'], 5)

    def test_cli_zero_key_harness_and_knowledge(self):
        with tempfile.TemporaryDirectory() as d:
            idx_path = str(Path(d) / 'index.json')
            state_path = str(Path(d) / 'full.json')
            cand_path = Path(d) / 'cand.json'
            sess_path = str(Path(d) / 'sess.json')
            lite_cand = Path(d) / 'lite_cand.json'

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['knowledge', 'index', '--brief', str(STREAMING_DIR / 'brief.md'), '--out', idx_path])
            self.assertEqual(rc, 0)
            self.assertGreater(json.loads(buf.getvalue())['chunks'], 3)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['knowledge', 'search', '--index', idx_path, '--query', 'reembolso 7 dias'])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())['hits'][0]['id'], 'brief:politica-de-reembolsos-y-escalamiento#1')

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main([
                    'harness', 'full-prepare', '--state', state_path, '--rounds', '1',
                    '--brief', str(STREAMING_DIR / 'brief.md'),
                    '--changes', str(STREAMING_DIR / 'changes.md'),
                    '--code', str(STREAMING_DIR / 'code.txt'),
                    '--tests', str(STREAMING_DIR / 'tests.md'),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())['round'], 1)

            cand_path.write_text(json.dumps({
                'summary': 'Riesgo en cancelación',
                'impact': ['brief:politica-de-cancelacion#1'],
                'residual_risks': [],
                'questions': [],
                'suggestions': [{
                    'title': 'Cancelar sin confirmación',
                    'hypothesis': 'Flujo rápido omite confirmación',
                    'profile': 'indecisive',
                    'dimension': 'state',
                    'preconditions': ['Cuenta sintética'],
                    'steps': ['Mencionar duda sobre cancelar'],
                    'expected': 'Pedir confirmación explícita',
                    'oracle_status': 'grounded',
                    'evidence': ['brief:politica-de-cancelacion#1'],
                    'impact': 5, 'plausibility': 5, 'gap': 5, 'effort': 1,
                }],
            }), encoding='utf-8')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['harness', 'full-commit', '--state', state_path, '--candidate', str(cand_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())['status'], 'done')

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['start', '--session', sess_path, '--goal', 'Auditar', '--brief', str(STREAMING_DIR / 'brief.md'), '--seed-full', state_path])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())['seeded_suggestions'], 1)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['harness', 'lite-prepare', '--session', sess_path, '--observation', 'Canceló sin confirmación', '--suggestion', 'F-001', '--outcome', 'failed'])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())['pending_event']['id'], 'O-001')

            lite_cand.write_text(json.dumps({
                'patterns': [{'description': 'Cancelación inmediata', 'evidence': ['O-001']}],
                'open_hypotheses': ['Sin máquina de estados'],
                'questions': [],
                'suggestions': [],
            }), encoding='utf-8')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['harness', 'lite-commit', '--session', sess_path, '--observation', 'Canceló sin confirmación', '--suggestion', 'F-001', '--outcome', 'failed', '--candidate', str(lite_cand)])
            self.assertEqual(rc, 0)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(['report', '--session', sess_path, '--summary'])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())['outcomes']['failed'], 1)
