"""Small Responses API adapter; never persists credentials or raw HTTP errors."""
import ast
import copy
import base64
import http.client
import json
import os
from urllib.parse import urlsplit
from pathlib import Path
from .timing import measure


def text(value):
    return {'type': 'input_text', 'text': value}


def image(path):
    p = Path(path)
    mime = 'image/jpeg' if p.suffix.lower() in ['.jpg', '.jpeg'] else 'image/png'
    return {'type': 'input_image', 'image_url': 'data:' + mime + ';base64,' + base64.b64encode(p.read_bytes()).decode()}


class Client:
    def __init__(self, args):
        self.timing_path = None
        self.timing_context = {}
        self.model = args.model
        self.url = args.api_base_url.rstrip('/') + '/responses'
        self.key = os.getenv('OPENAI_API_KEY')
        if not self.key and args.credential_file:
            self.key = json.loads(Path(args.credential_file).expanduser().read_text()).get('OPENAI_API_KEY')
        if not self.key:
            raise ValueError('Set OPENAI_API_KEY or explicitly supply --credential-file')

    def ask(self, system, content, name, properties, required, tokens=5000):
        with measure(self.timing_path, 'api.' + name, **self.timing_context):
            return self._ask(system, content, name, properties, required, tokens)

    def _ask(self, system, content, name, properties, required, tokens):
        properties = copy.deepcopy(properties)
        for schema in properties.values():
            if schema.get('type') == 'array':
                schema.setdefault('items', {})
        payload = {'model': self.model, 'store': False, 'instructions': system,
                   'max_output_tokens': tokens, 'input': [{'role': 'user', 'content': content}],
                   'tools': [{'type': 'function', 'name': name, 'description': 'Return the requested structured result.',
                              'parameters': {'type': 'object', 'properties': properties, 'required': required}}],
                   'tool_choice': {'type': 'function', 'name': name}}
        url = urlsplit(self.url)
        if url.scheme not in {'https', 'http'} or not url.hostname or url.username or url.password:
            raise ValueError('Invalid model API base URL')
        connection_class = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
        connection = connection_class(url.hostname, url.port, timeout=300)
        try:
            connection.request('POST', url.path + ('?' + url.query if url.query else ''), json.dumps(payload).encode(),
                               {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.key,
                                'User-Agent': 'VIGA-GWM/1.0'})
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f'Model API HTTP {response.status}; response omitted to avoid logging credentials')
            result = json.load(response)
        finally:
            connection.close()
        calls = [v for v in result.get('output', []) if v.get('type') == 'function_call' and v.get('name') == name]
        if len(calls) != 1:
            raise ValueError('Expected exactly one structured model tool call')
        value = json.loads(calls[0]['arguments'])
        if not isinstance(value, dict) or any(k not in value for k in required):
            raise ValueError('Incomplete model tool result')
        return value, result.get('usage')


def validate_code(code):
    """Catch accidental I/O in generated modeling code. Not a security sandbox."""
    tree = ast.parse(code)
    allowed = {'bpy', 'math', 'mathutils', 'numpy', 'random'}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or '']
            if any(m.split('.')[0] not in allowed for m in modules):
                raise ValueError('Generated code imports a disallowed module')
        if isinstance(node, ast.Name) and node.id in {'open', 'eval', 'exec', '__import__', 'compile', 'breakpoint'}:
            raise ValueError('Generated code contains disallowed I/O or dynamic execution')
        if isinstance(node, ast.Attribute) and (node.attr.startswith('__') or node.attr in
                {'save_as_mainfile', 'open_mainfile', 'save_mainfile', 'urlopen', 'system', 'popen'}):
            raise ValueError('Generated code contains disallowed operation')
    if not any(isinstance(v, ast.FunctionDef) and v.name == 'build_asset' for v in tree.body):
        raise ValueError('Generated code must define build_asset(target_xyz)')
