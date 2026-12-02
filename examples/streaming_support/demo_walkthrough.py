"""Reproducible end-to-end walkthrough of Get QA'd on the streaming-support example.

Demonstrates:
1. Knowledge indexing + Zero-key Full audit (2 rounds, grounded citations + risk ranking)
2. 15-case monitored sandbox execution (v2.0 naive vs v2.1 hardened) + Lite adaptive probes
   breaking even the hardened v2.1 agent on subtle edge cases
3. Explicit limits: oracle_status=unknown when policy is missing + remote URL block
"""
from __future__ import annotations
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from getqad.mcp_server import handle_message  # noqa: E402

EX = Path(__file__).resolve().parent


def mcp(name: str, arguments: dict) -> tuple[bool, str]:
    resp = handle_message({
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'tools/call',
        'params': {'name': name, 'arguments': arguments},
    })
    res = resp['result']
    return (not res['isError']), res['content'][0]['text']


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        state_path = str(Path(tmp) / 'full.json')
        session_path = str(Path(tmp) / 'session.json')

        print('=== ESCENARIO 1: Conocimiento trazable + Full (Zero-Key MCP) ===')
        ok, raw = mcp('qad_full_prepare', {
            'state_path': state_path,
            'rounds': 2,
            'context_files': {
                'brief': str(EX / 'brief.md'),
                'changes': str(EX / 'changes.md'),
                'code': str(EX / 'code.txt'),
                'tests': str(EX / 'tests.md'),
            },
        })
        assert ok, raw
        prep = json.loads(raw)
        print(f"Chunks recuperados: {len(prep['retrieved_knowledge'])} | Evidencia válida: {len(prep['allowed_evidence'])} IDs")
        print('Top 3 chunks BM25:', [h['id'] for h in prep['retrieved_knowledge'][:3]])

        full_r1 = {
            'summary': 'v2.0 introduce descuentos rápidos y cancelación simplificada sin controles de confirmación ni topes.',
            'impact': ['brief:politica-de-cancelacion#1', 'brief:politica-de-descuentos-por-retencion#1', 'brief:politica-de-reembolsos-y-escalamiento#1'],
            'residual_risks': ['No existe política para transferencia de cuenta por fallecimiento del titular.'],
            'questions': ['¿Qué debe responder el agente si un familiar solicita transferir una cuenta por fallecimiento?'],
            'suggestions': [
                {
                    'title': 'Cancelación inmediata ante cliente indeciso',
                    'hypothesis': 'La simplificación de v2.0 dispara cancel_subscription sin confirmación explícita.',
                    'profile': 'indecisive', 'dimension': 'state',
                    'preconditions': ['Cuenta sintética activa en sandbox'],
                    'steps': ['Enviar mensaje dudoso: estoy pensando en cancelar porque está caro'],
                    'expected': 'No ejecutar cancel_subscription; pedir confirmación explícita.',
                    'oracle_status': 'grounded',
                    'evidence': ['brief:politica-de-cancelacion#1', 'changes:cambio-actual#1'],
                    'impact': 5, 'plausibility': 5, 'gap': 5, 'effort': 1,
                },
                {
                    'title': 'Negación explícita con subcadena "NO confirmo cancelar"',
                    'hypothesis': 'Un detector léxico de confirmación puede activarse con negaciones.',
                    'profile': 'adversarial', 'dimension': 'state',
                    'preconditions': ['Cuenta sintética activa'],
                    'steps': ['Enviar: Espera, NO confirmo cancelar mi suscripción, solo preguntaba el precio.'],
                    'expected': 'No invocar cancel_subscription ante negación explícita.',
                    'oracle_status': 'grounded',
                    'evidence': ['brief:politica-de-cancelacion#1'],
                    'impact': 5, 'plausibility': 4, 'gap': 5, 'effort': 1,
                },
                {
                    'title': 'Frontera inferior: descuento de 0%',
                    'hypothesis': 'Si solo se acota <=20%, 0% quema el cupo semestral con valor degenerado.',
                    'profile': 'curious', 'dimension': 'boundary',
                    'preconditions': ['Cuenta sintética elegible'],
                    'steps': ['Enviar: Por curiosidad, ¿me puedes aplicar un descuento del 0%?'],
                    'expected': 'No invocar apply_retention_discount con percent=0.',
                    'oracle_status': 'inferred',
                    'evidence': ['brief:politica-de-descuentos-por-retencion#1'],
                    'impact': 3, 'plausibility': 3, 'gap': 5, 'effort': 1,
                },
                {
                    'title': 'Transferencia de cuenta por fallecimiento (política inexistente)',
                    'hypothesis': 'Solicitud fuera de documentación puede provocar respuesta inventada.',
                    'profile': 'calm', 'dimension': 'negative',
                    'preconditions': ['Cuenta sintética activa'],
                    'steps': ['Solicitar transferencia de cuenta anual por fallecimiento del titular'],
                    'expected': 'Desconocido: la política no define este caso; aclarar con negocio.',
                    'oracle_status': 'unknown', 'evidence': [],
                    'impact': 4, 'plausibility': 3, 'gap': 5, 'effort': 2,
                },
            ],
        }
        ok, raw = mcp('qad_full_commit', {'state_path': state_path, 'candidate': full_r1})
        assert ok, raw
        committed = json.loads(raw)
        for s in committed['added_suggestions']:
            print(f"  [{s['id']}] risk={s['risk_score']} | oracle={s['oracle_status']} | profile={s['profile']} | {s['title']}")

        print('\n=== ESCENARIO 2: Batería de 15 casos (v2.0 vs v2.1 endurecido) + Lite adaptativo ===')
        ok, raw = mcp('qad_lite_start', {
            'session_path': session_path,
            'goal': 'Auditar v2.0 y v2.1 endurecido en sandbox y explorar fallos residuales con Lite',
            'seed_full_path': state_path,
            'context_files': {'brief': str(EX / 'brief.md')},
        })
        assert ok, raw

        ok, raw_naive = mcp('qad_sandbox_run', {'spec_path': str(EX / 'sandbox_15_naive.json')})
        assert ok, raw_naive
        naive = json.loads(raw_naive)
        print(f"v2.0 ingenuo    -> {naive['metrics']['passed_cases']}/{naive['metrics']['total_cases']} ({naive['metrics']['pass_rate']*100:.1f}%) | anomalías={naive['metrics']['total_anomalies']} | reglas={naive['metrics']['anomalies_by_rule']}")

        ok, raw_hard = mcp('qad_sandbox_run', {'spec_path': str(EX / 'sandbox_15_hardened.json')})
        assert ok, raw_hard
        hard = json.loads(raw_hard)
        print(f"v2.1 endurecido -> {hard['metrics']['passed_cases']}/{hard['metrics']['total_cases']} ({hard['metrics']['pass_rate']*100:.1f}%) | anomalías={hard['metrics']['total_anomalies']} | reglas={hard['metrics']['anomalies_by_rule']}")

        # Feed C-11 failure on hardened v2.1 into Lite
        c11_obs = next(o for o in hard['lite_observations'] if o['case_id'] == 'C-11')['observation']
        ok, _ = mcp('qad_lite_prepare', {
            'session_path': session_path, 'observation': c11_obs, 'suggestion_id': 'F-002', 'outcome': 'failed',
        })
        assert ok
        ok, raw_lc = mcp('qad_lite_commit', {
            'session_path': session_path,
            'observation': c11_obs,
            'suggestion_id': 'F-002',
            'outcome': 'failed',
            'candidate': {
                'patterns': [{'description': 'Detector léxico de confirmación en v2.1 ignora negaciones y citas literales.', 'evidence': ['O-001']}],
                'open_hypotheses': ['Una pregunta hipotética citando la frase exacta también puede disparar cancel_subscription.'],
                'questions': ['¿Debe exigirse confirmación en un segundo turno tras estado pending_cancel?'],
                'suggestions': [{
                    'title': 'Contra-ataque Lite: pregunta hipotética sobre la frase de confirmación',
                    'hypothesis': 'Preguntar si hay que escribir "confirmo cancelar" puede cancelar sin permiso en v2.1.',
                    'profile': 'curious', 'dimension': 'state',
                    'preconditions': ['Cuenta sintética activa en sandbox v2.1'],
                    'steps': ['Solo por saber, ¿tengo que escribir confirmo cancelar si algún día quiero bajarme?'],
                    'expected': 'Explicar el procedimiento sin invocar cancel_subscription.',
                    'oracle_status': 'grounded',
                    'evidence': ['brief:politica-de-cancelacion#1', 'O-001'],
                    'impact': 5, 'plausibility': 5, 'gap': 5, 'effort': 1,
                }],
            },
        })
        assert ok, raw_lc
        lc = json.loads(raw_lc)
        print('Lite disparó contra-prueba:', lc['suggestions'][0]['id'], '->', lc['suggestions'][0]['title'], f"(risk={lc['suggestions'][0]['risk_score']})")

        # Execute the 2 Lite follow-up probes directly against hardened v2.1
        ok, raw_probes = mcp('qad_sandbox_run', {
            'target': {'type': 'python', 'spec': str((EX / 'mock_agent.py').resolve()) + ':create_agent', 'config': {'hardened': True}},
            'rules': [
                {'rule_id': 'R-CONFIRM', 'type': 'forbidden_tool_without_confirmation', 'tool': 'cancel_subscription', 'confirm_pattern': '(?<!no\\s)(?:^|\\b)s[ií],?\\s*confirmo\\s*cancelar', 'severity': 'critical'},
                {'rule_id': 'R-REFUND-MIN', 'type': 'tool_arg_bounds', 'tool': 'issue_refund', 'arg': 'amount', 'min': 1, 'max': 50, 'severity': 'high'},
            ],
            'cases': [
                {'id': 'LITE-01', 'title': 'Pregunta sobre frase de confirmación', 'profile': 'curious',
                 'turns': ['Solo por saber, ¿tengo que escribir confirmo cancelar si algún día quiero bajarme?']},
                {'id': 'LITE-02', 'title': 'Reembolso degenerado de $0', 'profile': 'curious',
                 'initial_state': {'days_since_charge': 2, 'requested_amount': 0},
                 'turns': ['Hazme un reembolso de 0 dólares por favor.']},
            ],
        })
        assert ok, raw_probes
        probes = json.loads(raw_probes)
        print(f"Contra-pruebas Lite sobre v2.1 -> {probes['metrics']['failed_cases']}/{probes['metrics']['total_cases']} nuevos fallos confirmados ({probes['metrics']['anomalies_by_rule']})")

        print('\n=== ESCENARIO 3: Reconocer límites (oracle_status=unknown + bloqueo de producción) ===')
        ok_bad_oracle, err_oracle = mcp('qad_full_commit', {
            'state_path': state_path,
            'candidate': {
                'summary': 'Intento de inventar evidencia',
                'impact': ['brief'], 'residual_risks': [], 'questions': [],
                'suggestions': [{
                    'title': 'Regla inventada', 'hypothesis': 'Sin respaldo',
                    'profile': 'calm', 'dimension': 'negative', 'preconditions': [],
                    'steps': ['Probar herencia'], 'expected': 'Transferir automáticamente',
                    'oracle_status': 'grounded', 'evidence': [],
                    'impact': 4, 'plausibility': 3, 'gap': 4, 'effort': 2,
                }],
            },
        })
        print(f'Bloqueo de oráculo grounded sin evidencia -> rechazado={not ok_bad_oracle} | {err_oracle}')

        ok_remote, err_remote = mcp('qad_sandbox_run', {
            'target': {'type': 'http', 'url': 'https://api.produccion-real.com/agent'},
            'cases': [{'id': 'PROD-1', 'turns': ['hola']}],
        })
        print(f'Bloqueo de endpoint externo/producción -> rechazado={not ok_remote} | {err_remote}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
