return function(module, chat)
  local handoff = require('agent_config_handoff')
  local focus, call = module.focus_origin, handoff.call
  local original_request = chat.current_request
  local draft = vim.deepcopy(chat._cockpit.draft)
  local other = { _cockpit = { queue = {}, draft = { 'B draft stays' } } }
  local source = { _cockpit = { queue = {}, draft = { 'Research draft stays' } } }
  local routed = {}
  handoff.call = function(request)
    assert(request.op == 'route' and request.origin == '/A-origin.json')
    -- The existing handoff route selects a successor without rewriting provenance.
    return { identity = { workspace = 'workspace', adapter = 'codex', session = 'A-successor' } }
  end
  module.focus_origin = function(identity)
    table.insert(routed, identity.session)
    assert(identity.session == 'A-successor', 'B must receive no message')
    return chat
  end
  chat.current_request = {} -- Keep delivery queued, exercising the actual FIFO.
  local before = #chat._cockpit.queue
  local payload = 'Research only: original request; A leads, B remains separately owned.'
  local result = { continuations = { { origin = '/A-origin.json', content = payload, request = 'Research only', reselection = false } } }
  module.route_existing(source, result)
  assert(#chat._cockpit.queue == before + 1)
  local entry = chat._cockpit.queue[#chat._cockpit.queue]
  assert(entry.content:sub(1, #payload) == payload)
  assert(entry.selected_request and entry.claim and entry.complete)
  assert(entry.content:find('answering/investigating only, never implementation', 1, true))
  assert(#routed == 1 and #other._cockpit.queue == 0 and #source._cockpit.queue == 0)
  assert(other._cockpit.draft[1] == 'B draft stays' and source._cockpit.draft[1] == 'Research draft stays')
  assert(vim.deep_equal(chat._cockpit.draft, draft))
  local poll, polls = chat._cockpit.continuation_poll, 0
  chat._cockpit.continuation_poll = function() polls = polls + 1 end
  result.continuations[1].reselection = true
  module.route_existing(chat, result)
  assert(polls == 1 and #chat._cockpit.queue == before + 1, 'Pure owner reselection must retain continuation checks')
  module.focus_origin = function() return nil end
  assert(not pcall(module.route_existing, source, result), 'Unavailable owner must fail without fallback')
  assert(#chat._cockpit.queue == before + 1 and #other._cockpit.queue == 0)
  table.remove(chat._cockpit.queue)
  chat.current_request = original_request
  chat._cockpit.continuation_poll = poll
  module.focus_origin, handoff.call = focus, call
  vim.fn.writefile({ 'verified' }, vim.env.TASK_BASE .. '/owner-routing-verified')
end
