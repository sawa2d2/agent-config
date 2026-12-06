"""Mutation controls in isolated fixtures; production files are never modified."""
from unittest.mock import patch
from test_orchestrator_handoff import Handoff, handoff, continuation, api
import worker_notifications as notifications

case = Handoff()
case.setUp()
try:
    case.active()
    request = dict(origin=str(case.origin))
    for name, read in (
        ('continuation', lambda: continuation.command(api, 'continue', request)['items']),
        ('notification', lambda: notifications.command(api, 'poll', request)),
    ):
        if name == 'notification':
            case.worker['notifications'][0]['delivery'] = 'pending'
            case.save(case.ledger, case.worker)
        assert read() == [], name + ': baseline recipient fence failed'
        # Old own-origin-only routing wrongly permits a retired source to act.
        with patch.object(handoff, 'scopes', lambda api, recipient, **kw: [dict(origin=recipient, workers=None)]):
            try:
                assert read() == [], 'retired source received ' + name
            except AssertionError as error:
                print('CONTROL DETECTED:', error)
            else:
                raise AssertionError(name + ': mutation was not detected')
finally:
    case.doCleanups()

# Reproduce the reviewed pre-fix selector adoption against the committed baseline.
import subprocess
import types
old = types.ModuleType('old_handoff')
old.__file__ = handoff.__file__
source = subprocess.check_output(['git', 'show', '0a25ca9b31b9473bdfe284c76483c1be0032d5e6:lib/orchestrator_handoff.py'], text=True)
exec(compile(source, '<pre-binding handoff>', 'exec'), old.__dict__)
case = Handoff()
case.setUp()
try:
    other = handoff.backlog(str(case.root), 'add', 'Unrelated selected task')
    handoff.backlog(str(case.root), 'select', other)
    with patch.object(old, 'save'):
        adopted = old.command(api, dict(op='begin', origin=str(case.origin)))
    assert adopted['task'] == other and adopted['task'] != case.task
    assert case.call('begin')['task'] == case.task
    print('OLD CONTROL DETECTED: selected unrelated note adopted; fixed origin retains bound note')
finally:
    case.doCleanups()
