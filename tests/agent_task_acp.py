# Fake ACP server: no model or network calls. Launched by the real plugin.
import json
import os
import sys
import time
from pathlib import Path

assert os.getcwd() == os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE']

scenario = os.environ.get('ACP_SCENARIO', '')
if scenario == 'worker-logs':
    assert os.environ['AGENT_CONFIG_OCP_WORKSPACE'] == os.getcwd()
    assert os.environ['AGENT_CONFIG_OCP_ADAPTER'] == 'codex'
    assert os.environ['AGENT_CONFIG_OCP_ORIGINS'].endswith('/agent-config/cockpit/origins')
agent, _, configured_model = (os.environ.get('AGENT_CONFIG_ACP_PLANNER_MODEL') or 'bob').partition(':')
if '--cli' in sys.argv:
    with open(os.environ['TASK_BASE'] + '/terminal', 'w') as stream:
        json.dump(dict(args=sys.argv[1:], cwd=os.getcwd()), stream)
    sys.exit(1 if scenario == 'login-failure' else 0)
pending_prompt, cancellations, authentications = None, 0, 0
session_id = 'previous'
new_count = 0
model, effort = 'gpt-6.1', 'high'
available_models = ('gpt-6.1', 'gpt-6.2-sol', 'gpt-6.2-astra') if agent == 'codex' else ('fixture-model',)
model_option = 'model' if agent == 'codex' else 'provider-model'
effort_option = 'effort' if agent in ('claude', 'claude_code') else 'reasoning_effort'
available_efforts = ('low', 'medium', 'high')
if effort_option == 'effort':
    available_efforts += ('default', 'xhigh', 'max')
