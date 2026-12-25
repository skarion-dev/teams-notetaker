'use strict'; const $=id=>document.getElementById(id);let token='',page='Communications',audioURL=null;
let me = null;
let signin = { enabled: false, misconfigured: false };
const RANK = { none: 0, member: 1, manager: 2, admin: 3 };
const ROLE_HELP = {
  none: 'None: can sign in but sees nothing.',
  member:
    'Member: sees unrestricted records whose confirmed candidates are all granted to them, and records granted '
    + 'one by one.',
  manager:
    'Manager: sees every unrestricted record and restricted ones granted to them; imports, edits candidates, '
    + 'confirms links.',
  admin: 'Admin: sees and does everything, including deletion, restriction, coverage, audit and people.',
};
const el=(tag,text,cls)=>{const x=document.createElement(tag);if(text!==undefined)x.textContent=String(text);if(cls)x.className=cls;return x};
const add=(parent,...items)=>{for(const i of items)parent.append(i);return parent}; const card=()=>el('div',undefined,'card');
function btn(text,fn){const b=el('button',text);b.onclick=()=>run(fn);return b}function input(placeholder,type='text'){const x=el('input');x.placeholder=placeholder;x.type=type;return x}function select(values){const x=el('select');for(const v of values){const o=el('option',v);o.value=v;x.append(o)}return x}function heading(text){$('view').replaceChildren(el('h2',text));return $('view')}
function can(role) {
  return Boolean(me) && RANK[me.role] >= RANK[role];
}

