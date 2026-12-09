'use strict';
const $ = id => document.getElementById(id);
const node = (tag, text = '') => Object.assign(document.createElement(tag), {textContent: text});
let token = sessionStorage.getItem('plan-web-token') || '';
let items = [], selected = null, busy = false, fresh = false, editor = null;
const drafts = new Map();
const remember = () => { if (selected && editor) drafts.set(selected.id, editor.value); };
const status = text => { $('status').textContent = text; };
const request = async body => {
  const response = await fetch('/api', {method: 'POST', headers: {'Content-Type': 'application/json', Authorization: `Bearer ${token}`}, body: JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok || result.error) throw new Error(`${result.code || response.status}: ${result.error || 'Request failed'}`);
  return result;
};
function list() {
  $('list').replaceChildren();
  const query = $('search').value.toLowerCase();
  for (const item of items.filter(item => [item.title, item.request, item.category, item.owner].join(' ').toLowerCase().includes(query))) {
    const button = node('button', `${item.title} · ${item.category} · ${item.owner || 'Unavailable'}`);
    button.disabled = busy || !fresh;
    button.onclick = () => { remember(); selected = item; detail(); };
    $('list').append(button);
  }
}
function detail() {
  $('detail').replaceChildren(); editor = null;
  if (!selected) return;
  const item = selected;
  $('detail').append(node('h2', item.title), node('p', item.request));
  if (item.response) $('detail').append(node('p', `Previous response: ${item.response}`));
  const deferred = item.category === 'verification' && item.delivery === 'sent' && ['I will do it now', 'これからやる'].includes(item.response);
  const add = (label, choice, answer = () => '') => {
    const button = node('button', label); button.disabled = busy || !fresh;
    button.onclick = () => submit(choice, answer()); $('detail').append(button);
  };
  if (item.delivery && !deferred) {
    $('detail').append(node('p', `Delivery ${item.delivery}. Refresh to check status.`));
  } else if (['merge', 'permission'].includes(item.category)) {
    if (item.reply?.content) {
      $('detail').append(node('p', 'Registered approval to send:'), node('pre', item.reply.content));
      add('Send registered approval', 'registered');
    } else $('detail').append(node('p', 'No registered approval; send unavailable.'));
  } else {
    if (item.accepts_custom !== false) {
      const label = node('label', 'Answer'); editor = node('textarea');
      editor.value = drafts.get(item.id) || '';
      editor.oninput = remember; label.append(editor); $('detail').append(label);
    }
    const answer = () => editor.value;
    if (item.category === 'decision') {
      for (const candidate of item.candidates || []) add(candidate, 'candidate', () => candidate);
      if (editor) add('Send answer', 'other', answer);
    } else if (item.category === 'verification') {
      add('Worked', 'verify-worked'); add('Failed', 'verify-failed', answer); add('Defer', 'verify-defer'); add('Send result', 'other', answer);
    } else if (item.category === 'manual') {
      add('Done', 'manual-done', answer); add('No longer needed', 'manual-unneeded', answer);
    }
  }
  const cancel = node('button', 'Cancel'); cancel.disabled = busy;
  cancel.onclick = () => { remember(); selected = null; detail(); }; $('detail').append(cancel);
}
function controls() {
  $('refresh').disabled = busy; $('logout').disabled = busy;
  $('login').querySelectorAll('input,button').forEach(el => { el.disabled = busy; });
}
async function load() {
  if (busy) return;
  remember(); busy = true; fresh = false; controls(); list(); detail(); status('Loading…');
  try {
    items = (await request({op: 'list'})).items;
    selected = items.find(item => item.id === selected?.id) || null;
    fresh = true; status(items.length ? `${items.length} requests` : 'No action required.');
  } catch (error) { status(error.message); }
  finally { busy = false; controls(); list(); detail(); }
}
async function submit(choice, answer) {
  if (busy || !fresh || !selected) return;
  remember(); const item = selected;
  busy = true; fresh = false; controls(); list();
  $('detail').querySelectorAll('button,textarea').forEach(el => { el.disabled = true; });
  try {
    await request({op: 'submit', id: item.id, revision: item.revision, choice, answer});
    if (choice !== 'verify-defer') drafts.delete(item.id);
    status(choice === 'verify-defer' ? 'Deferred. This verification remains actionable. Refresh to report the result.' : 'Response sent. Refresh to check status.');
  } catch (error) { status(error.message); }
  finally {
    busy = false; controls(); editor = null;
    $('detail').replaceChildren(node('p', 'Refresh and review the current request before replying again.'));
  }
}
$('login').onsubmit = event => {
  event.preventDefault(); if (busy) return;
  drafts.clear(); token = $('token').value.trim(); sessionStorage.setItem('plan-web-token', token); $('token').value = '';
  selected = null; editor = null; load();
};
$('refresh').onclick = load;
$('search').oninput = list;
$('logout').onclick = () => {
  drafts.clear();
  sessionStorage.removeItem('plan-web-token'); token = ''; items = []; selected = null; fresh = false; list(); detail(); status('Token and drafts forgotten.');
};
if (token) load();
