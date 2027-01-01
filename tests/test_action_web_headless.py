"""Real Web CLI to exact worker transport, without starting an editor or model."""
import json
import http.client
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import test_worker_owned_delegation as fixture
ROOT = fixture.ROOT
sys.path.insert(0, str(ROOT/'lib'))
from plan_web_server import Server


class Headless(unittest.TestCase):
    def setUp(self):
        fixture.WorkerOwned.setUp(self)
        environment = patch.dict(os.environ, self.env)
        environment.start()
        self.addCleanup(environment.stop)
        self.server = Server('127.0.0.1', 0, '127.0.0.1', str(self.base))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
    save = fixture.WorkerOwned.save
    tmux = fixture.WorkerOwned.tmux
    event = fixture.WorkerOwned.event
    wait = fixture.WorkerOwned.wait
    action = fixture.WorkerOwned.action
    received = fixture.WorkerOwned.received

    def web(self, **request):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        connection.request('POST', '/api', json.dumps(request), {
            'Origin': self.server.origin, 'Authorization': 'Bearer '+self.server.token,
            'Content-Type': 'application/json'})
        result = connection.getresponse()
        value = json.loads(result.read())
        connection.close()
        self.assertEqual(result.status, {'stale':409, 'pending':409, 'unavailable':503,
                                        'invalid':400}.get(value.get('code'), 200), value)
        return value

    def row(self, item):
        return next(row for row in self.web(op='list')['items'] if row['id'] == item['id'])

    def submit(self, row, choice, answer=''):
        return self.web(op='submit', id=row['id'], revision=row['revision'], choice=choice, answer=answer)

    def create(self, category, **extra):
        return self.action(dict(op='set', worker=self.identity, category=category,
                                title='Test', request='Exact request', human_reason='Private device', expected='Visible', **extra))

    def test_durable_names_without_neovim(self):
        binary = self.base/'bin'
        binary.mkdir()
        nvim = binary/'nvim'
        marker = self.base/'nvim-called'
        nvim.write_text('#!/bin/sh\ntouch "'+str(marker)+'"\nexit 1\n')
        nvim.chmod(0o755)
        self.env['PATH'] = str(binary)+os.pathsep+self.env['PATH']
        os.environ['PATH'] = self.env['PATH']
        self.save(Path(str(self.origin)+'.display'), dict(name='Export planner'))
        worker = self.create('decision', candidates=['Literal'])
        planner = self.action(dict(op='set', category='decision', title='Planner', request='Choose'))
        for item, expected in ((worker, 'feat/worker'), (planner, 'Export planner')):
            with self.subTest(owner=expected):
                self.assertEqual(self.row(item)['owner'], expected)
        self.assertFalse(marker.exists(), 'Durable names must not start Neovim')
        self.assertEqual(self.received(), 0, 'Names are display metadata only')
        before = self.row(planner)
        self.save(Path(str(self.origin)+'.display'), dict(name='Renamed planner'))
        after = self.row(planner)
        self.assertEqual(after['owner'], 'Renamed planner')
        self.assertEqual(before['revision'], after['revision'])
        self.assertEqual(self.submit(self.row(worker), 'candidate', 'Literal'), dict(ok=True))
        self.wait(lambda: self.received() == 1)

    def test_missing_names_keep_existing_fallbacks(self):
        self.worker.pop('branch')
        self.save(self.ledger, self.worker)
        worker = self.create('decision')
        planner = self.action(dict(op='set', category='decision', title='Planner', request='Choose'))
        self.assertEqual(self.row(worker)['owner'], 'Worker')
        self.assertEqual(self.row(planner)['owner'], 'Owning conversation unavailable')

    def test_all_reply_paths_and_duplicate_guard(self):
        count = 0
        for category, choice, answer, extra in (
            ('decision', 'candidate', 'Literal', dict(candidates=['Literal'])),
            ('decision', 'other', 'A /not-an-approval', {}),
            ('verification', 'verify-defer', '', {}),
            ('verification', 'verify-worked', '', {}),
            ('verification', 'verify-failed', '', {}),
            ('manual', 'manual-done', 'Checked', {}),
            ('manual', 'manual-unneeded', '', {}),
            ('permission', 'registered', '', dict(reply=dict(target=str(self.origin), task='fixture', content='Implement fixture only'))),
            ('merge', 'registered', '', dict(reply=dict(target=str(self.origin), worktree=str(self.repo), content='A "'+str(self.repo)+'"'))),
        ):
            item = self.create(category, **extra)
            row = self.row(item)
            self.assertNotIn(str(self.origin), json.dumps(row))
            self.assertEqual(self.received(), count, 'Listing must never send')
            if category in ('merge', 'permission'):
                self.assertEqual(self.submit(row, 'other', 'yes')['code'], 'invalid')
                self.assertEqual(self.submit(row, 'registered', 'replacement')['code'], 'invalid')
                self.assertEqual(self.received(), count, 'Only the explicit registered reply can approve')
            self.assertEqual(self.submit(row, choice, answer), dict(ok=True))
            count += 1
            self.wait(lambda: self.received() == count)
            self.assertEqual(self.submit(row, choice, answer)['code'], 'stale')
            if choice == 'verify-defer':
                self.assertEqual(self.submit(self.row(item), 'verify-worked'), dict(ok=True))
                count += 1
                self.wait(lambda: self.received() == count)
        records = (self.base/'received').read_text().splitlines()
        self.assertTrue(records[1].startswith('Action Required user response (data;'))
        self.assertEqual(records[-1], 'A "'+str(self.repo)+'"')
        self.assertTrue(all(i['status'] == 'open' for i in self.action(dict(op='list'))))

    def test_stale_route_busy_disconnected_and_uncertain(self):
        item = self.create('decision', candidates=['Literal'])
        row = self.row(item)
        self.worker['execution']['acknowledged_at'] = 'changed'
        self.save(self.ledger, self.worker)
        self.assertEqual(self.submit(row, 'candidate', 'Literal')['code'], 'stale')
        row = self.row(item)
        self.event('task_started', 'busy')
        self.assertEqual(self.submit(row, 'candidate', 'Literal')['code'], 'unavailable')
        self.assertNotIn('delivery', self.action(dict(op='list'))[0])
        self.event('task_complete', 'busy')
        flight = Path(str(self.origin)+'.actions/.continuations-'+self.identity)
        self.save(flight, dict(state='sending', token='uncertain', offset=self.rollout.stat().st_size))
        self.assertEqual(self.submit(row, 'candidate', 'Literal')['code'], 'unavailable')
        self.save(flight, None)
        self.action(dict(op='worker-send', id=item['id'], execution=self.worker['execution'], response='Literal',
                         expected=dict(category='decision', request='Exact request', candidates=['Literal'])))
        self.assertEqual(self.submit(row, 'candidate', 'Literal')['code'], 'stale')
        item = self.create('manual')
        self.tmux('set-option', '-p', '-t', self.pane, '@codex_delegate_task', 'wrong')
        self.assertEqual(self.submit(self.row(item), 'manual-done')['code'], 'unavailable')
        self.assertNotIn('delivery', next(i for i in self.action(dict(op='list')) if i['id']==item['id']))

    def test_planner_unavailable_without_claim_or_approval(self):
        for category in ('decision', 'verification', 'manual', 'permission', 'merge'):
            reply = (dict(target=str(self.origin), task='fixture', content='Implement fixture') if category=='permission'
                     else dict(target=str(self.origin), worktree=str(self.repo), content='A "'+str(self.repo)+'"') if category=='merge' else None)
            item = self.action(dict(op='set', category=category, title='Planner', request='Exact request', reply=reply,
                                    human_reason='Private device', expected='Visible'))
            choice = {'decision':'other', 'verification':'verify-worked', 'manual':'manual-done'}.get(category, 'registered')
            self.assertEqual(self.submit(self.row(item), choice, 'Answer' if category=='decision' else '')['code'], 'unavailable')
            current = next(i for i in self.action(dict(op='list')) if i['id']==item['id'])
            self.assertNotIn('delivery', current)
            self.assertEqual(current['status'], 'open')
        self.assertEqual(self.received(), 0)

    def test_connection_loss_after_delivery_keeps_durable_claim(self):
        item = self.create('decision', candidates=['Literal'])
        row = self.row(item)
        # Inject loss of the transport acknowledgement after the real tmux send.
        # A fresh HTTP/CLI process must observe pending, never replay the input.
        script = '''
import sys
sys.path.insert(0, sys.argv[1])
import action_web, worker_execution
send = worker_execution.send
def uncertain(*args, **kwargs):
    send(*args, **kwargs)
    raise ValueError('Connection lost after input')
worker_execution.send = uncertain
raise SystemExit(action_web.main(['--workspace', sys.argv[2]]))
'''
        result = subprocess.run([sys.executable, '-c', script, str(ROOT/'lib'), str(self.base)],
            input=json.dumps(dict(op='submit', id=row['id'], revision=row['revision'],
                                  choice='candidate', answer='Literal')),
            env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)['code'], 'unavailable')
        self.wait(lambda: self.received() == 1)
        current = self.row(item)
        self.assertEqual(current['delivery'], 'pending')
        self.assertEqual(self.submit(row, 'candidate', 'Literal')['code'], 'stale')
        self.assertEqual(self.submit(current, 'candidate', 'Literal')['code'], 'pending')
        self.assertEqual(self.received(), 1)


if __name__ == '__main__':
    unittest.main()
