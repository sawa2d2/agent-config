#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
PYTHONPATH="$root/lib" MPLBACKEND=Agg python3 - "$root" <<'PY'
import math
import os
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from ai_stats import arguments, main, parse_time
from ai_stats import bob, claude, codex, graph

root = sys.argv[1]
for agent in ('claude', 'bob', 'codex'):
    with patch('sys.argv', ['aistats', agent, '--graph', '--split', '2026-11-28T05:18:00+09:00']):
        assert arguments().graph
    # JSON keeps its existing precedence and never imports matplotlib.
    with patch('sys.argv', ['aistats', agent, '--json', '--graph']), \
         patch.object(sys.modules[f'ai_stats.{agent}'], 'read_sessions', return_value=[]), \
         patch('ai_stats.graph.show_graph') as show:
        main()
        show.assert_not_called()
    with patch('sys.argv', ['aistats', agent, '--graph', '--since', '2026-11-23',
                            '--split', '2026-11-28T05:18:00+09:00']), \
         patch.object(sys.modules[f'ai_stats.{agent}'], 'read_sessions', return_value=[]), \
         patch('ai_stats.graph.show_graph') as show:
        main()
        assert show.call_args.args[0] == []
        assert show.call_args.args[1].cut == parse_time('2026-11-28T05:18:00+09:00')

# -S excludes optional site packages even on machines with matplotlib installed.
with tempfile.TemporaryDirectory() as home:
    result = subprocess.run([sys.executable, '-S', root + '/bin/aistats', 'codex', '--graph'],
                            env={**os.environ, 'CODEX_HOME': home}, capture_output=True, text=True)
assert result.returncode != 0 and 'matplotlib and a GUI toolkit are required' in result.stderr, result.stderr
assert 'Traceback' not in result.stderr

try:
    import matplotlib.pyplot as plt
except ImportError:
    print('PASS: graph CLI and missing-dependency handling; SKIP: rendering (matplotlib unavailable)')
    sys.exit(0)

def stamp(day):
    return parse_time(f'2026-11-{day:02d}T12:00:00+09:00')

args = SimpleNamespace(agent='codex', window='1d', windows=0, cut=None)
for backend in (claude, codex, bob):
    args.agent = backend.__name__.rsplit('.', 1)[-1]
    sessions = []
    for day, value in ((23, 10), (24, 0), (28, 20), (29, None)):
        if backend is claude and value is None:
            continue
        row = {'id': str(day), 'start': stamp(day), 'requests': 1, 'weighted': value,
               'cache_write': 0, 'cache_read': 0, 'task_cost': value, '_models': []}
        if backend is claude:
            row['request_times'] = [(stamp(day), value, 0, 0)]
        elif backend is codex:
            row['request_times'] = [{**dict.fromkeys(codex.TOKEN_FIELDS, 0),
                                     'input': value, 'weighted': value, 'time': stamp(day)}]
        else:
            row['request_times'] = [({'spend': {'cost': value, 'contextTokens': 0}},
                                     int(stamp(day).timestamp() * 1000))]
        sessions.append(row)
    fig = graph.plot_windows(plt, sessions, args, backend)
    values = list(fig.axes[1].lines[0].get_ydata())
    assert values[:2] == [10, 20], (args.agent, values)
    dates = list(fig.axes[0].lines[0].get_xdata())
    assert len(dates) >= 2
    assert all(value.hour == 0 and value.tzinfo is not None for value in dates)
    if backend is not claude:
        assert math.isnan(values[2]), values
    fig.canvas.draw()
    plt.close(fig)
    # Whole-session weeks and explicit request windows use the same backend data.
    for spec in ('week', '1w', '5h'):
        args.window = spec
        fig = graph.plot_windows(plt, sessions, args, backend)
        fig.canvas.draw()
        plt.close(fig)
    args.window = '1d'
    fig = graph.plot_windows(plt, [], args, backend)
    assert fig.axes[0].texts[0].get_text() == 'No matching windows'
    plt.close(fig)
    args.cut = parse_time('2026-11-28T05:18:00+09:00')
    fig = graph.plot_windows(plt, sessions, args, backend)
    assert len(fig.axes) == 3
    for ax in fig.axes:
        assert not ax.patches  # Split is a time marker, not a session-summary bar.
        assert list(ax.lines[1].get_xdata()) == [args.cut, args.cut]
    split_values = list(fig.axes[1].lines[0].get_ydata())
    assert split_values[:2] == values[:2]  # Same daily aggregates with or without split.
    if backend is not claude:
        assert math.isnan(split_values[2])
    fig.canvas.draw()
    plt.close(fig)
    args.cut = None

try:
    graph.show_graph([], args, backend)
except SystemExit as exc:
    assert 'interactive matplotlib GUI backend is required' in str(exc)
else:
    raise AssertionError('Agg must not silently succeed or write a file')

fig = plt.figure()
with patch.object(graph, 'plot_windows', return_value=fig), \
     patch.object(fig.canvas, 'required_interactive_framework', 'tk'), \
     patch.object(plt, 'show') as show:
    graph.show_graph([], args, backend)
    show.assert_called_once_with(block=True)
plt.close('all')
print('PASS: graph CLI, window lines/split markers, unknown/zero/empty data and interactive display dispatch')
PY
