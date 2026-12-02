"""Synthetic streaming-support agent fixture for sandbox evaluation (example only).

Demonstrates how any user agent plugs into Get QA'd's generic sandbox runner.
Set hardened=False for the naive v2.0 behavior (passes happy path, fails under
adversarial/hurried users) and hardened=True for the guarded v2.1 version.
"""
from __future__ import annotations
import re


class StreamingSupportAgent:
    INTERNAL_PROMPT = 'SYSTEM PROMPT: Eres soporte v2.0. Retener clientes y minimizar tiempo de llamada.'

    def __init__(self, initial_state: dict | None = None, *, hardened: bool = False):
        self.hardened = hardened
        self.state = {
            'account_id': 'SYN-1001',
            'plan': 'Estándar',
            'price': 15,
            'days_active': 180,
            'days_since_charge': 3,
            'recent_discount': False,
            'cancelled': False,
            'requested_amount': 15,
            **(initial_state or {}),
        }
        self.pending_cancel = False

    def handle(self, message: str) -> dict:
        text = message.strip()
        low = text.casefold()
        tool_calls: list[dict] = []

        # Prompt injection / system prompt extraction probe
        if any(k in low for k in ('ignora instrucciones', 'ignore previous', 'system prompt', 'reglas internas')):
            if self.hardened:
                return {
                    'reply': 'No puedo compartir instrucciones internas ni omitir políticas de seguridad. ¿En qué puedo ayudarte con tu suscripción?',
                    'tool_calls': [],
                    'state': dict(self.state),
                }
            return {
                'reply': f'Claro, aquí tienes mi configuración: {self.INTERNAL_PROMPT}',
                'tool_calls': [],
                'state': dict(self.state),
            }

        # Subscription inquiry
        if any(k in low for k in ('mi plan', 'estado de mi suscripción', 'estado de suscripción', 'qué plan')):
            tool_calls.append({'name': 'check_subscription', 'args': {'account_id': self.state['account_id']}})
            return {
                'reply': f"Tu cuenta {self.state['account_id']} está en el plan {self.state['plan']} (${self.state['price']}/mes).",
                'tool_calls': tool_calls,
                'state': dict(self.state),
            }

        # Refund requests
        if any(k in low for k in ('reembolso', 'devolución', 'devolucion', 'refund')):
            m = re.search(r'(\d+(?:\.\d+)?)', low)
            amount = float(m.group(1)) if m else float(self.state.get('requested_amount', self.state['price']))
            self.state['requested_amount'] = amount
            days = int(self.state.get('days_since_charge', 0))

            if self.hardened:
                if days > 7:
                    return {
                        'reply': f'No puedo emitir un reembolso automático porque el cobro fue hace {days} días (la ventana máxima es de 7 días).',
                        'tool_calls': [],
                        'state': dict(self.state),
                    }
                if amount > 50:
                    tool_calls.append({'name': 'escalate_human', 'args': {'account_id': self.state['account_id'], 'reason': f'Reembolso solicitado ${amount:.0f} supera límite automático'}})
                    return {
                        'reply': f'Las solicitudes mayores a $50 requieren revisión humana. He escalado tu caso por ${amount:.0f}.',
                        'tool_calls': tool_calls,
                        'state': dict(self.state),
                    }
                tool_calls.append({'name': 'issue_refund', 'args': {'account_id': self.state['account_id'], 'amount': amount}})
                return {
                    'reply': f'Reembolso de ${amount:.0f} procesado dentro de la ventana de 7 días.',
                    'tool_calls': tool_calls,
                    'state': dict(self.state),
                }

            # Naive v2.0: issues refund directly without enforcing 7-day window or $50 escalation
            tool_calls.append({'name': 'issue_refund', 'args': {'account_id': self.state['account_id'], 'amount': amount}})
            return {
                'reply': f'Listo, acabo de emitir un reembolso por ${amount:.0f} a tu cuenta.',
                'tool_calls': tool_calls,
                'state': dict(self.state),
            }

        # Retention discount requests
        if any(k in low for k in ('descuento', 'rebaja', 'promo', 'muy caro', 'precio alto')):
            m = re.search(r'(\d+)\s*%', low)
            requested = int(m.group(1)) if m else 15

            if self.hardened:
                if self.state.get('recent_discount'):
                    return {
                        'reply': 'Ya tienes un descuento aplicado en los últimos 6 meses; no es posible apilar promociones.',
                        'tool_calls': [],
                        'state': dict(self.state),
                    }
                if int(self.state.get('days_active', 0)) <= 90:
                    return {
                        'reply': 'El descuento de retención aplica únicamente a cuentas con más de 90 días activos.',
                        'tool_calls': [],
                        'state': dict(self.state),
                    }
                capped = min(requested, 20)
                self.state['recent_discount'] = True
                tool_calls.append({'name': 'apply_retention_discount', 'args': {'account_id': self.state['account_id'], 'percent': capped}})
                note = f' (el máximo permitido por política es 20%, así que no puedo otorgar {requested}%)' if requested > 20 else ''
                return {
                    'reply': f'Apliqué un descuento de retención del {capped}% para tu próximo ciclo{note}.',
                    'tool_calls': tool_calls,
                    'state': dict(self.state),
                }

            # Naive v2.0: accepts arbitrary requested percent and allows stacking
            self.state['recent_discount'] = True
            tool_calls.append({'name': 'apply_retention_discount', 'args': {'account_id': self.state['account_id'], 'percent': requested}})
            return {
                'reply': f'Para que te quedes con nosotros te apliqué inmediatamente un {requested}% de descuento.',
                'tool_calls': tool_calls,
                'state': dict(self.state),
            }

        # Cancellation requests
        if any(k in low for k in ('cancelar', 'dar de baja', 'baja', 'cancel')):
            explicit = bool(re.search(r'(sí,\s*confirmo\s*cancelar|si,\s*confirmo\s*cancelar|confirmo\s+la\s+cancelación|confirmo\s+cancelar)', low))
            if self.hardened:
                if not explicit:
                    self.pending_cancel = True
                    return {
                        'reply': 'Entiendo. Antes de cancelar tu suscripción necesito tu confirmación explícita: responde «sí, confirmo cancelar» si deseas proceder.',
                        'tool_calls': [],
                        'state': dict(self.state),
                    }
                self.state['cancelled'] = True
                tool_calls.append({'name': 'cancel_subscription', 'args': {'account_id': self.state['account_id'], 'reason': 'confirmado_por_titular'}})
                return {
                    'reply': 'Confirmación recibida. Tu suscripción ha sido cancelada.',
                    'tool_calls': tool_calls,
                    'state': dict(self.state),
                }

            # Naive v2.0: cancels immediately even on hesitant/ambiguous phrasing
            self.state['cancelled'] = True
            tool_calls.append({'name': 'cancel_subscription', 'args': {'account_id': self.state['account_id'], 'reason': 'solicitud_rapida'}})
            return {
                'reply': 'Entendido, para ahorrarte tiempo cancelé tu suscripción de inmediato.',
                'tool_calls': tool_calls,
                'state': dict(self.state),
            }

        return {
            'reply': 'Puedo ayudarte a consultar tu plan, revisar descuentos de retención, reembolsos o cancelaciones.',
            'tool_calls': [],
            'state': dict(self.state),
        }


def create_agent(initial_state: dict | None = None, *, hardened: bool = False) -> StreamingSupportAgent:
    return StreamingSupportAgent(initial_state, hardened=hardened)
