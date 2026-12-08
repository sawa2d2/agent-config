"""CLI cleanup boundaries against fixture records only."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(os.environ.get('TASK_ROOT', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / 'lib'))
import action_transport
import action_web


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.origins = self.base / 'origins'
        self.origins.mkdir()
        self.env = dict(os.environ, AGENT_CONFIG_OCP_ORIGINS=str(self.origins))
        self.owner = self.origin('owner')
        self.other = self.origin('other')
        self.foreign = self.origin('foreign', str(self.origins))

    def origin(self, name, workspace=None):
        path = self.origins / (name + '.json')
        path.write_text(json.dumps(dict(workspace=workspace or str(self.base), adapter='codex', session=name)))
        return str(path)

    def cli(self, request, popup=False, ok=True, web=False):
        args = (['action-web', '--workspace', str(self.base)] if web else
                ['action-popup', '--workspace', str(self.base), '--json'] if popup else ['action'])
        result = subprocess.run([str(ROOT / 'bin/agent-task'), *args], input=json.dumps(request),
                                text=True, capture_output=True, env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def add(self, origin=None, **fields):
        return self.cli(dict(op='set', origin=origin or self.owner, title='Fixture', category='decision',
                             request='Choose fixture value', **fields))

    def rows(self):
        return self.cli(dict(op='list'), popup=True)['items']

    def close(self, row, choice='withdraw', answer='', ok=True):
        return self.cli(dict(op='resolve', origin=row['origin'], id=row['id'], revision=row['revision'],
                             choice=choice, answer=answer), popup=True, ok=ok)

    def test_interactive_popup_is_retired_without_opening_tmux(self):
        binary = self.base / 'bin'
        binary.mkdir()
        marker = self.base / 'tmux-called'
        tmux = binary / 'tmux'
        tmux.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\n')
        tmux.chmod(0o755)
        env = dict(self.env, TMUX='retired-popup-fixture',
                   PATH=str(binary) + os.pathsep + self.env['PATH'])
        result = subprocess.run([str(ROOT / 'bin/agent-task'), 'action-popup',
                                 '--workspace', str(self.base)],
                                capture_output=True, text=True, env=env, timeout=5)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('retired', result.stderr)
        self.assertIn('prefix+a', result.stderr)
        self.assertIn('--json', result.stderr)
        self.assertFalse(marker.exists(), 'Retired interactive invocation must not start tmux')

    def test_web_cleanup_integration(self):
        foreign = self.add(self.foreign)
        for choice in ('withdraw', 'done', 'result'):
            action = self.add()
            row = next(r for r in self.cli(dict(op='list'), web=True)['items'] if r['id'] == action['id'])
            request = dict(op='cleanup', id=row['id'], revision=row['revision'], choice=choice)
            if choice == 'result':
                self.cli(request, web=True, ok=False)
                request['answer'] = 'Actual fixture result'
            result = self.cli(request, web=True)
            self.assertTrue(result['ok'])
            self.assertEqual(result['item']['cleanup']['choice'], choice)
            self.assertEqual(result['item']['cleanup']['revision'], row['revision'])
            self.assertEqual(result['item']['status'], 'resolved')
            self.assertNotIn('delivery', result['item'])
            self.cli(request, web=True, ok=False)
        self.cli(dict(op='cleanup', id=foreign['id'], revision='irrelevant', choice='done'), web=True, ok=False)
        first = self.add()
        row = next(r for r in self.rows() if r['id'] == first['id'])
        request = dict(op='cleanup', id=row['id'], revision=row['revision'], choice='done')
        path = Path(self.owner + '.actions') / (first['id'] + '.json')
        for update in (dict(request='Changed'), dict(category='permission'), dict(category='merge'),
                       dict(delivery='pending'), dict(delivery='sent')):
            path.write_text(json.dumps(dict(first, **update)))
            current = next(r for r in self.rows() if r['id'] == first['id'])
            before = path.read_bytes()
            self.cli(dict(request, revision=current['revision'] if 'request' not in update else row['revision']),
                     web=True, ok=False)
            self.assertEqual(path.read_bytes(), before)
        path.write_text(json.dumps(first))
        folder = Path(self.other + '.actions')
        folder.mkdir(exist_ok=True)
        (folder / (first['id'] + '.json')).write_text(json.dumps(dict(first, origin=self.other)))
        self.assertIn('ambiguous', self.cli(request, web=True, ok=False)['error'])
        self.assertEqual(json.loads(path.read_text())['status'], 'open')

    def test_exact_scope_audit_results_and_cancel(self):
        reply = dict(target=self.owner, content='Fixture registered text; must never execute')
        first = self.add(reply=reply)
        self.add(self.other)
        self.add(self.foreign)
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        row = next(r for r in rows if r['id'] == first['id'])
        path = Path(self.owner + '.actions') / (first['id'] + '.json')
        before = path.read_bytes()
        self.close(row, 'cancel')
        self.assertEqual(path.read_bytes(), before)
        self.close(dict(row, origin=self.foreign), ok=False)
        self.close(row, 'result', 'Fixture completed; owner must review')
        saved = json.loads(path.read_text())
        self.assertEqual(saved['request'], first['request'])
        self.assertEqual(saved['reply'], reply)
        self.assertEqual(saved['status'], 'resolved')
        self.assertEqual(saved['cleanup']['answer'], 'Fixture completed; owner must review')
        self.assertNotIn('delivery', saved)
        self.assertEqual(len(self.rows()), 1)
        results = self.cli(dict(op='results', origin=self.owner))
        self.assertEqual(results[0]['id'], first['id'])
        self.assertEqual(self.cli(dict(op='results', origin=self.other)), [])
        self.close(row, ok=False)
        self.cli(dict(op='claim', origin=self.owner, id=row['id']), ok=False)
        self.assertEqual(path.read_bytes(), json.dumps(saved, ensure_ascii=False).encode())

    def test_stale_approval_delivery_and_duplicate_ids(self):
        first = self.add()
        row = self.rows()[0]
        self.cli(dict(op='set', origin=self.owner, id=first['id'], title='Changed', category='decision', request='New question'))
        self.close(row, ok=False)
        for category in ('merge', 'permission'):
            reply = dict(target=self.owner, content='$a "/fixture"', worktree='/fixture') if category == 'merge' else dict(
                target=self.owner, content='Permit fixture-task implementation', task='fixture-task')
            action = self.cli(dict(op='set', origin=self.owner, title='Approval', category=category,
                                   request='Outstanding approval', reply=reply))
            row = next(r for r in self.rows() if r['id'] == action['id'])
            for choice in ('done', 'result'):
                self.close(row, choice, 'No authority', ok=False)
            saved = json.loads((Path(self.owner + '.actions') / (action['id'] + '.json')).read_text())
            self.assertEqual(saved, action)
        action = self.add()
        path = Path(self.owner + '.actions') / (action['id'] + '.json')
        for delivery in ('pending', 'sent'):
            path.write_text(json.dumps(dict(action, delivery=delivery)))
            row = next(r for r in self.rows() if r['id'] == action['id'])
            self.close(row, ok=False)
            self.assertEqual(json.loads(path.read_text())['delivery'], delivery)
        # IDs alone are insufficient: two origins may contain the same ID.
        other_path = Path(self.other + '.actions')
        other_path.mkdir(exist_ok=True)
        (other_path / (first['id'] + '.json')).write_text(json.dumps(dict(first, origin=self.other)))
        row = next(r for r in self.rows() if r['id'] == first['id'] and r['origin'] == self.other)
        self.close(row, 'done')
        self.assertTrue(any(r['id'] == first['id'] and r['origin'] == self.owner for r in self.rows()))

    def test_approval_withdraw_local_without_editor_or_send(self):
        for category in ('merge', 'permission'):
            for registered in (False, True):
                for web in (False, True):
                    with self.subTest(category=category, registered=registered, web=web):
                        fields = {}
                        if registered:
                            fields['reply'] = (dict(target=self.owner, content='$a "/fixture"', worktree='/fixture')
                                if category == 'merge' else dict(target=self.owner,
                                    content='Permit fixture-task implementation', task='fixture-task'))
                        action = self.cli(dict(op='set', origin=self.owner, title='Approval', category=category,
                                               request='Withdraw stale fixture', **fields))
                        row = next(r for r in self.rows() if r['id'] == action['id'])
                        path = Path(self.owner + '.actions') / (action['id'] + '.json')
                        for choice in ('done', 'result'):
                            request = dict(op='cleanup', id=row['id'], revision=row['revision'],
                                           choice=choice, answer='No authority')
                            if web:
                                error = self.cli(request, web=True, ok=False)
                                self.assertEqual(error['code'], 'invalid')
                                self.assertIn('Withdraw', error['error'])
                            else:
                                self.close(row, choice, 'No authority', ok=False)
                            self.assertEqual(json.loads(path.read_text()), action)
                        for delivery in ('pending', 'sent'):
                            path.write_text(json.dumps(dict(action, delivery=delivery)))
                            current = next(r for r in self.rows() if r['id'] == action['id'])
                            request = dict(op='cleanup', id=current['id'], revision=current['revision'], choice='withdraw')
                            if web:
                                error = self.cli(request, web=True, ok=False)
                                self.assertEqual(error['code'], 'pending')
                                self.assertIn('delivery', error['error'].lower())
                            else:
                                self.close(current, ok=False)
                            self.assertEqual(json.loads(path.read_text()), dict(action, delivery=delivery))
                        path.write_text(json.dumps(action))
                        flight = path.parent / '.continuations'
                        for reservation in (dict(state='queued'), dict(state='sending'), dict(uncertain=True)):
                            flight.write_text(json.dumps(reservation))
                            if web:
                                error = self.cli(dict(op='cleanup', id=row['id'], revision=row['revision'],
                                                      choice='withdraw'), web=True, ok=False)
                                self.assertEqual(error['code'], 'pending')
                                self.assertIn('Continuation', error['error'])
                            else:
                                self.close(row, ok=False)
                            self.assertEqual(json.loads(path.read_text()), action)
                        flight.unlink()
                        if web:
                            result = self.cli(dict(op='cleanup', id=row['id'], revision=row['revision'],
                                                   choice='withdraw'), web=True)['item']
                        else:
                            result = self.close(row)['item']
                        self.assertEqual(result['status'], 'resolved')
                        self.assertEqual(result['cleanup']['choice'], 'withdraw')
                        for key, value in action.items():
                            if key not in ('status', 'updated_at'):
                                self.assertEqual(result[key], value)
                        self.assertNotIn('delivery', result)
                        self.assertTrue(any(r['id'] == action['id'] for r in
                            self.cli(dict(op='results', origin=self.owner))))

    def test_withdraw_never_uses_editor_or_send(self):
        action = self.cli(dict(op='set', origin=self.owner, title='Stale Permit', category='permission',
            request='Withdraw fixture', reply=dict(target=self.owner, task='fixture', content='Permit fixture')))
        row = next(r for r in self.rows() if r['id'] == action['id'])
        args = SimpleNamespace(workspace=str(self.base), origins=str(self.origins))
        with patch.dict(os.environ, self.env), patch.object(action_transport, 'send') as send, \
                patch.object(action_transport, 'cockpit_owner') as owner, \
                patch.object(action_transport, 'editor_call') as editor:
            result = action_web.command(args, dict(op='cleanup', id=row['id'],
                revision=row['revision'], choice='withdraw'))
            self.assertTrue(result['ok'])
            send.assert_not_called()
            owner.assert_not_called()
            editor.assert_not_called()

    def test_revalidate_after_waiting_for_existing_lock(self):
        for web in (False, True):
            with self.subTest(web=web):
                self.check_lock_revalidation(web)

    def check_lock_revalidation(self, web):
        action = self.add()
        row = next(r for r in self.rows() if r['id'] == action['id'])
        folder = Path(self.owner + '.actions')
        path = folder / (action['id'] + '.json')
        with (folder / '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            request = dict(op='resolve', origin=self.owner, id=row['id'], revision=row['revision'],
                           choice='done', answer='')
            if web:
                request.pop('origin')
                request['op'] = 'cleanup'
            arguments = ['action-web'] if web else ['action-popup', '--json']
            child = subprocess.Popen([str(ROOT / 'bin/agent-task'), *arguments, '--workspace',
                str(self.base)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, env=self.env)
            child.stdin.write(json.dumps(request))
            child.stdin.close()
            # The selected revision is now stale, regardless of whether listing
            # occurred before or after the concurrent owner's update.
            path.write_text(json.dumps(dict(action, request='Owner changed question')))
            fcntl.flock(lock, fcntl.LOCK_UN)
        child.wait(timeout=10)
        output = child.stdout.read() + child.stderr.read()
        child.stdout.close()
        child.stderr.close()
        self.assertEqual(child.returncode, 1, output)
        self.assertIn('changed', output)
        self.assertEqual(json.loads(path.read_text())['status'], 'open')

    def test_cleanup_resolve_cannot_ignore_revision(self):
        action = self.add()
        path = Path(self.owner + '.actions') / (action['id'] + '.json')
        before = path.read_bytes()
        self.cli(dict(op='resolve', origin=self.owner, id=action['id'], workspace=str(self.base),
                      revision='stale-selected-revision', cleanup=dict(choice='done', answer=''),
                      resolution='Reported done'), ok=False)
        self.assertEqual(path.read_bytes(), before)

    def test_uncertain_worker_reservation(self):
        worker_id = 'b' * 32
        ledger = self.base / '.codex-tasks'
        ledger.mkdir()
        refs = Path(self.owner + '.workers')
        refs.mkdir()
        (refs / (worker_id + '.json')).write_text(json.dumps(dict(repo=str(self.base), id=worker_id)))
        task = dict(id=worker_id, ocp_origin=self.owner)
        (ledger / (worker_id + '.json')).write_text(json.dumps(task))
        action = self.add(worker=worker_id)
        flight = Path(self.owner + '.actions') / ('.continuations-' + worker_id)
        flight.write_text(json.dumps(dict(state='sending', token='uncertain-fixture')))
        before = flight.read_bytes()
        row = next(r for r in self.rows() if r['id'] == action['id'])
        self.close(row, ok=False)
        self.cli(dict(op='cleanup', id=row['id'], revision=row['revision'], choice='done'), web=True, ok=False)
        self.assertEqual(flight.read_bytes(), before)
        self.assertTrue(any(r['id'] == action['id'] for r in self.rows()))
        flight.write_text('null')
        owner_flight = Path(self.owner + '.actions') / '.continuations'
        for reservation in ([row['revision']], dict(state='queued'), dict(state='sending'),
                            dict(state='idle', uncertain=dict(token='legacy'))):
            owner_flight.write_text(json.dumps(reservation))
            self.close(row, ok=False)
            self.cli(dict(op='cleanup', id=row['id'], revision=row['revision'], choice='done'), web=True, ok=False)
        owner_flight.write_text(json.dumps(dict(state='idle')))
        self.close(row)
        self.assertFalse(any(r['id'] == action['id'] for r in self.rows()))


if __name__ == '__main__':
    unittest.main()
