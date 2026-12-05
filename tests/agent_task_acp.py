# Fake ACP server: no model or network calls. Launched by the real plugin.
import json
import os
import sys
import time

assert os.getcwd() == os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE']

scenario = os.environ.get('ACP_SCENARIO', '')
agent = os.environ.get('AGENT_CONFIG_ACP_AGENT')
if '--cli' in sys.argv:
    with open(os.environ['TASK_BASE'] + '/terminal', 'w') as stream:
        json.dump(dict(args=sys.argv[1:], cwd=os.getcwd()), stream)
    sys.exit(1 if scenario == 'login-failure' else 0)
pending_prompt, cancellations, authentications = None, 0, 0
session_id = 'previous'

for line in sys.stdin:
    request = json.loads(line)
    method = request.get('method')
    with open(os.environ['TASK_BASE'] + '/acp.log', 'a') as stream:
        stream.write(json.dumps(request) + '\n')
    params = request.get('params', {})
    if method == 'initialize':
        methods = []
        if scenario != 'login-unsupported':
            if agent == 'bob':
                methods = [dict(id='sso', name='Log in with SSO')]
            elif agent == 'codex' and scenario.startswith('login'):
                methods = [dict(id='chat-gpt', name='ChatGPT')]
            elif agent in ('claude', 'claude_code') and params['clientCapabilities'].get('auth', {}).get('terminal') is True:
                methods = [dict(id='claude-login', name='Log in with Claude', type='terminal', args=['--cli'])] if scenario == 'login-remote' else [
                    dict(id='claude-ai-login', name='Claude Subscription', type='terminal', args=['--cli', 'auth', 'login', '--claudeai']),
                    dict(id='console-login', name='Anthropic Console', type='terminal', args=['--cli', 'auth', 'login', '--console'])]
        result = dict(protocolVersion=1, agentCapabilities=dict(loadSession=True, sessionCapabilities=dict(list={})),
                      authMethods=methods)
    elif method == 'authenticate':
        assert params == dict(methodId='sso' if agent == 'bob' else 'chat-gpt')
        assert agent in ('bob', 'codex'), 'Claude terminal methods must not use authenticate RPC'
        authentications += 1
        if scenario == 'login-failure' and (agent == 'bob' or authentications == 2):
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='Authentication failed'))), flush=True)
            continue
        result = {}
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
        scenario = os.environ.get('ACP_SCENARIO')
        assert scenario in ('new', 'reset', 'reset-failure')
        if scenario == 'reset-failure':
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='reset failed'))), flush=True)
            continue
        session_id = 'first' if scenario == 'new' else 'fresh'
        result = dict(sessionId=session_id)
    elif method == 'session/load':
        if os.environ.get('ACP_SCENARIO') == 'load-failure':
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='load failed'))), flush=True)
            continue
        assert params['sessionId'] == session_id
        assert params['cwd'] == os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE']
        for kind, text in (('user_message_chunk', 'Previous workspace question'),
                           ('agent_message_chunk', 'Previous workspace answer')):
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId='previous', update=dict(sessionUpdate=kind, content=dict(type='text', text=text))))), flush=True)
        result = {}
    elif method == 'session/prompt':
        assert params['sessionId'] == session_id
        text = '\n'.join(part['text'] for part in params['prompt'])
        with open(os.environ['TASK_LOG'], 'w') as stream:
            json.dump(text, stream)
        if scenario == 'input-protection':
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk',
                                                content=dict(type='text', text='New protected answer'))))), flush=True)
        if scenario == 'prompt-error':
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='prompt failed'))), flush=True)
            continue
        if scenario == 'activity':
            for index, text in enumerate(('\n'.join('output ' + str(i) for i in range(80)), '\nSecond output', '\nThird output')):
                if index:
                    deadline = time.monotonic() + 8
                    while not os.path.exists(os.environ['TASK_BASE'] + '/continue-' + str(index)):
                        if time.monotonic() > deadline:
                            raise AssertionError('UI did not request next output')
                        time.sleep(0.01)
                print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                    sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=text))))), flush=True)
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
