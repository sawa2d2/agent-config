-- Isolated launcher, plan and finalization records shared by the two cockpit checks.
return function(f)
  local old, uncertain, successor = string.rep('5', 32), string.rep('6', 32), string.rep('7', 32)
  local plan = string.rep('4', 32)
  local records = vim.env.TASK_REPO .. '/.codex-tasks/'
  local function worker(id, fields)
    fields.id, fields.ocp_origin = id, f.origin
    fields.plan_tasks = { plan }
    f.json(records .. id .. '.json', fields)
    f.json(f.origin .. '.workers/' .. id .. '.json', { id = id, repo = vim.env.TASK_REPO })
  end
  local failed = { branch = 'feat/original', launch = 'failed', pane = vim.NIL, report = vim.NIL,
    worktree = vim.NIL, session = vim.NIL, tmux_server = vim.NIL,
    launch_error = "Command '('gwt-path', '-b', 'feat/original')' returned non-zero exit status 1.",
    created_at = '2026-01-01T00:00:00+00:00' }
  worker(old, failed)
  local pending = vim.deepcopy(failed)
  pending.worktree, pending.session, pending.tmux_server = vim.env.TASK_REPO, '$7', '12345'
  pending.pane, pending.launch_error = '%17', "timed out waiting for the worker's explicit running/completed report"
  local function add_uncertain() worker(uncertain, pending) end
  local receipt = { kind = 'git-squash', commit = string.rep('d', 40) }
  worker(successor, { branch = 'feat/worker', created_at = '2026-01-02T00:00:00+00:00',
    launch = 'verified', report = { state = 'completed' }, finalized = receipt })
  f.json(vim.env.XDG_STATE_HOME .. '/agent-config/plan-tasks/' .. plan .. '.json', {
    id = plan, continuation_origin = f.origin, branch = 'refs/heads/feat/worker',
    binding = vim.env.TASK_REPO .. '/.git/plan-binding', completed = true, merged = true, receipt = receipt,
  })
  return old, uncertain, add_uncertain, successor
end
