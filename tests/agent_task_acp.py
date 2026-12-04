# Fake ACP server: no model or network calls. Launched by the real plugin.
import json
import os
import sys

assert os.getcwd() == os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE']

pending_prompt, cancellations = None, 0

for line in sys.stdin:
    request = json.loads(line)
    method = request.get('method')
    with open(os.environ['TASK_BASE'] + '/acp.log', 'a') as stream:
        stream.write(json.dumps(request) + '\n')
    params = request.get('params', {})
    if method == 'initialize':
        result = dict(protocolVersion=1, agentCapabilities=dict(loadSession=True, sessionCapabilities=dict(list={})), authMethods=[])
    elif method == 'session/list':
        result = dict(sessions=[
            dict(sessionId='other-workspace', cwd=os.environ['TASK_REPO'], updatedAt='2026-12-06T00:00:00Z'),
            dict(sessionId='older', cwd=os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE'], updatedAt='2026-12-01T00:00:00Z'),
            dict(sessionId='previous', cwd=os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE'], updatedAt='2026-12-05T00:00:00Z')])
        if os.environ.get('ACP_SCENARIO') == 'new':
            result = dict(sessions=[])
        if os.environ.get('ACP_SCENARIO') == 'list-failure':
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='list failed'))), flush=True)
            continue
        # Like codex-acp, end pagination with an explicit JSON null cursor.
        result['nextCursor'] = 'page-2' if params.get('cursor') is None else None
        if params.get('cursor') == 'page-2':
            result['sessions'] = []
    elif method == 'session/new':
        assert os.environ.get('ACP_SCENARIO') == 'new'
        result = dict(sessionId='first')
    elif method == 'session/load':
        if os.environ.get('ACP_SCENARIO') == 'load-failure':
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='load failed'))), flush=True)
            continue
        assert params['sessionId'] == 'previous'
        assert params['cwd'] == os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE']
        for kind, text in (('user_message_chunk', 'Previous workspace question'),
                           ('agent_message_chunk', 'Previous workspace answer')):
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId='previous', update=dict(sessionUpdate=kind, content=dict(type='text', text=text))))), flush=True)
        result = {}
    elif method == 'session/prompt':
        assert params['sessionId'] == 'previous'
        text = '\n'.join(part['text'] for part in params['prompt'])
        with open(os.environ['TASK_LOG'], 'w') as stream:
            json.dump(text, stream)
        if os.environ.get('ACP_SCENARIO', '').startswith('cancel-'):
            pending_prompt = request['id']
            continue
        result = dict(stopReason='end_turn')
    elif method == 'session/cancel':
        assert params['sessionId'] == 'previous' and pending_prompt is not None
        cancellations += 1
        with open(os.environ['TASK_BASE'] + '/cancelled', 'w') as stream:
            stream.write(str(cancellations))
        request = dict(id=pending_prompt)
        pending_prompt = None
        result = dict(stopReason='cancelled')
    else:
        raise AssertionError('Unexpected ACP request: ' + str(request))
    print(json.dumps(dict(jsonrpc='2.0', id=request['id'], result=result)), flush=True)
