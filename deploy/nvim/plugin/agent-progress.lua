vim.api.nvim_create_user_command('CodexTasks', function(opts)
  require('agent_config_progress').open(opts.args, opts.bang)
end, { nargs = '?', complete = 'dir', bang = true,
  desc = 'Watch durable Codex reports; ! cleans explicitly completed owned windows' })