sessions_file = os.environ['TASK_BASE'] + '/section-sessions'
repeat_recovery = scenario == 'notifications' and os.environ.get('CONTINUATION_CASE') == 'repeat'
def section_sessions():
    return json.load(open(sessions_file)) if os.path.exists(sessions_file) else []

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
        if scenario.startswith('steering-'):
            result['agentInfo'] = dict(name='@agentclientprotocol/claude-agent-acp' if agent == 'claude' else '@agentclientprotocol/codex-acp',
                                       version='0.84.0' if agent == 'claude' else '2.7.0' if scenario == 'steering-old-version' else '2.8.0')
            if scenario != 'steering-unsupported':
                result['_meta'] = dict(steering=dict(supported=True))
    elif method == '_session/steering':
        assert params['sessionId'] == session_id
        assert params['_meta'] == dict(steering=dict(idleBehavior='promptRequired'))
        assert pending_prompt is not None
        if scenario in ('steering-idle', 'steering-completion'):
            print(json.dumps(dict(jsonrpc='2.0', id=pending_prompt, result=dict(stopReason='end_turn'))), flush=True)
            pending_prompt = None
            time.sleep(0.15)  # Let the original completion callback run first.
        if scenario == 'steering-error':
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='steer failed'))), flush=True)
            continue
        if scenario == 'steering-timeout':
            time.sleep(0.2)  # Late success after the test's shortened response timeout.
        result = (dict(outcome='startedNewTurn') if scenario == 'steering-unexpected' else dict(outcome='promptRequired', reason='noRunningTurn') if scenario == 'steering-idle'
                  else dict(outcome='injected'))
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
        if os.environ.get('ACP_NEWER_SESSION'):
            result['sessions'].append(dict(sessionId='unrelated-newer', cwd=os.getcwd(), updatedAt='2026-12-09T00:00:00Z'))
        if scenario.startswith('restart-'):
            result['sessions'] += [dict(sessionId=value, cwd=os.getcwd(), updatedAt='2026-12-07T00:00:00Z') for value in section_sessions()]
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
        model, effort = 'gpt-6.1', 'high'
        scenario = os.environ.get('ACP_SCENARIO')
        assert (scenario == 'restart-resume' and os.environ.get('TASK_PLANNER_STATES')) or scenario.startswith('finish-') or scenario.startswith('section-navigation-') or scenario.startswith('clear-delegate-') or scenario.startswith('tab-') or scenario.startswith('close-plan-tabs') or scenario in ('new', 'reset', 'reset-failure', 'tabs', 'restart-create', 'notifications', 'worker-logs', 'live-input', 'actions', 'plan-scope', 'improve', 'panel-layout')
        if scenario in ('reset-failure', 'clear-delegate-failure') or os.environ.get('HANDOFF_CASE') == 'newfailure':
            if scenario == 'clear-delegate-failure':
                print(json.dumps(dict(jsonrpc='2.0', id=-999, error=dict(code=-32602, message='UNRELATED_RPC_ERROR'))), flush=True)
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='reset failed', data=dict(detail='PRIVATE_RPC_DATA')))), flush=True)
            continue
        new_count += 1
        session_id = 'first' if scenario == 'new' else 'fresh'
        if (scenario == 'restart-resume' and os.environ.get('TASK_PLANNER_STATES')) or scenario.startswith('finish-') or scenario.startswith('section-navigation-') or scenario in ('tabs', 'tab-refresh-cleanup', 'restart-create', 'notifications', 'worker-logs', 'live-input', 'actions'): session_id = 'fresh-' + str(os.getpid()) + '-' + str(new_count)
        if scenario == 'restart-create' or repeat_recovery:
            saved = section_sessions() + [session_id]
            with open(sessions_file, 'w') as stream: json.dump(saved, stream)
        result = dict(sessionId=session_id)
    elif method == 'session/load':
        if scenario == 'prompt-error':
            print(json.dumps(dict(jsonrpc='2.0', id=-999, error=dict(code=-32603, message='UNRELATED_RPC_ERROR', data=dict(details='PRIVATE_UNRELATED_DATA')))), flush=True)
        model, effort = 'gpt-6.1', 'high'
        if scenario == 'load-failure' or (scenario == 'restart-failure' and params['sessionId'] != 'previous'):
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32603, message='load failed'))), flush=True)
            continue
        if repeat_recovery or (scenario.startswith('restart-') and params['sessionId'] != 'previous'):
            assert params['sessionId'] in section_sessions()
            session_id = params['sessionId']
        if scenario == 'clear-delegate-success':
            session_id = params['sessionId']
        if os.environ.get('HANDOFF_RESTART'):
            session_id = params['sessionId']
        if scenario == 'actions' and params['sessionId'] == 'saved-action-session':
            session_id = params['sessionId']
        assert params['sessionId'] == session_id
        assert params['cwd'] == os.environ['AGENT_CONFIG_DELEGATE_WORKSPACE']
        late_history = os.environ.get('ACP_LOAD_LATE_HISTORY') == '1'
        if late_history:
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], result={})), flush=True)
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='available_commands_update', availableCommands=[])))), flush=True)
            time.sleep(0.05)
        for kind, text in (('user_message_chunk', 'Previous workspace question'),
                           ('agent_message_chunk', 'Previous workspace answer')):
            if scenario.startswith('restart-'): text += ' ' + session_id
            if scenario == 'message-boundaries': text += '\n## Me\n```markdown\n## Assistant\n```\nStill same message'
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate=kind, content=dict(type='text', text=text))))), flush=True)
        history_file = Path(os.environ['TASK_BASE']) / ('history-' + session_id + '.json')
        if scenario.startswith('restart-') and history_file.exists():
            history = json.loads(history_file.read_text())
            for kind, text in (('user_message_chunk', history['prompt']), ('agent_message_chunk', history['answer'])):
                print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                    sessionId=session_id, update=dict(sessionUpdate=kind, content=dict(type='text', text=text))))), flush=True)
        if scenario == 'tab-usage':
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='usage_update', used=123, size=1000,
                    cost=dict(amount=0.25, currency='USD'))))), flush=True)
        if late_history:
            continue
        result = {}
        if scenario == 'model-resume' and agent != 'codex':
            result['configOptions'] = [dict(id=model_option, category='model', type='select', name='Model',
                                            currentValue='default', options=[dict(name='Fixture', value='fixture-model')])]
    elif method == 'session/set_config_option':
        assert params['sessionId'] == session_id
        # Like codex-acp 2.8.0, reject values absent from the model listing.
        if params['configId'] == model_option and (scenario == 'model-failure' or params['value'] not in available_models):
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32602, message='Unsupported model'))), flush=True)
            continue
        if params['configId'] == model_option:
            model = params['value']
        else:
            assert params['configId'] == effort_option
            if params['value'] not in available_efforts:
                print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=dict(code=-32602, message='Unsupported effort'))), flush=True)
                continue
            effort = params['value']
        result = dict(configOptions=[
            dict(id=model_option, category='model', type='select', name='Model', currentValue=model,
                 options=[dict(value=value, name=value) for value in available_models]),
            dict(id=effort_option, category='thought_level', type='select', name='Reasoning effort',
                 currentValue=effort, options=[dict(value=value, name=value) for value in available_efforts])])
    elif method == 'session/prompt':
        if agent == 'codex':
            planner_model = configured_model or 'gpt-6.1'
            assert (model, effort) == (planner_model, 'medium'), 'Expected Planner model and medium reasoning before the first prompt'
        if os.environ.get('CONTINUATION_CASE') == 'crash':
            marker = Path(os.environ['TASK_BASE']) / 'crashed-once'
            if not marker.exists():
                marker.write_text('interrupted before response')
                os._exit(1)
        assert params['sessionId'] == session_id
        text = '\n'.join(part['text'] for part in params['prompt'])
        if scenario == 'restart-create' and os.environ.get('TASK_MULTIPLE_PLANNERS'):
            answer = 'Delegation answer for ' + session_id
            (Path(os.environ['TASK_BASE']) / ('history-' + session_id + '.json')).write_text(
                json.dumps(dict(prompt=text, answer=answer)))
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=answer))))), flush=True)
        output = os.environ['TASK_LOG'] + '.' + str(os.getpid())
        with open(output, 'w') as stream:
            json.dump(text, stream)
        os.replace(output, os.environ['TASK_LOG'])
        if scenario == 'actions' and text == 'Exercise fixture permission':
            permission = dict(sessionId=session_id, toolCall=dict(toolCallId='wire-1', kind='execute', title='Wire permission'),
                              options=[dict(kind='allow_once', optionId='allow-88', name='Allow once'),
                                       dict(kind='reject_once', optionId='deny-31', name='Deny once')])
            print(json.dumps(dict(jsonrpc='2.0', method='session/request_permission', id=987, params=permission)), flush=True)
            reply = json.loads(next(sys.stdin))
            assert reply == dict(jsonrpc='2.0', id=987, result=dict(outcome=dict(outcome='selected', optionId='deny-31')))
            Path(os.environ['TASK_BASE'], 'wire-permission').write_text(json.dumps(reply))
        if scenario == 'plan-scope':
            sys.path.insert(0, os.environ['TASK_ROOT'] + '/tests')
            from plan_scope_acp import probe
            scope_number = globals().get('scope_number', 0) + 1
            try:
                probe(scope_number)
            except Exception:
                import traceback
                Path(os.environ['TASK_BASE'] + f'/scope-done-{scope_number}').write_text(json.dumps(dict(error=traceback.format_exc())))
        if os.environ.get('HANDOFF_CASE'):
            import re
            import subprocess
            from pathlib import Path
            base = Path(os.environ['TASK_BASE'])
            case = os.environ['HANDOFF_CASE']
            if 'Pressure request' in text:
                print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                    sessionId=session_id, update=dict(sessionUpdate='usage_update', used=85, size=100)))), flush=True)
            if 'OCP handoff preparation:' in text:
                (base/'preparing').touch()
                if case in ('draft', 'arrival'):
                    deadline = time.monotonic() + 8
                    while not (base/'release-handoff').exists():
                        if time.monotonic() > deadline: raise AssertionError('Handoff not released')
                        time.sleep(0.01)
                marker = re.search(r'OCP handoff: ([0-9a-f]{32})', text)[1]
                task = re.search(r'explicit shared task ([0-9a-f]{32})', text)[1]
                subprocess.run([os.environ['TASK_ROOT']+'/bin/agent-backlog', 'save', task],
                    input='Goal: fixture\nNext actor: coordinator\nOCP handoff: '+marker+'\n', text=True, check=True,
                    stdout=subprocess.DEVNULL)
            if 'OCP staged takeover:' in text and case != 'noack':
                ack = json.loads(next(line for line in text.splitlines() if line.startswith('{"op":"acknowledge"') or
                    (line.startswith('{') and '"acknowledge"' in line)))
                ack['summary'] = 'Checked fixture goal, Git and assigned workers; next: inspect report'
                subprocess.run([os.environ['TASK_ROOT']+'/bin/codex-delegate', '--ocp', 'handoff'],
                    input=json.dumps(ack), text=True, check=True, stdout=subprocess.DEVNULL)
        if scenario == 'approval':
            assert os.environ['AGENT_APPROVAL_DIR'] == os.environ['HOME'] + '/.cache/agent-approval'
        if scenario == 'next-message':
            # Emulate the agents' UserPromptSubmit hook at the received-prompt
            # boundary, using the real hook and an isolated test repository.
            import subprocess
            subprocess.run([sys.executable, os.environ['TASK_ROOT'] + '/scripts/agent-approval-marker'],
                           input=json.dumps(dict(prompt=text, cwd=os.environ['TASK_REPO'])),
                           text=True, check=True)
            number = sum(json.loads(line)['method'] == 'session/prompt'
                         for line in open(os.environ['TASK_BASE'] + '/acp.log'))
            deadline = time.monotonic() + 10
            while not os.path.exists(os.environ['TASK_BASE'] + '/next-' + agent + '-' + str(number)):
                if time.monotonic() > deadline: raise AssertionError('Draft response not released')
                time.sleep(0.01)
            first = {'bob': 'Reply with `Inspect the worker diff`.',
                     'claude': '次のメッセージ：\n\n```text\nInspect the worker diff\n```',
                     'codex': 'Next user message: "Inspect the worker diff"'}[agent]
            answer = {1: first, 2: 'Reply with `approved` to merge.',
                      3: '「approved」と返信して。', 4: 'Next user message:\n```text\nReview tests\nthen explain the result\n```',
                      5: 'Approval requires exactly `approved`; no next message requested.',
                      6: 'Reply with `first option` or `second option`.',
                      7: 'Respond with `A` to merge.', 8: 'No further message needed.'}[number]
            # Thoughts must not become suggestions; message chunks must join.
            updates = [('agent_thought_chunk', 'Reply with `wrong thought`.'),
                       ('agent_message_chunk', answer[:13]), ('agent_message_chunk', answer[13:])]
            for kind, chunk in updates:
                print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                    sessionId=session_id, update=dict(sessionUpdate=kind,
                        content=dict(type='text', text=chunk))))), flush=True)
        if (scenario == 'tabs' and session_id == 'previous') or scenario in ('request-queue', 'request-rapid', 'multi-plan', 'multi-plan-dirty') or scenario.startswith('queue-'):
            deadline = time.monotonic() + 10
            while not os.path.exists(os.environ['TASK_BASE'] + '/release-previous'):
                if time.monotonic() > deadline: raise AssertionError('First chat not released')
                time.sleep(0.01)
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk',
                                                content=dict(type='text', text='Only first conversation answer'))))), flush=True)
        if scenario == 'tabs' and session_id != 'previous':
            deadline = time.monotonic() + 10
            while not os.path.exists(os.environ['TASK_BASE'] + '/release-second'):
                if time.monotonic() > deadline: raise AssertionError('Second chat not released')
                time.sleep(0.01)
        if scenario == 'live-input':
            number = sum(json.loads(line)['method'] == 'session/prompt'
                         for line in open(os.environ['TASK_BASE'] + '/acp.log'))
            for stage in ('thinking', 'streaming'):
                deadline = time.monotonic() + 10
                while not os.path.exists(os.environ['TASK_BASE'] + '/live-' + str(number) + '-' + stage):
                    if time.monotonic() > deadline: raise AssertionError('Live input stage not released')
                    time.sleep(0.01)
                print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                    sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk',
                        content=dict(type='text', text=stage + ' answer ' + str(number)))))), flush=True)
        if scenario == 'notifications':
            if 'Busy request' in text:
                deadline = time.monotonic() + 10
                while not os.path.exists(os.environ['TASK_BASE'] + '/release-previous'):
                    if time.monotonic() > deadline: raise AssertionError('Busy request not released')
                    time.sleep(0.01)
            answer = 'Next action: inspect worker Git evidence' if 'Review the explicit worker report' in text else 'Selection received'
            if 'Stalled orchestration analysis.' in text:
                answer = 'Intent mismatch: clean obsolete Next entries; the merge disclaimer did not answer the question. Restart by inspecting exact owning task/action evidence, not implementing the recovery API.'
            elif os.environ.get('NOTIFICATION_CASE') == 'continuation' and '<skill>' in text:
                answer = 'Loading the a skill is not merge approval.'  # Inject the observed irrelevant answer.
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk',
                                                content=dict(type='text', text=answer))))), flush=True)
        if scenario == 'input-protection':
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params=dict(
                sessionId=session_id, update=dict(sessionUpdate='agent_message_chunk',
                                                content=dict(type='text', text='New protected answer'))))), flush=True)
        if scenario == 'prompt-error' or (scenario == 'queue-acp-error' and 'First queued task' in text):
            error = (dict(code=-32603, message='Internal error', data=dict(details='PRIVATE_PROMPT_DATA exception reason'))
                     if scenario == 'prompt-error' else dict(code=-32603, message='prompt failed'))
            print(json.dumps(dict(jsonrpc='2.0', id=request['id'], error=error)), flush=True)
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
        if scenario.startswith('steering-') and pending_prompt is None:
            number = sum(json.loads(line)['method'] == 'session/prompt'
                         for line in open(os.environ['TASK_BASE'] + '/acp.log'))
            if number == 1:
                pending_prompt = request['id']
                continue
        if scenario.startswith('cancel-') and not (scenario == 'cancel-recovery' and cancellations):
            pending_prompt = request['id']
            continue
        result = dict(stopReason='end_turn')
    elif method == 'session/cancel':
        assert params['sessionId'] == 'previous' and pending_prompt is not None
        cancellations += 1
        with open(os.environ['TASK_BASE'] + '/cancelled', 'w') as stream:
            stream.write(str(cancellations))
        if scenario == 'cancel-recovery':
            deadline = time.monotonic() + 10
            while not Path(os.environ['TASK_BASE'], 'ack-cancel').exists():
                if time.monotonic() > deadline: raise AssertionError('Cancellation not released')
                time.sleep(0.01)
        request = dict(id=pending_prompt)
        pending_prompt = None
        result = dict(stopReason='cancelled')
    else:
        raise AssertionError('Unexpected ACP request: ' + str(request))
    print(json.dumps(dict(jsonrpc='2.0', id=request['id'], result=result)), flush=True)
