"""Receipt-driven dependency scheduling on the existing Plan ledger.

Graph updates share the Plan lock. Waiting is derived, not a progress mutation:
the next normal watcher poll sees a newly satisfied prerequisite automatically.
"""
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import re
import subprocess
import uuid

import cockpit_actions
import plan_completion as plans


def load_task(identity):
    data = json.loads(plans.record(identity, create=False).read_text())
    if data.get('id') != identity:
        raise ValueError('DAG task identity changed: ' + identity)
    return data


def graph_path():
    return plans.state(create=False) / 'dag.json.graph'


def edges(value):
    if not isinstance(value, list):
        raise ValueError('dependencies must be a list of {id, reason}')
    seen = set()
    for edge in value:
        if (not isinstance(edge, dict) or not {'id', 'reason'}.issubset(edge) or set(edge) - {'id', 'reason', 'phase'}
                or edge.get('phase', 'execution') not in ('execution', 'integration')
                or not isinstance(edge['id'], str) or not re.fullmatch('[0-9a-f]{32}', edge['id'])
                or edge['id'] in seen or not isinstance(edge['reason'], str) or not edge['reason'].strip()):
            raise ValueError('Each dependency needs a distinct exact ID, concrete reason and optional execution/integration phase')
        seen.add(edge['id'])
    return value