async function request(url, opts = {}) {
  const headers = { ...opts.headers, 'X-Cortex': '1' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const response = await fetch(url, { ...opts, headers });
  if (response.status === 401 && me) {
    signedOut();
    throw Error('Your session has ended. Sign in again.');
  }
  return response;
}

async function api(path, body, method = 'POST') {
  const opts = {};
  if (method === 'DELETE') opts.method = method;
  if (body !== undefined) {
    opts.method = method;
    if (body instanceof FormData) {
      opts.body = body;
    } else {
      opts.headers = { 'Content-Type': 'application/json' };
      opts.body = JSON.stringify(body);
    }
  }
  const response = await request('/api/' + path, opts);
  if (!response.ok) throw Error('Request failed: ' + response.status + ' ' + (await response.text()).slice(0, 500));
  return response.json();
}
async function run(fn){$('error').textContent='';try{await fn()}catch(e){$('error').textContent=e.message}}
function comm(parent,r){const c=card();add(c,el('h3',r.title),el('p',`${r.occurred} · ${r.source} · ${r.status}`,'muted'),btn('Open',()=>detail(r.id)));parent.append(c)}
async function communications(){const v=heading('Communications');const q=input('Search original + English text');const s=select(['','queued','processing','ready','failed']);const out=el('div');async function load(){out.replaceChildren();const rows=await api('communications?q='+encodeURIComponent(q.value)+'&status='+encodeURIComponent(s.value));for(const r of rows)comm(out,r);if(!rows.length)out.append(el('p','No matching records.','muted'))}add(v,add(el('div',undefined,'row'),q,s,btn('Search / refresh',load)),out);await load()}
async function detail(id) {
  const r = await api('communications/' + encodeURIComponent(id));
  const v = heading(r.title);
  const reload = () => detail(id);
  const actions = add(el('div', undefined, 'row'), btn('Back', () => show(page)));
  if (can('manager')) {
    actions.append(btn('Retry / reanalyze', async () => {
      await api('communications/' + id + '/retry', {});
      await reload();
    }));
  }
  add(v, el('p', `${r.occurred} · ${r.status} · ${r.source}`, 'muted'), actions);
  if (can('admin')) v.append(deletion(id), restriction(r, reload));
  if (r.error) v.append(el('p', 'Processing error: ' + r.error));
  if (r.media) v.append(btn('Load source audio/video', () => loadMedia(id, v)));
  const a = r.analysis || {};
  const warnings = a.warnings || [];
  add(
    v,
    el('h3', 'Summary / review required'),
    el('p', a.summary || (warnings.length ? '' : 'Not processed')),
    el('p', warnings.join(' '), 'muted'),
    el('h3', 'Candidate associations'),
  );
  associations(v, r, id, reload);
  transcript(v, r, a, id, reload);
  add(
    v,
    el('h3', 'Evidence-linked extracted items'),
    el('pre', JSON.stringify({ commitments: r.commitments, decisions: a.decisions, concerns: a.concerns }, null, 2)),
  );
}

function restriction(r, reload) {
  const box = card();
  add(
    box,
    el('p', r.restricted ? 'Restricted' : 'Not restricted'),
    el('p', 'For HR, legal and similar: a restricted record opens only for administrators and for people granted '
      + 'this one record.', 'muted'),
    el('p', 'Record ID: ' + r.id, 'muted'),
    btn(r.restricted ? 'Remove restriction' : 'Restrict', async () => {
      await api('communications/' + encodeURIComponent(r.id) + '/restrict', { restricted: !r.restricted });
      await reload();
    }),
  );
  return box;
}

async function loadMedia(id, parent) {
  const response = await request('/api/communications/' + encodeURIComponent(id) + '/audio');
  if (!response.ok) throw Error('Media unavailable');
  if (audioURL) URL.revokeObjectURL(audioURL);
  audioURL = URL.createObjectURL(await response.blob());
  const player = el('audio');
  player.src = audioURL;
  player.controls = true;
  parent.append(player);
}

function associations(v, r, id, reload) {
  const decide = async (candidate, accept) => {
    await api('communications/' + id + '/review', { candidate_id: candidate, accept });
    await reload();
  };
  for (const link of r.links) {
    const c = card();
    const state = link.reviewed === 1 ? 'confirmed' : link.reviewed === -1 ? 'rejected' : 'pending';
    c.append(el('p', `${link.name} · ${link.reason} · ${state}`));
    if (can('manager')) {
      add(
        c,
        btn('Confirm', () => decide(link.candidate_id, true)),
        btn('Reject', () => decide(link.candidate_id, false)),
      );
    }
    v.append(c);
  }
  if (can('manager')) {
    const candidate = input('Candidate ID');
    add(v, candidate, btn('Add verified association', () => decide(candidate.value, true)));
  }
}

function transcript(v, r, a, id, reload) {
  v.append(el('h3', 'Timestamped transcript'));
  const translations = new Map((a.translations || []).map(x => [x.segment_id, x.text]));
  for (const s of r.effective_segments || []) {
    const c = card();
    c.id = s.id;
    const when = s.timed ? s.start.toFixed(1) + 's' : 'untimed';
    const flag = s.review ? ' · ASR review' : '';
    add(c, el('small', `${s.id} · ${when} · ${s.speaker}${flag}`, 'muted'), el('p', s.text));
    if (s.corrected) c.append(el('p', 'Original: ' + (r.segments.find(x => x.id === s.id) || {}).text, 'muted'));
    const edit = el('textarea');
    edit.value = s.text;
    const editor = el('details');
    add(editor, el('summary', 'Correct transcript (preserves raw)'), edit, btn('Save / reanalyze', async () => {
      await api('communications/' + id + '/corrections', { segment_id: s.id, text: edit.value });
      await reload();
    }));
    c.append(editor);
    if (translations.has(s.id)) c.append(el('p', 'English: ' + translations.get(s.id), 'muted'));
    v.append(c);
  }
}
function deletion(id){const box=el('div');function ask(){const b=btn('Delete',()=>{const yes=btn('Confirm delete',async()=>{await api('communications/'+encodeURIComponent(id),undefined,'DELETE');await show(page)});yes.className='danger';box.replaceChildren(el('p','Delete this communication, its recording and everything derived from it? This cannot be undone.'),add(el('div',undefined,'row'),yes,btn('Cancel',ask)))});b.className='danger';box.replaceChildren(b)}ask();return box}
async function ingest() {
  const v = heading('Import authorized communication');
  const title = input('Title');
  const participants = input('Participant emails, comma separated');
  const kind = select(['meeting', 'dictation', 'email', 'interview', 'engineering']);
  const text = el('textarea');
  const file = input('', 'file');
  const consent = input('', 'checkbox');
  text.placeholder = 'Paste transcript / VTT';
  file.accept = '.wav,.mp3,.m4a,.mp4,.flac,.ogg,.webm';
  const submit = async () => {
    const people = participants.value.split(',').map(x => x.trim()).filter(Boolean);
    const audio = file.files.length;
    let body;
    if (audio) {
      body = new FormData();
      const fields = {
        file: file.files[0],
        title: title.value,
        participants: JSON.stringify(people),
        consent: String(consent.checked),
        kind: kind.value,
      };
      for (const [name, value] of Object.entries(fields)) body.append(name, value);
    } else {
      body = { title: title.value, text: text.value, participants: people, kind: kind.value, consent: consent.checked };
    }
    const r = await api('ingest/' + (audio ? 'audio' : 'text'), body);
    if (r.deleted) throw Error('This item was deleted earlier and was not imported again.');
    if (r.exists) throw Error('This item is already stored.');
    await detail(r.id);
  };
  add(
    v,
    el('p', 'Import only authorized recordings or transcripts. Audio requires a configured speech worker.'),
    title,
    participants,
    kind,
    el('h3', 'Transcript'),
    text,
    el('h3', 'Or audio'),
    file,
    add(el('label'), consent, document.createTextNode(' I confirm required recording and processing authorization.')),
    btn('Submit', submit),
  );
}
async function candidates() {
  const v = heading('Candidate directory');
  if (can('manager')) v.append(candidateForm());
  for (const c of await api('candidates')) {
    const box = card();
    add(
      box,
      el('h3', `${c.name} · ${c.id}`),
      el('p', `${c.owner || 'No owner'} · ${c.department || 'No department'}`, 'muted'),
      btn('Timeline', async () => {
        const t = heading(c.name + ' · confirmed timeline');
        for (const r of await api('communications?candidate_id=' + encodeURIComponent(c.id))) comm(t, r);
      }),
    );
    v.append(box);
  }
}

function candidateForm() {
  const id = input('Candidate ID');
  const name = input('Full name');
  const email = input('Email');
  const aliases = input('Aliases, comma separated');
  const owner = input('Assigned owner');
  const department = input('Department (empty keeps it)');
  department.maxLength = 100;
  const save = btn('Save', async () => {
    const item = {
      id: id.value,
      name: name.value,
      email: email.value,
      aliases: aliases.value.split(',').map(x => x.trim()).filter(Boolean),
      owner: owner.value,
    };
    // Left out when empty, so that saving again keeps the stored department.
    if (department.value.trim()) item.department = department.value.trim();
    await api('candidates', item);
    await candidates();
  });
  return add(el('div', undefined, 'row'), id, name, email, aliases, owner, department, save);
}
async function review(){const v=heading('Identity review queue');for(const r of await api('review')){const c=card();add(c,el('p',`${r.title} → ${r.name} (${r.reason})`),btn('Inspect source',()=>detail(r.communication_id)),btn('Confirm',async()=>{await api('communications/'+r.communication_id+'/review',{candidate_id:r.candidate_id,accept:true});await review()}),btn('Reject',async()=>{await api('communications/'+r.communication_id+'/review',{candidate_id:r.candidate_id,accept:false});await review()}));v.append(c)}}
async function commitments(){const v=heading('Commitment review');for(const r of await api('commitments')){const c=card();const s=select(['proposed','confirmed','done','dismissed']);s.value=r.state;add(c,el('h3',r.description),el('p',`${r.owner||'Unassigned'} · ${r.due||'No explicit due date'} · ${r.segment_id}`,'muted'),btn('Evidence',()=>detail(r.communication_id)),s,btn('Update',async()=>{await api('commitments/'+r.id,{state:s.value});await commitments()}));v.append(c)}}
async function coverage(){const v=heading('Recording coverage'),d=await api('coverage');add(v,el('p',d.scope,'muted'),el('pre',JSON.stringify(d.counts,null,2)));for(const r of d.calls){const c=card(),s=select(['unreconciled','missing','consent_declined','policy_excluded','access_restricted','recording_failed','captured']),cid=input('Communication ID (captured only)'),note=input('Review justification');s.value=r.disposition;cid.value=r.communication_id||'';note.value=r.note||'';add(c,el('p',`${r.kind||'Call'} · ${r.started} · ${r.id}`),s,cid,note,btn('Reconcile',async()=>{await api('calls/'+encodeURIComponent(r.id)+'/disposition',{disposition:s.value,communication_id:cid.value||null,note:note.value});await coverage()}));v.append(c)}add(v,el('h3','Sync health'),el('pre',JSON.stringify(d.sync_runs,null,2)))}
async function ask(){const v=heading('Ask Cortex'),q=el('textarea'),cid=input('Optional confirmed candidate ID'),out=card();q.placeholder='Ask a question in Bangla, Banglish or English';add(v,q,cid,btn('Search evidence',async()=>{let r=await api('ask',{question:q.value,candidate_id:cid.value||null});out.replaceChildren(el('p',r.answer),el('p',r.mode,'muted'));for(const s of r.sources)add(out,el('p',`${s.ref||''} ${s.title} · ${s.segment_id} · ${s.text}`),btn('Open source',()=>detail(s.communication_id)))}),out)}
async function audit() {
  const v = heading('Audit trail');
  for (const row of await api('audit')) {
    const who = row.actor_name || row.actor;
    const what = [row.at, who, row.event, row.target, row.detail].filter(Boolean).join(' · ');
    v.append(el('p', what, 'card'));
  }
}

async function people() {
  const v = heading('People');
  for (const role of Object.keys(ROLE_HELP)) v.append(el('p', ROLE_HELP[role], 'muted'));
  const [users, known] = await Promise.all([api('users'), api('candidates')]);
  if (!users.length) v.append(el('p', 'Nobody has signed in yet.', 'muted'));
  for (const user of users) v.append(personCard(user, known));
}

function personCard(user, known) {
  const path = 'users/' + encodeURIComponent(user.id);
  const box = card();
  const role = select(Object.keys(ROLE_HELP));
  role.value = user.role;
  const save = btn('Save role', async () => {
    await api(path, { role: role.value });
    await people();
  });
  // Nobody can change their own role.
  role.disabled = save.disabled = user.id === me.id;
  add(
    box,
    el('h3', user.name || user.username || user.id),
    el('p', `${user.username || ''} · last sign-in ${user.last_login || 'never'}`, 'muted'),
    add(el('div', undefined, 'row'), role, save),
  );
  for (const grant of user.grants) {
    const found = grant.kind === 'candidate' && known.find(c => c.id === grant.value);
    const label = grant.kind === 'communication' ? 'single record' : grant.kind;
    const value = found ? `${found.name} (${grant.value})` : grant.value;
    const remove = btn('Remove', async () => {
      const query = new URLSearchParams({ kind: grant.kind, value: grant.value });
      await api(path + '/grants?' + query, undefined, 'DELETE');
      await people();
    });
    box.append(add(el('div', undefined, 'row'), el('span', `${label}: ${value}`), remove));
  }
  box.append(grantForm(path, known));
  return box;
}

function grantForm(path, known) {
  const kind = select(['candidate', 'department', 'communication']);
  kind.options[2].textContent = 'single record';
  const candidate = el('select');
  for (const c of known) {
    const option = el('option', `${c.name} (${c.id})`);
    option.value = c.id;
    candidate.append(option);
  }
  const value = input('Department or record ID');
  const pick = () => {
    candidate.hidden = kind.value !== 'candidate';
    value.hidden = kind.value === 'candidate';
    value.placeholder = kind.value === 'department' ? 'Department' : 'Record ID';
  };
  kind.onchange = pick;
  pick();
  const grant = btn('Add grant', async () => {
    const chosen = kind.value === 'candidate' ? candidate.value : value.value.trim();
    await api(path + '/grants', { kind: kind.value, value: chosen });
    await people();
  });
  return add(el('div', undefined, 'row'), kind, candidate, value, grant);
}
const views = {
  'Communications': [communications, 'member'],
  'Import': [ingest, 'manager'],
  'Candidates': [candidates, 'member'],
  'Identity review': [review, 'manager'],
  'Commitments': [commitments, 'member'],
  'Coverage': [coverage, 'admin'],
  'Ask Cortex': [ask, 'member'],
  'Audit': [audit, 'admin'],
  'People': [people, 'admin'],
};

function dropAudio() {
  if (audioURL) URL.revokeObjectURL(audioURL);
  audioURL = null;
}

async function show(p) {
  page = p;
  dropAudio();
  await views[p][0]();
}

function signedOut() {
  me = null;
  token = '';
  page = 'Communications';
  dropAudio();
  $('nav').replaceChildren();
  $('status').textContent = 'Not signed in';
  $('signout').hidden = true;
  const v = heading('Sign in');
  if (signin.enabled) {
    const link = el('a', 'Sign in with Microsoft', 'signin');
    link.href = '/auth/login';
    v.append(link);
  }
  if (signin.misconfigured) v.append(el('p', 'Sign-in is set up incompletely on the server, so it is off.', 'muted'));
  const field = input('Administrator token', 'password');
  field.autocomplete = 'off';
  const connect = async () => {
    token = field.value;
    field.value = '';
    if (!(await enter())) {
      token = '';
      throw Error('That token was not accepted.');
    }
  };
  field.onkeydown = event => {
    if (event.key === 'Enter') run(connect);
  };
  const details = el('details');
  details.open = !signin.enabled;
  const row = add(el('div', undefined, 'row'), field, btn('Connect', connect));
  add(details, el('summary', 'Use the administrator token'), row);
  v.append(details);
}

async function enter() {
  const response = await request('/api/me');
  if (!response.ok) return false;
  const person = await response.json();
  if (!person.id) return false;
  me = person;
  $('status').textContent = `${me.name || me.id} · ${me.role}`;
  $('signout').hidden = false;
  $('nav').replaceChildren();
  const allowed = Object.keys(views).filter(p => can(views[p][1]));
  for (const p of allowed) $('nav').append(btn(p, () => show(p)));
  if (allowed.length) {
    await show('Communications');
  } else {
    const v = heading('No access yet');
    v.append(el('p', `You are signed in as ${me.name || me.id}. An administrator needs to give you access.`));
  }
  return true;
}

async function signOut() {
  if (!token) {
    const response = await request('/auth/logout', { method: 'POST' });
    if (!response.ok) throw Error('Sign out failed: ' + response.status);
  }
  signedOut();
}

async function start() {
  const query = new URLSearchParams(location.search);
  const failed = query.get('signin') === 'failed';
  if (failed) history.replaceState(null, '', location.pathname);
  const status = await fetch('/auth/status');
  if (status.ok) signin = await status.json();
  if (!(await enter())) signedOut();
  if (failed) $('error').textContent = 'Sign-in did not work. Please try again.';
}

$('signout').onclick = () => run(signOut);
run(start);
