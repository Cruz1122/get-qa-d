"""Minimal OpenAI-compatible Chat Completions transport, standard library only."""
import json
import os
import urllib.request
import urllib.error
from urllib.parse import urlsplit

class ChatModel:
    def __init__(self):
        self.model=os.environ.get('GETQAD_MODEL','').strip()
        self.key=os.environ.get('GETQAD_API_KEY') or os.environ.get('OPENAI_API_KEY')
        self.base=os.environ.get('GETQAD_BASE_URL','https://api.openai.com/v1').rstrip('/')
        parts=urlsplit(self.base)
        if not self.model:
            raise ValueError('Set GETQAD_MODEL to an available chat model.')
        if parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError('Invalid GETQAD_BASE_URL')
        if parts.scheme=='http' and parts.hostname not in ('localhost','127.0.0.1','::1'):
            raise ValueError('Use HTTPS for remote providers')
        if parts.hostname=='api.openai.com' and not self.key:
            raise ValueError('Set GETQAD_API_KEY or OPENAI_API_KEY')
    def complete(self, system, data):
        payload={'model':self.model,'messages':[{'role':'system','content':system},{'role':'user','content':json.dumps(data,ensure_ascii=False)}],'response_format':{'type':'json_object'}}
        headers={'Content-Type':'application/json'}
        if self.key: headers['Authorization']='Bearer '+self.key
        req=urllib.request.Request(self.base+'/chat/completions',data=json.dumps(payload).encode(),headers=headers,method='POST')
        try:
            with urllib.request.urlopen(req,timeout=90) as response:
                result=json.load(response)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'Model provider HTTP {e.code}; check configuration, quota and model compatibility.') from None
        except (urllib.error.URLError, TimeoutError):
            raise RuntimeError('Model provider unavailable or timed out.') from None
        choice=result['choices'][0]
        if choice.get('finish_reason')!='stop':
            raise RuntimeError('Model response was incomplete or refused.')
        return json.loads(choice['message']['content'])