class Graph:
    def __init__(self, data=None):
        path = graph_path()
        self.data = data if data is not None else (
            json.loads(path.read_text()) if path.exists() else {'nodes': {}, 'children': {}})
        self.nodes = self.data['nodes']
        self.children = self.data['children']
        self.tasks = {}
        self.results = {}
        if not isinstance(self.nodes, dict) or not isinstance(self.children, dict):
            raise ValueError('Invalid task DAG')
        self.parents = {}
        for parent, children in self.children.items():
            if not isinstance(children, list) or not children or len(children) != len(set(children)):
                raise ValueError('Invalid DAG child membership')
            for child in children:
                if child in self.parents:
                    raise ValueError('DAG child has multiple parents')
                self.parents[child] = parent
        # Kahn ordering validates all explicit and aggregate edges in one transaction.
        self.waves = self.topological_waves('integration')
        self.execution_waves = self.topological_waves('execution')

    def topological_waves(self, phase):
        remaining = {identity: set(self.prerequisites(identity, phase)) for identity in self.members()}
        waves = []
        while remaining:
            wave = sorted(identity for identity, deps in remaining.items() if not deps)
            if not wave:
                raise ValueError('Task dependency cycle: ' + ', '.join(sorted(remaining)))
            waves.append(wave)
            remaining = {identity: deps.difference(wave) for identity, deps in remaining.items() if identity not in wave}
        return waves

    def members(self):
        return set(self.nodes) | set(self.children) | set(self.parents) | {
            edge['id'] for values in self.nodes.values() for edge in edges(values)}

    def prerequisites(self, identity, phase='integration'):
        return [edge['id'] for edge in edges(self.nodes.get(identity, []))
                if phase == 'integration' or edge.get('phase', 'execution') == 'execution'] + self.children.get(identity, [])

    def task(self, identity):
        if identity not in self.tasks:
            self.tasks[identity] = load_task(identity)
        return self.tasks[identity]

    def marker_task(self, task):
        parent = task.get('dag_parent')
        if not parent:
            if task['id'] in self.parents:
                raise ValueError('DAG child parent record missing')
            return task
        if self.parents.get(task['id']) != parent:
            raise ValueError('DAG child registration is incomplete; retry original expansion')
        root = self.task(parent)
        if (root.get('dag_parent') or any(root.get(k) != task.get(k) for k in
                ('source', 'repo', 'done', 'continuation_origin'))):
            raise ValueError('DAG child scope/owner changed')
        return root

    def saved(self, task):
        root = self.marker_task(task)
        marker = ' <!-- agent-task:' + root['id'] + ' -->'
        return sum(line.endswith(marker) and plans.ITEM.match(line) is not None
                   for line in plans.read_text(Path(root['source'])).splitlines()) == 1

    def receipt(self, task):
        """Evidence, not report/branch deletion/seen, is the release condition."""
        if task.get('merged') is True:
            if task.get('branches'):
                receipts = [member.get('receipt') for member in task['branches'].values()]
                if not receipts or not all(receipts):
                    raise ValueError('Parallel prerequisite lacks member receipts')
                for receipt in receipts:
                    plans.verify_worker_receipt(receipt, cwd=task['repo'])
                return [receipt['commit'] for receipt in receipts]
            receipt = task.get('receipt') or {}
            if receipt.get('kind') == 'git-squash':
                plans.verify_worker_receipt(receipt, cwd=task['repo'])
                return [receipt['commit']]
            if receipt.get('kind') == 'github-pr':
                # Only the reconciled PR's exact locally available base receipt.
                ref = receipt.get('default_ref', '')
                commit = receipt.get('commit', '')
                if (not re.fullmatch(r'refs/heads/.+', ref) or not re.fullmatch('[0-9a-f]{40,64}', commit)
                        or receipt.get('id') != (task.get('pr') or {}).get('id')
                        or plans.git('merge-base', '--is-ancestor', commit, ref, cwd=task['repo'], check=False).returncode):
                    raise ValueError('PR prerequisite requires the verified merge on the local base; sync/reconcile')
                return [commit]
            raise ValueError('Merged prerequisite lacks a supported integration receipt')
        if task.get('completed') is True:
            if task.get('manual_completion') and task.get('outcome') == 'success':
                return []
            if (task.get('research_closure') or {}).get('no_development') is True:
                return []
            raise ValueError('Task ended without verified successful completion')
        import plan_progress
        if plan_progress.answered(task):
            return []
        return None

    def status(self, identity, phase='integration'):
        key = (identity, phase)
        if key in self.results:
            return self.results[key]
        try:
            task = self.task(identity)
            root = self.marker_task(task)
            progress = task.get('progress') or {}
            if task.get('dag_parent') and (root.get('progress') or {}).get('state') == 'withdrawn':
                raise ValueError('Parent was withdrawn')
            if progress.get('state') == 'withdrawn':
                raise ValueError('Task was withdrawn')
            dependency_phase = ('integration' if task.get('merged') or task.get('completed')
                                or identity in self.children else phase)
            deps = [dict(id=dep, **self.status(dep)) for dep in self.prerequisites(identity, dependency_phase)]
            failed = [dep['id'] + ' (' + dep['reason'] + ')' for dep in deps if dep['state'] == 'replan']
            if dependency_phase == 'execution':
                for dependency in self.prerequisites(identity):
                    if dependency not in self.prerequisites(identity, 'execution'):
                        result = self.status(dependency)
                        if result['state'] == 'replan':
                            failed.append(dependency + ' (' + result['reason'] + ')')
            waiting = [dep['id'] for dep in deps if dep['state'] != 'satisfied']
            if failed:
                result = dict(state='replan', reason='Unresolved prerequisites: ' + ', '.join(failed))
            elif waiting:
                result = dict(state='waiting', reason='Waiting for verified prerequisites: ' + ', '.join(waiting))
            elif identity in self.children:
                archived = all(self.task(child).get('completed') is True for child in self.children[identity])
                if not task.get('completed') and progress.get('actor') == 'user':
                    archived = False
                result = dict(state=('satisfied' if task.get('completed') else 'aggregate') if archived else 'waiting',
                              reason='All child integrations verified' if archived else 'Waiting for child completion or parent decision',
                              commits=[sha for child in self.children[identity] for sha in self.status(child).get('commits', [])])
            else:
                receipt = self.receipt(task)
                if receipt is not None:
                    result = dict(state='satisfied', reason='Verified success', commits=receipt)
                elif not self.saved(task):
                    result = dict(state='replan', reason='Saved task marker missing or duplicated')
                elif task.get('dag_parent') and (root.get('default_push') == 'deny'
                                                 or root.get('auto_merge') != task.get('auto_merge')):
                    result = dict(state='replan', reason='Parent integration authority changed')
                elif task.get('dag_parent') and ((root.get('progress') or {}).get('actor') == 'user'
                                                 or (root.get('progress') or {}).get('state') == 'blocked'
                                                 or (root.get('progress') or {}).get('scope') == 'reconcile'):
                    result = dict(state='waiting', reason='Parent is waiting for a decision or reconciliation')
                elif (not task.get('binding') and not task.get('branches')
                      and (not task.get('continuation_origin') or progress.get('scope') == 'reconcile'
                           or (progress.get('actor') != 'user' and progress.get('state') != 'blocked'
                               and (progress.get('actor') != 'coordinator' or progress.get('authorized') is not True)))):
                    result = dict(state='replan', reason='Prerequisite/task lacks a current authorized execution owner')
                elif progress.get('state') == 'blocked':
                    result = dict(state='ready', reason='Prerequisites satisfied; existing block belongs to owner')
                else:
                    result = dict(state='ready', reason='All prerequisites satisfied')
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            result = dict(state='replan', reason=str(error))
        self.results[key] = result
        return result

    def gate(self, task, *, cwd=None, phase='integration'):
        identity = task['id']
        if identity not in self.members() and not task.get('dag_parent'):
            return
        result = self.status(identity, phase)
        if result['state'] != 'ready':
            raise ValueError('Task DAG ' + identity + ': ' + result['reason'])
        if cwd is not None:
            # Bind only onto a worktree that actually contains every integrated
            # prerequisite in this repository. No implicit rebase or branch rewrite.
            common = plans.git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=cwd).stdout.strip()
            pending = self.prerequisites(identity, phase)
            checked = set()
            while pending:
                dep = pending.pop()
                if dep in checked:
                    continue
                checked.add(dep)
                pending.extend(self.prerequisites(dep))
                other = self.task(dep)
                commits = self.status(dep).get('commits', [])
                if not commits:
                    continue
                if plans.git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=other['repo']).stdout.strip() == common:
                    for commit in commits:
                        if plans.git('merge-base', '--is-ancestor', commit, 'HEAD', cwd=cwd, check=False).returncode:
                            raise ValueError('DAG prerequisite ' + dep + ' not in assigned worktree; sync the verified default first')


