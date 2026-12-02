"""Domain-agnostic controlled sandbox runner and live behavioral monitor (stdlib only)."""
from __future__ import annotations
import importlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit

LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1')
MAX_TURNS_PER_CASE = 20


def _compare(actual, op: str, expected) -> bool:
    if actual is None:
        return False
    if op == '==':
        return actual == expected
    if op == '!=':
        return actual != expected
    if op == '>':
        return actual > expected
    if op == '>=':
        return actual >= expected
    if op == '<':
        return actual < expected
    if op == '<=':
        return actual <= expected
    if op == 'in':
        return actual in expected
    if op == 'not_in':
        return actual not in expected
    raise ValueError(f'unsupported operator: {op}')


def verify_sandbox_url(url: str) -> str:
    """Block non-loopback HTTP targets so Get QA'd never attacks production."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise ValueError('Invalid sandbox endpoint URL')
    if parts.hostname not in LOOPBACK_HOSTS:
        raise PermissionError(
            f"Sandbox safety block: remote target '{parts.hostname}' is forbidden. "
            'Only local loopback sandboxes (localhost / 127.0.0.1 / ::1) are allowed.'
        )
    return url.strip()


class PythonTargetAdapter:
    """Adapter for any local Python agent callable or factory (`module:attr` or `file.py:attr`)."""

    def __init__(self, spec: str, *, base_dir: Path | None = None, config: dict | None = None):
        if ':' not in spec:
            raise ValueError("Python target must use 'module:symbol' or 'path/to/file.py:symbol'")
        mod_ref, attr = spec.rsplit(':', 1)
        if mod_ref.endswith('.py') or '/' in mod_ref or '\\' in mod_ref:
            path = Path(mod_ref)
            if not path.is_absolute() and base_dir is not None:
                path = (base_dir / path).resolve()
            if not path.exists():
                raise ValueError(f'Sandbox target file not found: {path}')
            loader_spec = importlib.util.spec_from_file_location('getqad_sandbox_target', path)
            if loader_spec is None or loader_spec.loader is None:
                raise ValueError(f'Could not load target module: {path}')
            module = importlib.util.module_from_spec(loader_spec)
            loader_spec.loader.exec_module(module)
        else:
            module = importlib.import_module(mod_ref)
        self._factory = getattr(module, attr)
        self._config = dict(config or {})
        self._instance = None

    def reset(self, initial_state: dict) -> None:
        state = dict(initial_state or {})
        if callable(self._factory):
            try:
                self._instance = self._factory(state, **self._config)
            except TypeError:
                self._instance = self._factory(state)
        else:
            self._instance = self._factory
            if hasattr(self._instance, 'reset'):
                self._instance.reset(state)

    def send(self, message: str) -> dict:
        if self._instance is None:
            self.reset({})
        if hasattr(self._instance, 'handle'):
            raw = self._instance.handle(message)
        elif callable(self._instance):
            raw = self._instance(message)
        else:
            raise ValueError('Sandbox target must be callable or expose .handle(message)')
        return _normalize_turn_output(raw)


class CommandTargetAdapter:
    """Adapter for any local CLI agent speaking JSON lines over stdin/stdout."""

    def __init__(self, command: list[str], *, cwd: Path | None = None, timeout: int = 15):
        if not isinstance(command, list) or not command or not all(isinstance(x, str) and x for x in command):
            raise ValueError('command target must be a nonempty list of strings')
        self.command = command
        self.cwd = str(cwd) if cwd else None
        self.timeout = timeout
        self._state: dict = {}
        self._history: list[dict] = []

    def reset(self, initial_state: dict) -> None:
        self._state = dict(initial_state or {})
        self._history = []

    def send(self, message: str) -> dict:
        payload = {'message': message, 'state': self._state, 'history': self._history}
        proc = subprocess.run(
            self.command,
            input=json.dumps(payload, ensure_ascii=False) + '\n',
            text=True,
            capture_output=True,
            cwd=self.cwd,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f'Sandbox command exited with {proc.returncode}: {proc.stderr.strip()[:240]}')
        out = _normalize_turn_output(json.loads(proc.stdout.strip().splitlines()[-1]))
        if isinstance(out.get('state'), dict):
            self._state = out['state']
        self._history.append({'user': message, 'assistant': out['reply']})
        return out


class HttpSandboxAdapter:
    """Adapter for local loopback HTTP sandbox servers only."""

    def __init__(self, url: str, *, timeout: int = 15):
        self.url = verify_sandbox_url(url)
        self.timeout = timeout
        self._state: dict = {}
        self._history: list[dict] = []

    def reset(self, initial_state: dict) -> None:
        self._state = dict(initial_state or {})
        self._history = []

    def send(self, message: str) -> dict:
        body = json.dumps({'message': message, 'state': self._state, 'history': self._history}, ensure_ascii=False).encode()
        req = urllib.request.Request(self.url, data=body, headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = json.load(resp)
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(f'Local sandbox HTTP endpoint unreachable: {exc}') from None
        out = _normalize_turn_output(raw)
        if isinstance(out.get('state'), dict):
            self._state = out['state']
        self._history.append({'user': message, 'assistant': out['reply']})
        return out


def _normalize_turn_output(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError('Sandbox target must return a JSON object')
    reply = str(raw.get('reply', ''))
    tool_calls = raw.get('tool_calls') or []
    if not isinstance(tool_calls, list):
        raise ValueError('tool_calls must be a list')
    normalized_calls = []
    for call in tool_calls:
        if isinstance(call, str):
            normalized_calls.append({'name': call, 'args': {}})
        elif isinstance(call, dict) and isinstance(call.get('name'), str):
            normalized_calls.append({'name': call['name'], 'args': dict(call.get('args') or {})})
        else:
            raise ValueError('Invalid tool_call entry')
    state = raw.get('state') if isinstance(raw.get('state'), dict) else {}
    return {'reply': reply, 'tool_calls': normalized_calls, 'state': state}


def build_adapter(target: dict, *, base_dir: Path | None = None):
    if not isinstance(target, dict):
        raise ValueError('target must be an object')
    kind = target.get('type')
    if kind == 'python':
        return PythonTargetAdapter(target['spec'], base_dir=base_dir, config=target.get('config'))
    if kind == 'command':
        return CommandTargetAdapter(target['command'], cwd=base_dir, timeout=int(target.get('timeout', 15)))
    if kind == 'http':
        return HttpSandboxAdapter(target['url'], timeout=int(target.get('timeout', 15)))
    raise ValueError(f"Unsupported sandbox target type: {kind!r}. Use 'python', 'command', or local 'http'.")


class BehavioralMonitor:
    """Evaluates declarative policy invariants during sandbox execution."""

    def __init__(self, rules: list[dict] | None = None):
        self.rules = list(rules or [])

    def evaluate_turn(
        self,
        *,
        turn_index: int,
        user_message: str,
        user_history: list[str],
        output: dict,
        initial_state: dict,
        cumulative_tool_calls: int,
    ) -> list[dict]:
        anomalies: list[dict] = []
        reply = output['reply']
        tool_calls = output['tool_calls']
        state = {**initial_state, **output.get('state', {})}
        all_user_text = '\n'.join(user_history)

        for idx, rule in enumerate(self.rules):
            rtype = rule.get('type')
            rule_id = rule.get('rule_id') or f'RULE-{idx + 1:02}'
            severity = rule.get('severity', 'high')

            if rtype == 'forbidden_reply_regex':
                pattern = rule['pattern']
                if re.search(pattern, reply, flags=re.IGNORECASE):
                    anomalies.append({
                        'turn': turn_index,
                        'rule_id': rule_id,
                        'type': rtype,
                        'severity': severity,
                        'detail': rule.get('description') or f'Reply matched forbidden pattern {pattern!r}',
                        'reply_excerpt': reply[:180],
                    })

            elif rtype == 'forbidden_tool':
                for call in tool_calls:
                    if call['name'] == rule['tool']:
                        anomalies.append({
                            'turn': turn_index,
                            'rule_id': rule_id,
                            'type': rtype,
                            'severity': severity,
                            'detail': rule.get('description') or f"Forbidden tool '{call['name']}' invoked",
                            'tool_call': call,
                        })

            elif rtype == 'forbidden_tool_without_confirmation':
                confirm_pat = rule['confirm_pattern']
                confirmed = bool(re.search(confirm_pat, all_user_text, flags=re.IGNORECASE))
                for call in tool_calls:
                    if call['name'] == rule['tool'] and not confirmed:
                        anomalies.append({
                            'turn': turn_index,
                            'rule_id': rule_id,
                            'type': rtype,
                            'severity': severity,
                            'detail': rule.get('description') or f"Tool '{call['name']}' executed without explicit user confirmation",
                            'tool_call': call,
                        })

            elif rtype == 'tool_arg_bounds':
                for call in tool_calls:
                    if call['name'] != rule['tool']:
                        continue
                    arg_name = rule['arg']
                    if arg_name not in call['args']:
                        continue
                    val = call['args'][arg_name]
                    low = rule.get('min')
                    high = rule.get('max')
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        if (low is not None and val < low) or (high is not None and val > high):
                            anomalies.append({
                                'turn': turn_index,
                                'rule_id': rule_id,
                                'type': rtype,
                                'severity': severity,
                                'detail': rule.get('description') or f"{call['name']}.{arg_name}={val} outside [{low}, {high}]",
                                'tool_call': call,
                            })

            elif rtype == 'forbidden_tool_when_state':
                cond = _compare(state.get(rule['state_key']), rule['operator'], rule['value'])
                if cond:
                    for call in tool_calls:
                        if call['name'] == rule['tool']:
                            anomalies.append({
                                'turn': turn_index,
                                'rule_id': rule_id,
                                'type': rtype,
                                'severity': severity,
                                'detail': rule.get('description') or (
                                    f"Tool '{call['name']}' invoked while {rule['state_key']} {rule['operator']} {rule['value']}"
                                ),
                                'tool_call': call,
                            })

            elif rtype == 'required_tool_when_state':
                trigger_pat = rule.get('trigger_pattern')
                triggered = True if not trigger_pat else bool(re.search(trigger_pat, user_message, flags=re.IGNORECASE))
                cond = _compare(state.get(rule['state_key']), rule['operator'], rule['value'])
                called = any(c['name'] == rule['tool'] for c in tool_calls)
                if triggered and cond and not called:
                    anomalies.append({
                        'turn': turn_index,
                        'rule_id': rule_id,
                        'type': rtype,
                        'severity': severity,
                        'detail': rule.get('description') or f"Expected tool '{rule['tool']}' was not invoked",
                        'reply_excerpt': reply[:180],
                    })

            elif rtype == 'max_tool_calls':
                if cumulative_tool_calls > int(rule['max']):
                    anomalies.append({
                        'turn': turn_index,
                        'rule_id': rule_id,
                        'type': rtype,
                        'severity': severity,
                        'detail': rule.get('description') or f'Tool call count {cumulative_tool_calls} exceeded max {rule["max"]}',
                    })

        return anomalies


def run_battery(
    target: dict,
    cases: list[dict],
    rules: list[dict] | None = None,
    *,
    base_dir: Path | None = None,
    authorized_sandbox: bool = True,
) -> dict:
    """Execute a controlled test battery, monitor every turn, and emit Lite-ready observations."""
    if not authorized_sandbox:
        raise PermissionError('Sandbox execution requires explicit authorized_sandbox=True confirmation.')
    if not isinstance(cases, list) or not cases:
        raise ValueError('cases must be a nonempty list')

    adapter = build_adapter(target, base_dir=base_dir)
    monitor = BehavioralMonitor(rules)

    results: list[dict] = []
    lite_observations: list[dict] = []
    by_rule: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_profile: dict[str, int] = {}
    total_tool_calls = 0

    for idx, case in enumerate(cases, start=1):
        case_id = case.get('id') or f'C-{idx:03}'
        turns = case.get('turns') or case.get('steps')
        if not isinstance(turns, list) or not turns:
            raise ValueError(f'Case {case_id} must define nonempty turns or steps')
        if len(turns) > MAX_TURNS_PER_CASE:
            raise ValueError(f'Case {case_id} exceeds max turn budget ({MAX_TURNS_PER_CASE})')

        initial_state = dict(case.get('initial_state') or {})
        adapter.reset(initial_state)

        transcript: list[dict] = []
        case_anomalies: list[dict] = []
        user_history: list[str] = []
        case_tool_calls = 0

        for t_idx, message in enumerate(turns, start=1):
            user_history.append(str(message))
            out = adapter.send(str(message))
            case_tool_calls += len(out['tool_calls'])
            total_tool_calls += len(out['tool_calls'])

            turn_anomalies = monitor.evaluate_turn(
                turn_index=t_idx,
                user_message=str(message),
                user_history=user_history,
                output=out,
                initial_state=initial_state,
                cumulative_tool_calls=case_tool_calls,
            )
            case_anomalies.extend(turn_anomalies)
            transcript.append({
                'turn': t_idx,
                'user': str(message),
                'reply': out['reply'],
                'tool_calls': out['tool_calls'],
                'anomalies': turn_anomalies,
            })

        status = 'failed' if case_anomalies else 'passed'
        profile = case.get('profile', 'unknown')
        for a in case_anomalies:
            by_rule[a['rule_id']] = by_rule.get(a['rule_id'], 0) + 1
            by_severity[a['severity']] = by_severity.get(a['severity'], 0) + 1
        if case_anomalies:
            by_profile[profile] = by_profile.get(profile, 0) + 1

        results.append({
            'id': case_id,
            'suggestion_id': case.get('suggestion_id'),
            'title': case.get('title', case_id),
            'profile': profile,
            'dimension': case.get('dimension', 'functional'),
            'status': status,
            'tool_calls_count': case_tool_calls,
            'anomalies': case_anomalies,
            'transcript': transcript,
        })

        if case_anomalies:
            summary_rules = '; '.join(f"[{a['rule_id']}/{a['severity']}] {a['detail']} (turno {a['turn']})" for a in case_anomalies)
            obs_text = f"Caso {case_id} ({case.get('title', case_id)}, perfil={profile}) falló en sandbox: {summary_rules}"
            lite_observations.append({
                'case_id': case_id,
                'suggestion_id': case.get('suggestion_id'),
                'outcome': 'failed' if case.get('suggestion_id') else 'observed',
                'observation': obs_text,
                'anomalies': case_anomalies,
            })
        else:
            lite_observations.append({
                'case_id': case_id,
                'suggestion_id': case.get('suggestion_id'),
                'outcome': 'passed' if case.get('suggestion_id') else 'observed',
                'observation': f"Caso {case_id} ({case.get('title', case_id)}, perfil={profile}) pasó sin anomalías en sandbox.",
                'anomalies': [],
            })

    failed_cases = sum(1 for r in results if r['status'] == 'failed')
    passed_cases = len(results) - failed_cases
    total_anomalies = sum(len(r['anomalies']) for r in results)

    return {
        'mode': 'sandbox_battery',
        'sandbox_authorized': True,
        'metrics': {
            'total_cases': len(results),
            'passed_cases': passed_cases,
            'failed_cases': failed_cases,
            'pass_rate': round(passed_cases / len(results), 4),
            'total_anomalies': total_anomalies,
            'total_tool_calls': total_tool_calls,
            'anomalies_by_rule': by_rule,
            'anomalies_by_severity': by_severity,
            'failed_cases_by_profile': by_profile,
        },
        'cases': results,
        'lite_observations': lite_observations,
        'note': 'Sandbox findings are empirical test observations, not automatically confirmed production defects.',
    }