def owned(task, origin):
    if task.get('continuation_origin') != origin:
        raise ValueError('DAG changes require the exact existing Planner owner')
    progress = task.get('progress') or {}
    if (progress.get('authorized') is not True or progress.get('actor') != 'coordinator'
            or progress.get('scope', 'execute') != 'execute'
            or progress.get('state') not in ('pending', 'running')):
        raise ValueError('DAG changes require an existing authorized coordinator execution step')


def editable(task, *, expansion=False):
    if any(task.get(key) for key in ('merged', 'completed', 'pr', 'branches')) or (expansion and task.get('binding')):
        raise ValueError('Cannot revise dependencies of finalized, PR-bound or parallel tasks; reconcile or plan a successor')


@contextmanager
def edit_locks(identities):
    # Same lock/order as gfinish: repository lock first, then Plan lock.
    # Changing a bound task's prerequisites must never race its ref update.
    repos = {}
    for identity in identities:
        task = load_task(identity)
        common = plans.git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=task['repo']).stdout.strip()
        repos[identity] = common
    with ExitStack() as stack:
        for common in sorted(set(repos.values())):
            lock = Path(common) / 'gfinish.lock'
            try:
                lock.mkdir()
            except FileExistsError:
                raise ValueError('Repository is finalizing; recheck DAG on next poll: ' + common) from None
            stack.callback(lock.rmdir)
        yield repos


def allowed_edge(task, prerequisite):
    if (task['source'] != prerequisite['source'] or task['done'] != prerequisite['done']):
        raise ValueError('Dependency must be an exact task within the same plan/history')


def set_graph(request, origin):
    changes = request['nodes']
    if not isinstance(changes, dict) or not changes:
        raise ValueError('Provide nodes mapping exact task IDs to dependency lists')
    with edit_locks(changes) as repos, plans.locked():
        graph = Graph()
        revisions = []
        for identity, value in changes.items():
            task = graph.task(identity)
            owned(task, origin)
            editable(task)
            if plans.git('rev-parse', '--path-format=absolute', '--git-common-dir', cwd=task['repo']).stdout.strip() != repos[identity]:
                raise ValueError('Task repository changed while locking DAG')
            if identity in graph.children:
                raise ValueError('Expanded parent dependencies are frozen; revise existing child edges')
            if not graph.saved(task):
                raise ValueError('Save the task marker before setting dependencies')
            for edge in edges(value):
                allowed_edge(task, graph.task(edge['id']))
            if task.get('dag_parent'):
                inherited = {edge['id']: edge.get('phase', 'execution') for edge in graph.nodes.get(task['dag_parent'], [])}
                proposed = {edge['id']: edge.get('phase', 'execution') for edge in value}
                if any(dep not in proposed or (phase == 'execution' and proposed[dep] != phase)
                       for dep, phase in inherited.items()):
                    raise ValueError('Child dependencies must retain the parent prerequisites and their strength')
            previous = graph.nodes.get(identity)
            if previous is not None and previous != value:
                reason = request.get('reason')
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError('Revising existing dependencies requires a concrete top-level reason')
                revisions.append(dict(id=identity, previous=previous, dependencies=value, reason=reason))
            graph.nodes[identity] = value
        verified = Graph(graph.data)
        if revisions:
            verified.data.setdefault('history', []).append(dict(origin=origin, at=plans.timestamp(), revisions=revisions))
        plans.write(graph_path(), verified.data)
        return report(verified, origin)


def expand(request, origin):
    """Materialize implementation-only children within one authorized Git task."""
    with plans.locked():
        graph = Graph()
        parent = graph.task(request['parent'])
        owned(parent, origin)
        editable(parent, expansion=True)
        if parent.get('dag_parent') or not graph.saved(parent):
            raise ValueError('Expansion requires a saved root plan task')
        if parent.get('default_push') == 'deny' or not parent.get('auto_merge'):
            raise ValueError('Internal expansion requires explicit merge: auto; use separate selected plan items otherwise')
        import auto_integration
        if not auto_integration.policy(parent):
            raise ValueError('Current saved plan does not permit automatic integration')
        import agent_target
        lines = plans.read_text(Path(parent['source'])).splitlines()
        marker = ' <!-- agent-task:' + parent['id'] + ' -->'
        index = next(i for i, line in enumerate(lines) if line.endswith(marker) and plans.ITEM.match(line))
        nodes, owners, _, _ = agent_target.scopes(lines)
        if 'branch' in (nodes[owners[index]]['config'] or {}):
            raise ValueError('Explicit branch assignment cannot be silently split')
        children = request['tasks']
        if not isinstance(children, list) or len(children) < 2:
            raise ValueError('Expansion needs at least two distinct implementation steps')
        ids = {}
        for child in children:
            key = child['key']
            if (not isinstance(key, str) or not re.fullmatch('[a-zA-Z0-9_-]+', key)
                    or key in ids or not isinstance(child['description'], str)
                    or not child['description'].strip() or any(c in child['description'] for c in '\r\n\0')):
                raise ValueError('Each child requires a unique stable key and single-line scoped description')
            ids[key] = uuid.uuid5(uuid.UUID(parent['id']), key).hex
        if parent['id'] in graph.children:
            if graph.children[parent['id']] == list(ids.values()):
                return report(graph, origin)  # Durable idempotence, never restart children.
            raise ValueError('Parent already expanded; revise existing child edges instead')
        new_records = {}
        for child in children:
            identity = ids[child['key']]
            dependencies = [dict(edge, id=ids.get(edge['id'], edge['id']))
                            for edge in child.get('dependencies', [])]
            inherited = {edge['id']: edge for edge in graph.nodes.get(parent['id'], [])}
            for edge in edges(dependencies):
                if edge['id'] not in ids.values():
                    allowed_edge(parent, graph.task(edge['id']))
                previous = inherited.get(edge['id'])
                if previous and previous.get('phase', 'execution') == 'execution' and edge.get('phase') == 'integration':
                    raise ValueError('Child cannot weaken an inherited execution prerequisite')
                inherited[edge['id']] = edge
            graph.nodes[identity] = list(inherited.values())
            task = {key: parent[key] for key in ('source', 'done', 'repo', 'continuation_origin', 'auto_merge')}
            if parent.get('verify_cache'):
                task['verify_cache'] = parent['verify_cache']
            task.update(id=identity, dag_parent=parent['id'], description=child['description'],
                        default_push=parent.get('default_push'), progress=dict(
                            state='pending', actor='coordinator', summary=child['description'],
                            next='Delegate only this authorized child: ' + child['description'],
                            actions=[], authorized=True, scope='execute'))
            new_records[identity] = task
        graph.children[parent['id']] = list(ids.values())
        verified = Graph(graph.data)
        # Validate the graph first; interrupted writes are invisible to all gates
        # until membership is committed. Deterministic IDs make retry safe.
        for identity, task in new_records.items():
            path = plans.record(identity)
            if path.exists() and load_task(identity) != task:
                raise ValueError('Existing child record differs; reconcile interrupted expansion')
        for identity, task in new_records.items():
            plans.write(plans.record(identity), task)
        plans.write(graph_path(), verified.data)
        return report(verified, origin)


def launchable(task, status):
    """One projection of executable coordinator work; never grants authority."""
    progress = task.get('progress') or {}
    return (status['state'] == 'ready' and not task.get('completed') and not task.get('merged')
            and not task.get('binding') and not task.get('branches')
            and progress.get('actor') == 'coordinator' and progress.get('authorized') is True
            and progress.get('state') in ('pending', 'running')
            and progress.get('scope', 'execute') == 'execute')


def report(graph, origin):
    result = {}
    for identity in sorted(graph.members()):
        task = graph.task(identity)
        if task.get('continuation_origin') == origin:
            status = graph.status(identity, 'execution')
            integration = graph.status(identity)
            result[identity] = dict(status, integration=integration, dependencies=graph.nodes.get(identity, []),
                                    children=graph.children.get(identity, []), description=task.get('description'),
                                    parent=task.get('dag_parent'), branch=task.get('branch'),
                                    launchable=launchable(task, status))
    return dict(tasks=result, waves=[[i for i in wave if i in result] for wave in graph.waves
                                    if any(i in result for i in wave)],
                execution_waves=[[i for i in wave if i in result] for wave in graph.execution_waves
                                 if any(i in result for i in wave)])


def command(request):
    origin = cockpit_actions.origin(request)
    op = request['op']
    if op == 'set':
        return set_graph(request, origin)
    if op == 'expand':
        return expand(request, origin)
    if op == 'status':
        return report(Graph(), origin)
    raise ValueError('DAG operation must be set, expand or status')


def gate(task, *, cwd=None, phase='integration'):
    Graph().gate(task, cwd=cwd, phase=phase)


def marker_task(task):
    return Graph().marker_task(task) if task.get('dag_parent') else task


def selected_by(identity, selected, origin):
    if identity in selected:
        return True
    graph = Graph()
    if graph.parents.get(identity) not in selected:
        return False
    task = graph.task(identity)
    root = graph.marker_task(task)
    return root.get('continuation_origin') == origin


def status(task, phase='integration'):
    graph = Graph()
    if task['id'] in graph.members() or task.get('dag_parent'):
        return graph.status(task['id'], phase)
    return dict(state='ready', reason='No task dependencies')
