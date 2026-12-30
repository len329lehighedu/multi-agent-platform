const $ = (selector) => document.querySelector(selector);
const SVG = 'http://www.w3.org/2000/svg';
const STAGES = ['intake', 'planning', 'architecture', 'building', 'qa', 'review'];
const HUB = { id: 'project_manager', name: 'Project Manager', role: 'Leads the team' };
const SPECIALISTS = [
  { id: 'researcher', name: 'Researcher', role: 'Model, inputs, algorithm', gives: 'Research brief' },
  { id: 'designer', name: 'Designer', role: 'Page sections, plots, layout', gives: 'Page spec' },
  { id: 'builder', name: 'Module Builder', role: 'System, code, fixes', gives: 'Module files' },
  { id: 'tester', name: 'Tester', role: 'Test plan, evidence', gives: 'Test report' },
];
const AGENT_ICON = { project_manager: 'compass', researcher: 'magnifier', designer: 'palette', builder: 'wrench', tester: 'shield-check' };
const NAMES = { [HUB.id]: HUB.name, ...Object.fromEntries(SPECIALISTS.map((a) => [a.id, a.name])) };
const LABELS = { idle: 'Waiting', running: 'Working', waiting: 'Needs you', done: 'Done', failed: 'Failed' };
// Server stage names stay in the data; the console reads them as protocol steps.
const STAGE_LABELS = { intake: 'Scope', planning: 'Plan', architecture: 'Design', building: 'Build', qa: 'Test', review: 'Review' };
const TONE_ICON = { blue: 'arrow', green: 'check', amber: 'alert', red: 'x', '': 'dot' };

const state = { models: {}, tab: 'agents', chatOpen: true, projectId: null, project: null, runId: null, cursor: 0, phase: 'idle', source: null, shown: new Set(), queue: Promise.resolve(), nodes: {}, edges: {}, eventTime: null, asked: '', runKind: null, failure: null, pendingFailure: null, pendingMessages: new Map(), replayUntil: 0, brief: null, briefs: {}, briefBusy: null, briefConfirmed: null, briefRound: null, plan: null, live: [] };

function icon(name, className = '') {
  const node = svg('svg', { class: `icon ${className}`.trim(), 'aria-hidden': 'true' });
  svg('use', { href: `#i-${name}` }, node);
  return node;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function ago(iso) {
  if (!iso) return '';
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return 'just now';
  const units = [[86400 * 365, 'y'], [86400 * 30, 'mo'], [86400, 'd'], [3600, 'h'], [60, 'min']];
  const [size, unit] = units.find(([s]) => seconds >= s);
  return `${Math.floor(seconds / size)} ${unit} ago`;
}

function clock(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

function svg(tag, attrs = {}, parent) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (parent) parent.append(node);
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...options });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(body.error?.message || 'Request failed');
    error.status = response.status;
    error.code = body.error?.code;
    error.data = body.error || {};
    if (['git_missing', 'sign_in'].includes(error.code)) checkComputer(true);
    // A public repo can be read by anyone, so a missing sign-in shows only when GitHub refuses the work.
    if (error.code === 'push_refused') checkComputer().then(() => { if (state.computer?.missing.includes('github')) checkComputer(true); });
    throw error;
  }
  return body;
}

// An agent's face: its icon on a tile in its colour. null for a message that names no agent we know.
function face(agentId) {
  if (!AGENT_ICON[agentId]) return null;
  const tile = el('span', 'face');
  tile.dataset.agent = agentId;
  tile.append(icon(`duo-${AGENT_ICON[agentId]}`));
  return tile;
}

/* ---------- graph ---------- */
// The team as a chart: you, the Project Manager who leads, the four specialists in the order they work, and the questions they
// ask each other. The agents are HTML in a grid; the lines are SVG, measured by layoutGraph(). Blue is what happens now, amber
// is your turn, nothing else is coloured: showTeam() draws both from the agents' states.
function buildGraph() {
  const graph = $('#graph');
  graph.replaceChildren();
  state.nodes = {};
  state.asking = null;
  const lines = svg('svg', { class: 'flow-lines', 'aria-hidden': 'true' }, graph);
  const flow = (name) => ({ line: svg('path', { class: 'flow' }, lines), tip: svg('path', { class: 'flow-tip', d: 'M-8,-3.6 L0,0 L-8,3.6 z' }, lines), name });
  const label = (text, className = '') => { const node = el('span', `flow-label ${className}`.trim(), text); graph.append(node); return node; };
  const peers = svg('path', { class: 'flow dashed' }, lines);
  state.flow = { peers, ask: flow('ask'), give: flow('give'), to: Object.fromEntries(SPECIALISTS.map((agent) => [agent.id, flow(agent.id)])), question: flow('question'),
    labels: { ask: label('Request'), give: label('Plan, result'), lead: label('Assigns and reviews', 'beside'), peers: label('They ask and correct each other'), question: label('Asks', 'now') } };
  const card = (name, role, picture, className) => {
    const group = el('div', `node ${className}`);
    const text = el('div', 'node-head');
    text.append(el('strong', 'name', name), el('span', 'role', role));
    group.append(picture, text);
    graph.append(group);
    return group;
  };
  const youFace = el('span', 'face');
  youFace.append(icon('person'));
  const you = card('You', 'Ask and approve', youFace, 'you');
  state.you = { group: you, label: you.appendChild(el('span', 'state')) };
  const makeNode = (agent, step) => {
    const group = card(agent.name, step ? `Step ${step}` : agent.role, face(agent.id), 'idle');
    group.dataset.agent = agent.id;
    // A blue bar runs around the border while this agent's model call is open (see setWorking).
    svg('rect', { class: 'ring', width: '100%', height: '100%', rx: 8, pathLength: 100 }, svg('svg', { class: 'ring-line', 'aria-hidden': 'true' }, group));
    const model = el('span', 'model', state.models[agent.id] || '');
    const status = el('span', 'state', LABELS.idle);
    const facts = el('dl', 'facts');
    [['Hands over', el('dd', '', agent.gives)], ['Model', el('dd')]].forEach(([term, value]) => {
      const row = el('div');
      row.append(el('dt', '', term), value);
      facts.append(row);
    });
    facts.lastChild.lastChild.append(model);
    if (step) group.append(el('p', 'scope', agent.role), facts, status);
    else group.append(status, model);
    state.nodes[agent.id] = { group, label: status, model, status: 'idle', text: LABELS.idle, hub: !step };
  };
  makeNode(HUB);
  SPECIALISTS.forEach((agent, index) => makeNode(agent, index + 1));
  layoutGraph();
  showTeam();
}

// A line through these points with rounded right angles, and the tip at its end.
function route(flow, points) {
  const [end, before] = [points.at(-1), points.at(-2)];
  const step = ([x, y], [tx, ty], r) => { const far = Math.hypot(tx - x, ty - y) || 1; const k = Math.min(r, far / 2) / far; return [x + (tx - x) * k, y + (ty - y) * k]; };
  const d = points.map((p, i) => (i === 0 ? `M${p}` : i === points.length - 1 ? `L${p}` : `L${step(p, points[i - 1], 8)} Q${p} ${step(p, points[i + 1], 8)}`)).join(' ');
  flow.line.setAttribute('d', d);
  flow.tip.setAttribute('transform', `translate(${end}) rotate(${Math.atan2(end[1] - before[1], end[0] - before[0]) * 180 / Math.PI})`);
}

function layoutGraph() {
  const graph = $('#graph');
  const [width, height] = [graph.parentElement.clientWidth, graph.parentElement.clientHeight];
  if (!width || !state.flow) return; // the tab is hidden; the observer calls again when it opens
  graph.classList.toggle('stacked', width < 600);
  graph.classList.toggle('tight', width < 740);
  if (width < 600) return; // CSS puts the cards under each other, without lines
  // The report below the chart keeps its place while nobody works, so the chart does not change size when they start.
  state.liveShown = height > 760 ? 5 : 2;
  graph.parentElement.style.setProperty('--k', Math.min(1.3, Math.max(0.9, Math.min(width / 808, (height - 98 - 27 * state.liveShown) / 446))).toFixed(3));
  const at = (node) => { const [x, y, w, h] = [node.offsetLeft, node.offsetTop, node.offsetWidth, node.offsetHeight]; return { x, y, w, h, mid: x + w / 2, right: x + w, bottom: y + h }; };
  const { ask, give, to, peers, labels } = state.flow;
  const you = at(state.you.group);
  const hub = at(state.nodes[HUB.id].group);
  const cards = SPECIALISTS.map((agent) => at(state.nodes[agent.id].group));
  const put = (label, x, y) => { label.style.left = `${x}px`; label.style.top = `${y}px`; };
  const [up, down, between] = [you.y + you.h * 0.34, you.y + you.h * 0.66, (you.right + hub.x) / 2];
  route(ask, [[you.right, up], [hub.x - 2, up]]);
  route(give, [[hub.x, down], [you.right + 2, down]]);
  put(labels.ask, between, up - 13);
  put(labels.give, between, down + 14);
  const bus = hub.bottom + (cards[0].y - hub.bottom) * 0.62;
  SPECIALISTS.forEach((agent, i) => route(to[agent.id], [[hub.mid, hub.bottom], [hub.mid, bus], [cards[i].mid, bus], [cards[i].mid, cards[i].y - 2]]));
  labels.lead.style.left = `${hub.mid + 14}px`;
  labels.lead.style.top = `${(hub.bottom + bus) / 2}px`;
  const low = cards[0].bottom + 26;
  peers.setAttribute('d', `M${cards[0].mid},${low} H${cards.at(-1).mid} ${cards.map((c) => `M${c.mid},${c.bottom} V${low}`).join(' ')}`);
  put(labels.peers, (cards[0].mid + cards.at(-1).mid) / 2, low + 16);
  state.flow.places = { hub, cards, bus, low };
  showTeam();
}

function setNode(id, status, text) {
  const node = state.nodes[id];
  if (!node) return;
  Object.assign(node, { status, text: text || LABELS[status] });
  showTeam();
}

const YOUR_TURN = ['brief', 'plan', 'criterion', 'waiting'];

function showTeam() {
  if (!state.flow) return;
  const { nodes, asking, flow, you } = state;
  const busy = SPECIALISTS.some((agent) => nodes[agent.id].status === 'running');
  Object.values(nodes).forEach((node) => {
    // The Project Manager stays in charge while a specialist works, but it is the specialist who works.
    const waits = node.hub && node.status === 'running' && !node.working && busy;
    const stopped = node.status === 'running' && state.phase !== 'running' && state.phase !== 'idle';
    node.group.className = `node ${waits ? 'done' : stopped ? 'idle' : node.status}${node.hub ? ' hub' : ''}${node.working ? ' working' : ''}`;
    const now = node.working && !node.hub && node.text === 'Answering' ? '' : node.working && liveNow()?.agent_id === node.group.dataset.agent ? liveNow().text : '';
    node.label.textContent = waits ? 'Done for now' : stopped ? 'Stopped' : now || node.text;
  });
  const turn = YOUR_TURN.includes(state.phase);
  you.group.className = `node you${turn ? ' turn' : ''}`;
  you.label.textContent = turn ? 'Your turn' : '';
  const paint = ({ line, tip }, tone) => { line.setAttribute('class', `flow ${tone}`); tip.setAttribute('class', `flow-tip ${tone}`); };
  paint(flow.ask, state.phase === 'idle' ? '' : 'past');
  paint(flow.give, turn ? 'turn' : state.built ? 'past' : '');
  const viaHub = asking && [asking.from, asking.to].includes(HUB.id) ? (asking.from === HUB.id ? asking.to : asking.from) : null;
  SPECIALISTS.forEach((agent) => {
    const answering = asking && !viaHub && asking.to === agent.id; // a colleague's question, not an assignment
    paint(flow.to[agent.id], viaHub === agent.id ? 'now dashed' : nodes[agent.id].status === 'running' && !answering ? 'now' : '');
  });
  // What happens now is drawn over the lines that share its way.
  SPECIALISTS.filter((agent) => flow.to[agent.id].line.classList.contains('now')).forEach((agent) => flow.to[agent.id].line.parentNode.append(flow.to[agent.id].line, flow.to[agent.id].tip));
  flow.labels.lead.textContent = viaHub ? `${asking.from === HUB.id ? 'Asks' : 'Is asked by'} the ${viaHub}` : 'Assigns and reviews';
  flow.labels.lead.classList.toggle('now', !!viaHub);
  const spots = asking && !viaHub && flow.places && [asking.from, asking.to].map((id) => flow.places.cards[SPECIALISTS.findIndex((agent) => agent.id === id)]);
  const shown = !!(spots && spots[0] && spots[1]);
  if (shown) {
    const [from, to] = spots;
    route(flow.question, [[from.mid, from.bottom], [from.mid, flow.places.low], [to.mid, flow.places.low], [to.mid, to.bottom + 2]]);
    flow.labels.question.style.left = `${(from.mid + to.mid) / 2}px`;
    flow.labels.question.style.top = `${flow.places.low - 13}px`;
  }
  paint(flow.question, shown ? 'now dashed' : 'off');
  flow.labels.question.hidden = !shown;
}

// Working: between the agent's agent.started and its agent.completed or agent.failed. A briefed or
// resumed agent is "running" but not working until its call starts. id null clears every card.
function setWorking(id, on) {
  const nodes = id ? [state.nodes[id]] : Object.values(state.nodes);
  nodes.forEach((node) => { if (node) node.working = on; });
  showTeam();
}

// What the agents do between two events: sent while they work, never saved (activity.py). A line has an id; the same id with
// other words is the same thing further on, and a passing one ("Thinking") goes when the next comes.
const liveNow = () => state.live?.at(-1);

function setLive(lines) {
  if (!lines) state.live = [];
  else {
    const known = new Map(state.live.map((line) => [line.id, line]));
    lines.forEach((line) => known.set(line.id, { ...line, start: Date.now() - line.age * 1000 }));
    state.live = [...known.values()].sort((a, b) => a.id - b.id).filter((line, i, all) => !line.passing || i === all.length - 1).slice(-30);
  }
  renderLive();
  showTeam();
}

const spent = (ms) => { const s = Math.max(0, Math.round(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };

function liveRow(row, line, time) {
  const picture = face(line.agent_id) || el('span', 'face');
  if (!AGENT_ICON[line.agent_id]) picture.append(icon('flask'));
  row.replaceChildren(picture, el('strong', '', NAMES[line.agent_id] || 'The platform'), el('span', 'live-text', line.text), el('span', 'live-time', time));
  return row;
}

function renderLive() {
  const now = state.phase === 'running' && liveNow();
  $('#live').hidden = $('#live-line').hidden = !now;
  if (!now) return;
  const time = spent(Date.now() - now.start);
  liveRow($('#live-now'), now, time);
  liveRow($('#live-line'), now, time);
  $('#live-list').replaceChildren(...state.live.slice(-(state.liveShown || 2) - 1, -1).reverse().map((line) => {
    const next = state.live[state.live.indexOf(line) + 1];
    return liveRow(el('li', 'live-row'), line, spent(next.start - line.start));
  }));
}

setInterval(() => { // only the clock: the rest stands still until something happens
  const now = state.phase === 'running' && liveNow();
  if (now) document.querySelectorAll('#live-now .live-time, #live-line .live-time').forEach((node) => { node.textContent = spent(Date.now() - now.start); });
}, 1000);

// A question between two agents. The one who answers goes back to what it was before.
function setAsking(question) {
  if (state.asking) setNode(state.asking.to, state.asking.before.status, state.asking.before.text);
  const node = question && state.nodes[question.to];
  state.asking = node && state.nodes[question.from] ? { from: question.from, to: question.to, before: { status: node.status, text: node.text } } : null;
  showTeam();
}

/* ---------- stages, timeline, chat ---------- */
function renderStages(current) {
  const stages = $('#stages');
  stages.replaceChildren();
  const at = STAGES.indexOf(current === 'repair' ? 'qa' : current);
  STAGES.forEach((name, index) => {
    const item = document.createElement('li');
    item.textContent = STAGE_LABELS[name];
    item.title = STAGE_LABELS[name];
    item.className = index < at ? 'done' : index === at ? 'current' : '';
    if (index === at) item.setAttribute('aria-current', 'step');
    if (index < at) item.append(el('span', 'visually-hidden', ', done'));
    stages.append(item);
  });
}

// Agent activity is rendered inline in the chat feed, in event order. Consecutive steps fold into one
// row (like tool calls in a coding agent): the row shows how many steps and the latest one.
function activityGroup() {
  const messages = $('#messages');
  const last = messages.lastElementChild;
  if (last?.classList.contains('activity')) return last;
  const group = el('details', 'activity');
  const summary = document.createElement('summary');
  summary.append(icon('chevron', 'chev'), icon('dot', 'act-tone'), el('span', 'act-count'), el('span', 'act-last'));
  group.append(summary, el('ol', 'act-list'));
  messages.append(group);
  markLive();
  return group;
}

function addTimeline(text, tone = '', detail, options = {}) {
  $('#messages .empty')?.remove();
  const group = activityGroup();
  const item = el('li', `evt ${tone}`);
  item.append(icon(TONE_ICON[tone] || 'dot'), el('span', 'evt-title', text), el('time', 'evt-time', clock(state.eventTime)));
  if (detail) item.append(el('span', 'evt-detail', detail.length > 280 ? `${detail.slice(0, 280)}…` : detail));
  if (options.files?.length) {
    const chips = el('span', 'file-chips');
    options.files.forEach((path) => {
      const chip = el('button', 'file-chip');
      chip.type = 'button';
      chip.dataset.openFile = path;
      chip.setAttribute('aria-label', `Open ${path} in Files`);
      chip.append(icon('file'), el('span', '', path));
      chips.append(chip);
    });
    item.append(chips);
  }
  const list = group.querySelector('.act-list');
  list.append(item);
  const count = list.children.length;
  // The row keeps a failure once it holds one (a rejection is usually repaired a step later) and
  // otherwise names the latest step that says something (skill loading does not).
  const rank = { red: 1 };
  const worst = group.dataset.tone || '';
  const shown = (rank[worst] || 0) > (rank[tone] || 0) ? worst : tone || worst;
  if (shown !== worst || tone || count === 1) {
    group.dataset.tone = shown;
    group.querySelector('.act-last').textContent = shown === tone ? text : group.querySelector('.act-last').textContent;
  }
  group.className = `activity ${group.dataset.tone || ''}${group.classList.contains('live') ? ' live' : ''}`;
  group.querySelector('.act-tone use').setAttribute('href', `#i-${TONE_ICON[group.dataset.tone || ''] || 'dot'}`);
  group.querySelector('.act-count').textContent = plural(count, 'step');
  $('#messages').scrollTop = $('#messages').scrollHeight;
}

// The newest activity row breathes while the agents work.
function markLive() {
  const groups = $('#messages').querySelectorAll('.activity');
  groups.forEach((group, index) => group.classList.toggle('live', state.phase === 'running' && index === groups.length - 1));
}

/* ---------- message text: a small, safe Markdown subset ---------- */
// Agent messages are plain text with light structure: a short heading line
// followed by "- " items, "Label: value" lines, and evidence lines such as "T2: passed — ...".
// This builds DOM nodes (never innerHTML) for headings, lists, paragraphs, **bold**, `code` and
// fenced code, and turns test outcomes into status marks.
const OUTCOME = /^(passed|pass|failed|fail|not[ _]run|skipped|blocked|ready for review)\b/i;
const OUTCOME_TONE = { pass: 'ok', passed: 'ok', 'ready for review': 'ok', failed: 'bad', fail: 'bad', blocked: 'bad' };

function inline(target, text) {
  // `code` and **bold**; everything else is text.
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  parts.forEach((part) => {
    if (!part) return;
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) target.append(el('code', '', part.slice(1, -1)));
    else if (part.startsWith('**') && part.endsWith('**') && part.length > 4) target.append(el('strong', '', part.slice(2, -2)));
    else target.append(part);
  });
  return target;
}

// "AC1: text", "T2: passed — text", "Algorithm: SINDy": bold the label, mark an outcome.
function labelled(target, text) {
  const match = text.match(/^([A-Z][\w.]{0,7}|[A-Z][A-Za-z]+(?: [a-z]+){0,3}):\s+(.*)$/);
  if (!match) return inline(target, text);
  target.append(el('strong', 'md-label', `${match[1]}:`), ' ');
  let rest = match[2];
  const outcome = rest.match(OUTCOME);
  if (outcome) {
    const word = outcome[1].toLowerCase().replace('_', ' ');
    target.append(el('span', `outcome ${OUTCOME_TONE[word] || 'idle'}`, word));
    rest = rest.slice(outcome[0].length).replace(/^\s*[—–-]\s*/, ' ').replace(/^\s*\.\s*$/, '');
  }
  return inline(target, rest);
}

function renderMarkdown(text) {
  const root = el('div', 'md');
  const lines = text.replace(/\r/g, '').split('\n');
  let para = null;
  let list = null;
  const close = () => { para = null; list = null; };
  const isItem = (line) => /^\s*([-*•]|\d+[.)])\s+/.test(line || '');
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();
    if (trimmed.startsWith('```')) {
      const code = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith('```'); i++) code.push(lines[i]);
      const pre = el('pre', 'md-code');
      pre.append(el('code', '', code.join('\n')));
      root.append(pre);
      close();
      continue;
    }
    if (!trimmed) { close(); continue; }
    const hash = trimmed.match(/^(#{1,4})\s+(.+)$/);
    const next = lines.slice(i + 1).find((l) => l.trim());
    const shortHeading = !list && trimmed.length <= 64 && !/[.;,!?]$/.test(trimmed) && !isItem(line) && isItem(next) && !/^\S+:\s/.test(trimmed);
    if (hash || shortHeading) {
      const level = hash && hash[1].length <= 2 ? 'h3' : 'h4';
      root.append(inline(el(level, `md-${level}`), hash ? hash[2] : trimmed.replace(/:$/, '')));
      close();
      continue;
    }
    const item = line.match(/^\s*([-*•]|\d+[.)])\s+(.*)$/);
    if (item) {
      const ordered = /\d/.test(item[1]);
      if (!list || list.tagName !== (ordered ? 'OL' : 'UL')) {
        list = el(ordered ? 'ol' : 'ul');
        root.append(list);
      }
      para = null;
      list.append(labelled(el('li'), item[2]));
      continue;
    }
    list = null;
    if (para) para.append(el('br'));
    else {
      para = el('p');
      root.append(para);
    }
    labelled(para, trimmed);
  }
  return root;
}

function addMessage(message) {
  if (state.shown.has(message.id)) return;
  state.shown.add(message.id);
  $('#messages .empty')?.remove();
  const item = document.createElement('article');
  item.className = `msg ${message.role === 'user' ? 'user' : 'agent'}`;
  const who = document.createElement('small');
  who.textContent = message.role === 'user' ? 'You' : NAMES[message.agent_id] || 'Agent';
  if (message.role !== 'user') item.dataset.agent = message.agent_id || '';
  // Your own words stay verbatim; agent text gets its structure back.
  // The plan is written for the agents: the chat says that it is there, and the Brief tab has it for people (renderPlan).
  const plan = message.role !== 'user' && /^PROJECT PLAN:/m.test(message.content);
  const body = message.role === 'user' ? el('div', '', message.content) : renderMarkdown(plan ? 'The plan is ready. The short version is in the Brief tab.' : message.content);
  if (plan) {
    const open = el('button', 'ghost small', 'Open the short plan');
    open.type = 'button';
    open.addEventListener('click', () => showTab('brief'));
    body.append(open);
  }
  const drawn = message.role !== 'user' && face(message.agent_id);
  if (drawn) who.prepend(drawn);
  item.append(who, body);
  $('#messages').append(item);
  $('#messages').scrollTop = $('#messages').scrollHeight;
}

function showError(text) {
  const item = document.createElement('article');
  item.className = 'msg error';
  item.textContent = text;
  $('#messages').append(item);
  $('#messages').scrollTop = $('#messages').scrollHeight;
}

async function syncMessages() {
  const run = await api(`/api/v1/runs/${state.runId}`);
  run.messages.forEach(addMessage);
}

/* ---------- phase (composer state) ---------- */
/* ---------- failure card ---------- */
// A failure is a decision, not a dead end: a plain reason, the raw error folded away, and the actions
// that lead somewhere. The server words it (`recovery` on GET /runs/{id}, docs/api-contract.md):
// {kind, title, reason, detail, actions: [{action, label, hint, prefill?, note?}], open?: [{test, says, before}]}.
// Kind "open_points" is not a failure: the module is delivered, and the card lists what is worth a look.
// Events arm a client-side card at once (setFailure, shown by the next setPhase); when the event stream
// ends, loadRun puts the server's card in its place. Any other phase change clears the card.

function plainReason(error = '') {
  if (/output limit/i.test(error)) return 'The answer grew longer than one reply allows. Ask for less at once, or split the work into smaller changes.';
  const rejected = error.match(/^(\w+) rejected after repair/);
  if (rejected) return `Its ${rejected[1].replace(/_/g, ' ')} failed the platform's checks twice, so the step stopped before anything was written.`;
  if (/request failed|rate limit|overloaded|timed? ?out/i.test(error)) return 'The model service did not answer properly. This is usually temporary.';
  if (/budget/i.test(error)) return 'The spending limit was reached, so no further calls were made.';
  return 'The step stopped with an error.';
}

function setFailure(failure) {
  state.pendingFailure = failure;
}

const ACTION_LABEL = { retry: 'Keep going', change: 'Describe the problem', new_run: 'Plan it again', restart: 'Write this part again',
  accept: 'Keep it as it is', undo: 'Undo this change' };
const OPEN_SHOWN = 5;
const isOpenPoints = (card) => card?.kind === 'open_points';
const canKeepGoing = () => !!state.failure?.actions?.some((a) => a.action === 'retry');

function openPoint(point) {
  const item = el('li', '', point.says || point.test);
  if (point.test) item.title = point.test;
  if (point.before) item.append(' ', el('span', 'open-older', 'older than this request'));
  return item;
}

// What this request brought first, then what was already open before it.
function renderOpenPoints(points = []) {
  const items = [...points.filter((p) => !p.before), ...points.filter((p) => p.before)].map(openPoint);
  const list = (part) => { const node = el('ul', 'open-list'); node.append(...part); return node; };
  $('#failure-open').hidden = !items.length;
  $('#failure-open').replaceChildren(list(items.slice(0, OPEN_SHOWN)));
  if (items.length > OPEN_SHOWN) {
    const more = el('details', 'gate-more');
    more.append(el('summary', '', `Show ${items.length - OPEN_SHOWN} more`), list(items.slice(OPEN_SHOWN)));
    $('#failure-open').append(more);
  }
}

function renderFailure() {
  const failure = state.failure;
  $('#failure-card').hidden = !failure;
  closeNote();
  if (!failure) return;
  const calm = isOpenPoints(failure);
  $('#failure-card').className = `gate ${calm ? 'look' : 'red'}`;
  $('#failure-card .gate-icon use').setAttribute('href', calm ? '#i-list' : '#i-x');
  renderOpenPoints(failure.open);
  $('#failure-title').textContent = failure.title;
  $('#failure-reason').textContent = failure.reason;
  $('#failure-more').hidden = !failure.detail;
  $('#failure-more').open = false;
  $('#failure-detail').textContent = failure.detail || '';
  const actions = (failure.actions || []).filter((a) => ACTION_LABEL[a.action]);
  // `wait` has nothing to press: it reads as the hint line.
  const wait = (failure.actions || []).find((a) => a.action === 'wait');
  // A card always leads somewhere.
  if (!actions.length && !wait) actions.push({ action: 'new_run', hint: 'The agents plan it again from the same request. You can change the text first.', prefill: state.asked });
  const defaultHint = wait ? [wait.label, wait.hint].filter(Boolean).join('. ') : actions[0]?.hint || '';
  // Room for the longest hint: with a shorter one under the pointer the card shrank, the buttons moved, and the click missed.
  const hint = $('#failure-hint');
  hint.style.minHeight = '';
  hint.style.minHeight = `${Math.max(...[defaultHint, ...actions.map((a) => a.hint || defaultHint)].map((text) => {
    hint.textContent = text;
    return hint.offsetHeight;
  }))}px`;
  hint.textContent = defaultHint;
  $('#failure-actions').replaceChildren(...actions.map((action, index) => {
    // The first action is the recommended one.
    const button = el('button', index ? 'ghost' : 'primary', action.label || ACTION_LABEL[action.action]);
    button.type = 'button';
    if (action.hint) button.title = action.hint;
    const showHint = () => { $('#failure-hint').textContent = action.hint || defaultHint; };
    button.addEventListener('mouseenter', showHint);
    button.addEventListener('focus', showHint);
    button.addEventListener('click', () => runFailureAction(action));
    return button;
  }));
  $('#failure-actions').hidden = !actions.length;
}

function runFailureAction(action) {
  if (action.action === 'retry' && action.note) return openNote(action);
  if (action.action === 'retry') return actOnRun('retry');
  if (action.action === 'restart') return actOnRun('retry', { restart: true });
  if (action.action === 'accept') return actOnRun('accept', {}, false);
  if (action.action === 'undo') {
    const asked = state.asked.split('\n')[0].trim();
    const what = asked ? `This takes out: \u201c${asked.length > 140 ? `${asked.slice(0, 140)}\u2026` : asked}\u201d\n\n` : '';
    return confirm(`Undo this change?\n\n${what}The module goes back to the version before it.`) ? actOnRun('undo', {}, false) : undefined;
  }
  if (action.action === 'change') return describeProblem(action.prefill);
  if (action.action === 'new_run') return newFeature(action.prefill);
}

function openNote(action) {
  const agent = action.label.match(/note to the (.+)$/i)?.[1];
  $('#failure-note-label').textContent = agent ? `Hint for the ${agent}` : 'Hint for the agents';
  $('#failure-note-text').value = action.prefill || '';
  $('#failure-note-count').textContent = $('#failure-note-text').value.length;
  $('#failure-note').hidden = false;
  $('#failure-actions').hidden = true;
  $('#failure-hint').hidden = true;
  $('#failure-note-text').focus();
}

function closeNote(focus = false) {
  $('#failure-note').hidden = true;
  $('#failure-hint').hidden = false;
  $('#failure-actions').hidden = !$('#failure-actions').children.length;
  if (focus) $('#failure-actions button')?.focus();
}

function describeProblem(prefill = '') {
  const change = document.querySelector('input[name=mode][value=change]');
  if (change) change.checked = true;
  $('#prompt').placeholder = 'Describe what is wrong, what you expected, and where you saw it…';
  // Another choice takes the place of the one before it, never of what the person wrote.
  if (prefill && ['', state.prefilled].includes($('#prompt').value.trim())) {
    $('#prompt').value = prefill;
    state.prefilled = prefill.trim();
  }
  $('#prompt').focus();
  $('#prompt').setSelectionRange($('#prompt').value.length, $('#prompt').value.length);
}

// Send the developer's decision about a stopped or finished run. `works`: the agents start working on it.
async function actOnRun(path, body = {}, works = true) {
  const { phase, failure } = state;
  if (works) setPhase('running');
  else $('#failure-actions').querySelectorAll('button').forEach((button) => { button.disabled = true; });
  try {
    await api(`/api/v1/runs/${state.runId}/${path}`, { method: 'POST', body: JSON.stringify(body) });
    openStream(state.cursor);
    return true;
  } catch (error) {
    showError(error.message);
    setFailure(failure);
    setPhase(phase);
    loadRun();
    return false;
  }
}

// Where the run really stands, asked when its event stream ends: the server's card, and a way out of "working" whatever
// the last event was. Applied only if the developer did nothing meanwhile.
async function loadRun() {
  const { runId, phase, source } = state;
  if (!runId) return;
  let run;
  try {
    run = await api(`/api/v1/runs/${runId}`);
  } catch (error) {
    console.error(error);
    // No answer at all: the platform may be starting again.
    if (phase === 'running') setTimeout(() => { if (state.source === source && state.phase === phase) loadRun(); }, 3000);
    return;
  }
  if (runId !== state.runId || phase !== state.phase) return;
  if (run.status === 'active' || (run.events.at(-1)?.sequence ?? 0) > state.cursor) return openStream(state.cursor);
  if (run.notice) setRunNotice(run.notice);
  const waits = run.status === 'awaiting_user';
  const card = waits ? null : run.recovery;
  if (!card && !['running', 'failed', 'built'].includes(phase)) return;
  let next = phase;
  if (card || phase === 'running') next = waits ? 'waiting' : state.built || isOpenPoints(card) ? 'built' : 'failed';
  setFailure(card || (next === 'failed' && run.can_retry ? { ...STOPPED, actions: [{ action: 'retry' }] } : null));
  setPhase(next);
}

const STOPPED = { title: 'The agents stopped', reason: 'Your request and the work accepted so far are kept.', actions: [] };

function setStopping(on) {
  $('#stop-run').disabled = on;
  $('#stop-run').textContent = on ? 'Stopping…' : 'Stop the agents';
}

function setPhase(phase, hint = '') {
  state.phase = phase;
  if (phase !== 'running') { // nobody works or asks while the run waits, stops or is done
    setWorking(null, false);
    setAsking(null);
    setLive(null);
  } else setRunNotice('');
  if (phase !== 'running') $('#early').hidden = true;
  renderLive();
  showTeam();
  state.failure = state.pendingFailure;
  state.pendingFailure = null;
  const locked = phase === 'running' || phase === 'plan' || phase === 'criterion';
  $('#criterion-box').hidden = phase !== 'criterion';
  $('#stop-run').hidden = phase !== 'running'; // a new request has no run id yet when it starts
  setStopping(false);
  $('#prompt').disabled = locked;
  $('#send').disabled = locked;
  $('#plan-gate').hidden = phase !== 'plan';
  if (phase === 'plan') loadCriteria();
  $('#brief-gate').hidden = phase !== 'brief';
  if (phase === 'failed' && !state.failure) state.failure = STOPPED;
  renderFailure();
  $('#status').dataset.phase = phase;
  $('#run-dot').dataset.phase = phase;
  $('#stages').dataset.phase = phase;
  markLive();
  if (phase === 'built' && $('#mode-row').hidden) document.querySelector('input[name=mode][value=change]').checked = true;
  const directChange = phase === 'idle' && !state.runId && state.project?.has_module;
  if (directChange && $('#mode-row').hidden) document.querySelector('input[name=mode][value=change]').checked = true;
  $('#mode-row').hidden = !(phase === 'built' || directChange);
  const text = {
    idle: 'Ready',
    running: 'Agents are working…',
    waiting: 'Waiting for your answer',
    brief: 'The agents drafted a brief. Tick the features and answer what you can.',
    plan: 'Plan ready. Approve it to start the build.',
    built: isOpenPoints(state.failure) ? 'The module is ready to open. A few points are worth a look.'
      : state.failure ? 'The last step stopped. Choose what to do next, or describe a change.' : 'Module built. Describe a change or a new feature.',
    criterion: 'A threshold needs your decision.',
    failed: canKeepGoing() ? 'The agents stopped. Keep going, or give them a hint.' : 'The agents stopped. Choose what to do next, or write to them.',
  };
  setRunStatus(text[phase]);
  $('#hint').hidden = !hint;
  $('#hint-text').textContent = hint;
  if (phase === 'waiting' || phase === 'plan' || phase === 'criterion') setChat(true);
  updateRail();
  $('#module-busy').hidden = !(phase === 'running' && state.project?.versions);
  syncEditor();
  $('#prompt').placeholder = {
    idle: 'What should learners explore? A sentence is enough.',
    waiting: 'Type your answer…',
    brief: 'Or say it in your own words: the agents update the brief.',
    running: 'Agents are working. You can answer when they ask.',
    plan: 'The chat reopens after you approve the plan.',
    criterion: 'Decide on the threshold above.',
    failed: canKeepGoing() ? 'Write a hint and send it: the agents keep going with it.' : 'Say what should be different: the agents plan it again.',
    built: 'Describe a change (layout, labels, colours…) or a new feature',
  }[phase] || '';
  if (directChange) $('#prompt').placeholder = 'Describe a change (layout, labels, colours…) or a new feature';
  if (directChange) setRunStatus('Describe a change, or plan a new feature.', 'Ready');
  if (phase === 'waiting') $('#prompt').focus();
}

/* ---------- workspace: tabs, live module, files, collapsible chat ---------- */
const TABS = ['brief', 'module', 'checks', 'agents', 'files', 'usage'];

function showTab(name) {
  state.tab = name;
  TABS.forEach((tab) => {
    $(`#panel-${tab}`).hidden = tab !== name;
    $(`#tab-${tab}`).setAttribute('aria-selected', String(tab === name));
    $(`#tab-${tab}`).tabIndex = tab === name ? 0 : -1;
  });
  $('#preview-reload').hidden = name !== 'module';
  $('#full-view').hidden = name !== 'module';
  if (name === 'usage') loadUsage();
  if (name === 'checks') loadChecks();
  if (name === 'module') ensurePreview(false);
  return name === 'files' ? loadFiles() : Promise.resolve();
}

// ARIA tab pattern: arrows, Home and End move between tabs and select them.
function tabKeys(event) {
  const shown = TABS.filter((tab) => !$(`#tab-${tab}`).hidden);
  const at = shown.indexOf(state.tab);
  const next = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: shown.length - 1 }[event.key];
  if (next === undefined) return;
  event.preventDefault();
  const name = shown[(next + shown.length) % shown.length];
  showTab(name);
  $(`#tab-${name}`).focus();
}

async function openFromChat(path) {
  // Keep an open file (and its unsaved edits) when the Files tab is already showing.
  if (state.tab !== 'files' || !$('#file-list').children.length) await showTab('files');
  const button = [...$('#file-list').querySelectorAll('button')].find((b) => b.dataset.path === path);
  if (button) {
    await openFile(path, button);
    button.scrollIntoView({ block: 'nearest' });
  } else {
    setStatus(`${path} is no longer in the module.`, 'warn');
  }
}

function setChat(open) {
  state.chatOpen = open;
  $('#console').classList.toggle('chat-closed', !open);
  $('#chat-toggle').setAttribute('aria-expanded', String(open));
  $('#chat-toggle').title = open ? 'Hide the conversation' : 'Show the conversation';
  updateRail();
}

// The run bar shows a short state; screen readers hear the full sentence.
const STATUS_SHORT = { idle: 'Ready', running: 'Working', waiting: 'Needs your answer', brief: 'Brief to review', plan: 'Plan to approve',
  built: 'Built', criterion: 'Decision needed', failed: 'Stopped' };
function setRunStatus(long, short = STATUS_SHORT[state.phase] || long) {
  $('#status-short').textContent = short;
  $('#status-long').textContent = long;
  $('#status').title = long;
}

// Full view: the module alone, edge to edge, with one slim bar to leave it. It also asks the browser
// for full screen. The browser ends its full screen by itself when a file dialog opens (a module's "Choose file"),
// so losing it keeps full view: the module stays where it was, in the window, and "Fill the screen" brings it back.
function setFullView(on) {
  if (on === document.body.classList.contains('full-view')) return;
  document.body.classList.toggle('full-view', on);
  if (on) {
    if (state.tab !== 'module') showTab('module');
    $('#full-title').textContent = state.project?.title || state.project?.name || 'Module';
    syncFullOpen();
    $('#full-exit').focus();
    fillScreen();
  } else {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    if (!$('#console').hidden) $('#full-view').focus();
  }
}

function fillScreen() {
  document.documentElement.requestFullscreen?.().catch(() => {}).finally(syncFillScreen);
}

function syncFillScreen() {
  $('#full-screen').hidden = !!document.fullscreenElement || !document.fullscreenEnabled;
}

function syncFullOpen() {
  const src = $('#module-frame').getAttribute('src');
  $('#full-open').hidden = !src;
  if (src) $('#full-open').href = src;
}

// Esc inside the module leaves full view too, when the module is on this origin.
function watchFrameKeys() {
  syncFullOpen();
  try {
    $('#module-frame').contentWindow.document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && document.body.classList.contains('full-view')) setFullView(false);
    });
  } catch { /* another origin: the Exit button and the page's own Esc still work */ }
}

// A collapsed chat must never hide a gate: show a dot whenever the agents wait for the developer.
function updateRail() {
  $('#rail-dot').hidden = state.chatOpen || !(state.failure || ['waiting', 'plan', 'criterion'].includes(state.phase));
}

function previewNote(text) {
  $('#module-note').textContent = text;
}

// A module's page can take seconds to draw after its server answers: say so, not a blank panel. Never for long: a page
// that is slow to finish is still shown.
const OPENING = 'Opening the module\u2026';
function showModule(url) {
  $('#module-frame').src = url;
  previewNote(OPENING);
  setTimeout(moduleShown, 8000);
}
const moduleShown = () => { if ($('#module-note').textContent === OPENING) previewNote(''); };

// The frame keeps a module's state (its fitted runs) while its project stays the last one opened. Another
// project starts with an empty frame, so one module is never seen under another's name.
let framedProject = null;
function frameFor(projectId) {
  if (framedProject === projectId) return;
  framedProject = projectId;
  $('#module-frame').removeAttribute('src');
  previewNote('');
}

let previewCall = null;
let previewProject = null;
function ensurePreview(restart) {
  // One call at a time; a plain refresh joins the call already in flight for this project, anything else waits for it.
  if (previewCall && !restart && previewProject === state.projectId) return previewCall;
  previewProject = state.projectId;
  const run = () => doEnsurePreview(restart);
  const next = previewCall ? previewCall.then(run, run) : run();
  const tracked = next.finally(() => { if (previewCall === tracked) previewCall = null; });
  previewCall = tracked;
  return tracked;
}

async function openEarly() {
  state.project = await api(`/api/v1/projects/${state.projectId}`);
  $('#module-busy').hidden = true;
  showTab('module');
}

async function doEnsurePreview(restart) {
  if (team.review) {
    const url = team.review.preview?.url || team.review.url;
    previewNote(url ? '' : team.review.preview?.message || 'Their version did not start. Close it and look at the pull request on GitHub instead.');
    if (url && ($('#module-frame').getAttribute('src') !== url || restart)) showModule(url);
    return;
  }
  if (!state.projectId || !(state.project?.versions || state.project?.files)) {
    $('#module-frame').removeAttribute('src');
    previewNote('No module yet. Describe one in the chat and approve the plan; it appears here once it is built and tested.');
    return;
  }
  const projectId = state.projectId;
  const base = `/api/v1/projects/${projectId}/preview`;
  try {
    let info = restart ? null : await api(base);
    if (!info || info.state !== 'running') {
      previewNote('Starting the module…');
      info = await api(base, { method: 'POST' });
    }
    if (projectId !== state.projectId) return;
    if (info.state === 'running') {
      previewNote('');
      if ($('#module-frame').getAttribute('src') !== info.url || restart) showModule(info.url);
    } else {
      $('#module-frame').removeAttribute('src');
      previewNote(info.state === 'no_entry'
        ? 'This module has no Bokeh entry file yet (a script that calls curdoc()), so it cannot be previewed.'
        : `The module did not start: ${info.message}\n\n${info.log || ''}`);
    }
  } catch (error) {
    previewNote(error.message);
  }
}

// hash: X-File-Hash of the version the editor opened, sent back as base_hash so a save never undoes a change made meanwhile.
const editor = { runId: null, path: null, original: '', edit: null, changes: {}, hash: null };
// A run's files, or the project's own when it has no run yet (just linked or uploaded).
const editBase = () => (editor.runId ? `/api/v1/runs/${editor.runId}` : `/api/v1/projects/${state.projectId}`);
const CHANGE_MARK = { modified: 'M', added: 'A', deleted: 'D', renamed: 'R' };

function setStatus(text, tone = '') {
  const node = $('#editor-status');
  node.textContent = text;
  node.className = `editor-status ${tone}`;
}

function editorLocked() {
  return state.phase === 'running';
}

function syncEditor() {
  const open = !!editor.path;
  const dirty = open && $('#file-editor').value !== editor.original;
  const readOnly = !state.projectId;
  $('#file-editor').disabled = !open || editorLocked() || readOnly;
  $('#editor-save').disabled = !dirty || editorLocked() || readOnly;
  $('#editor-diff').hidden = !open || !editor.changes[editor.path];
  if (open && readOnly) setStatus('Read only until the first run: describe a change in the chat to start one.', '');
  else if (editorLocked() && open) setStatus('Agents are working; editing unlocks when they finish.', 'warn');
  else if (dirty) setStatus('Unsaved changes', 'warn');
}

function showDiff(on) {
  $('#editor-diff').setAttribute('aria-pressed', String(on));
  $('#diff-view').hidden = !on;
  $('#file-editor').hidden = on;
}

async function toggleDiff() {
  const on = $('#editor-diff').getAttribute('aria-pressed') !== 'true';
  if (on) {
    const response = await fetch(`/api/v1/projects/${state.projectId}/diff?path=${encodeURIComponent(editor.path)}`);
    const text = response.ok ? await response.text() : 'Could not read the diff.';
    const view = $('#diff-view');
    view.replaceChildren(...(text || 'No changes since the last commit.').split('\n').map((line) => {
      const row = document.createElement('span');
      row.textContent = `${line}\n`;
      if (line.startsWith('+') && !line.startsWith('+++')) row.className = 'add';
      else if (line.startsWith('-') && !line.startsWith('---')) row.className = 'del';
      else if (line.startsWith('@@')) row.className = 'hunk';
      return row;
    }));
  }
  showDiff(on);
}

async function openFile(path, button) {
  if (editor.path && $('#file-editor').value !== editor.original && !confirm('Discard your unsaved changes?')) return;
  $('#file-list').querySelectorAll('button').forEach((b) => b.removeAttribute('aria-current'));
  button?.setAttribute('aria-current', 'true');
  try {
    const response = await fetch(`/api/v1/projects/${state.projectId}/files/${path}`);
    if (!response.ok) throw new Error('Could not read this file.');
    const text = await response.text();
    Object.assign(editor, { path, original: text, edit: null, hash: response.headers.get('X-File-Hash') });
    hideConflict();
    $('#file-editor').value = text;
    $('#editor-path').textContent = path;
    $('#editor-revert').hidden = true;
    $('#check-output').hidden = true;
    showDiff(false);
    setStatus('');
    syncEditor();
  } catch (error) {
    setStatus(error.message, 'warn');
  }
}

async function saveFile() {
  if (!editor.path || !state.projectId) return;
  const content = $('#file-editor').value;
  $('#editor-save').disabled = true;
  setStatus('Saving and running the checks…');
  try {
    const body = editor.hash === null ? { content } : { content, base_hash: editor.hash };
    const result = await api(`${editBase()}/files/${editor.path}`, { method: 'PUT', body: JSON.stringify(body) });
    Object.assign(editor, { original: content, edit: result.edit, hash: result.hash ?? editor.hash });
    const ok = result.checks.passed;
    setStatus(ok ? `Saved · checks passed (${(result.checks.duration_ms / 1000).toFixed(1)}s)` : 'Saved · checks FAILED', ok ? 'ok' : 'warn');
    $('#check-output').hidden = ok;
    $('#check-output').textContent = ok ? '' : result.checks.output;
    $('#editor-revert').hidden = !result.edit;
    addTimeline(`You edited ${editor.path}`, ok ? 'green' : 'amber', ok ? 'Checks passed.' : 'Checks failed; the file was kept.');
    ensurePreview(true);
    refreshChanges();
    if (team.state?.linked) loadTeam(false);
  } catch (error) {
    if (error.status === 409) showConflict(error.message, content);
    else setStatus(error.message, 'warn');
  }
  syncEditor();
}

async function revertEdit() {
  const { path, edit } = editor;
  try {
    await api(`${editBase()}/revert-edit`, { method: 'POST', body: JSON.stringify({ edit }) });
    addTimeline(`You reverted your edit of ${path}`, 'blue');
    ensurePreview(true);
    editor.path = null; // reload without the unsaved-changes prompt
    await openFile(path, [...$('#file-list').querySelectorAll('button')].find((b) => b.dataset.path === path));
    setStatus('Edit reverted', 'ok');
    refreshChanges();
  } catch (error) {
    setStatus(error.message, 'warn');
  }
}

// Diff stats like a code review: +added −removed per changed file and in total.
function diffStats(text) {
  let add = 0;
  let del = 0;
  text.split('\n').forEach((line) => {
    if (line.startsWith('+') && !line.startsWith('+++')) add += 1;
    else if (line.startsWith('-') && !line.startsWith('---')) del += 1;
  });
  return { add, del };
}

function statNode(stat) {
  const node = el('span', 'stat');
  node.append(el('span', 'add', `+${stat.add}`), ' ', el('span', 'del', `−${stat.del}`));
  return node;
}

async function refreshChanges() {
  if (!state.projectId) return;
  const projectId = state.projectId;
  try {
    const info = await api(`/api/v1/projects/${projectId}/changes`);
    editor.changes = Object.fromEntries(info.changes.map((c) => [c.path, c.status]));
    const count = info.changes.length;
    const since = info.repo ? 'last version' : info.since;
    const summary = $('#git-summary');
    summary.replaceChildren(info.repo
      ? `${info.branch ? `${info.branch} · ` : ''}${count ? `${plural(count, 'file')} changed since the last version` : 'no changes since the last version'}`
      : info.since ? `${count ? plural(count, 'file') : 'No files'} changed since the ${info.since}` : '');
    $('#changed-only').hidden = !count;
    $('#file-list').querySelectorAll('button').forEach((button) => {
      const status = editor.changes[button.dataset.path];
      button.querySelector('.mark').replaceChildren(status ? CHANGE_MARK[status] || '•' : '');
      button.classList.toggle('changed', !!status);
      button.setAttribute('aria-label', status ? `${button.dataset.path}, ${status} since the ${since || 'last version'}` : button.dataset.path);
    });
    syncEditor();
    filterFiles();
    // Line counts come from the same diff route the Diff button uses, one request per changed file.
    const changed = info.changes.filter((c) => c.status !== 'deleted').slice(0, 40);
    const stats = await Promise.all(changed.map(async (c) => {
      const response = await fetch(`/api/v1/projects/${projectId}/diff?path=${encodeURIComponent(c.path)}`);
      return [c.path, response.ok ? diffStats(await response.text()) : null];
    }));
    if (projectId !== state.projectId) return;
    const total = { add: 0, del: 0 };
    stats.forEach(([path, stat]) => {
      if (!stat) return;
      total.add += stat.add;
      total.del += stat.del;
      const button = [...$('#file-list').querySelectorAll('button')].find((b) => b.dataset.path === path);
      if (button) button.querySelector('.mark').replaceChildren(statNode(stat));
    });
    if (count) summary.append(' · ', statNode(total));
  } catch (error) {
    $('#git-summary').textContent = '';
  }
}

function filterFiles() {
  const only = $('#changed-only').getAttribute('aria-pressed') === 'true' && !$('#changed-only').hidden;
  $('#file-list').querySelectorAll('li').forEach((li) => {
    li.hidden = only && !li.querySelector('button.changed');
  });
}

async function loadFiles() {
  const runId = state.runId || state.project?.runs?.[0]?.id || null;
  const list = $('#file-list');
  list.replaceChildren();
  Object.assign(editor, { runId, path: null, original: '', edit: null, changes: {} });
  $('#file-editor').value = '';
  $('#editor-path').textContent = 'Select a file';
  $('#editor-revert').hidden = true;
  $('#check-output').hidden = true;
  $('#git-summary').textContent = '';
  showDiff(false);
  setStatus('');
  syncEditor();
  if (!state.projectId || !state.project?.files) {
    setStatus('No files yet.');
    return;
  }
  try {
    const { items } = await api(`/api/v1/projects/${state.projectId}/files`);
    items.forEach((file) => {
      const row = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.path = file.path;
      const name = document.createElement('span');
      name.textContent = file.path;
      const mark = document.createElement('span');
      mark.className = 'mark';
      mark.setAttribute('aria-hidden', 'true');
      button.append(name, mark);
      button.addEventListener('click', () => openFile(file.path, button));
      row.append(button);
      list.append(row);
    });
    refreshChanges();
  } catch (error) {
    setStatus(error.message, 'warn');
  }
}

/* ---------- checks: the evidence for this run ---------- */
// Everything here is read from the run's own events: the accepted task_spec (criteria), test_plan
// (cases), qa_report (results, defects, verdict), build.checks (real test runs) and visual.* events.
const CASE_TONE = { passed: 'ok', failed: 'bad', blocked: 'bad', not_run: 'idle', planned: 'idle' };
const VERDICT = { ready_for_review: ['ok', 'Ready for review'], needs_repair: ['warn', 'Needs repair'], blocked: ['bad', 'Blocked'] };
const METHOD = { unit_test: 'Unit test', ui_contract_test: 'UI contract test', browser_check: 'Browser check', scientific_oracle: 'Scientific oracle', manual: 'Manual review' };
let checksTimer = null;

function scheduleChecks() {
  clearTimeout(checksTimer);
  checksTimer = setTimeout(loadChecks, 400);
}

function outcomeMark(status) {
  return el('span', `outcome ${CASE_TONE[status] || 'idle'}`, String(status || 'not run').replace('_', ' '));
}

function checkSection(title, note) {
  const box = el('section', 'check-section');
  box.append(el('h3', '', title));
  if (note) box.append(el('p', 'check-note', note));
  return box;
}

function criterionStatus(linked, results, hasReport) {
  if (!hasReport) return 'planned';
  const states = linked.map((c) => results[c.id]?.status || 'not_run');
  if (states.includes('failed')) return 'failed';
  if (states.includes('blocked')) return 'blocked';
  return states.length && states.every((s) => s === 'passed') ? 'passed' : 'not_run';
}

async function loadChecks() {
  const body = $('#checks-body');
  const runId = state.runId || state.project?.runs?.[0]?.id;
  const empty = (text) => { body.replaceChildren(el('p', 'check-empty', text)); $('#checks-badge').hidden = true; };
  if (!runId) return empty('No run yet. Once the agents plan the tests and the build runs them, the evidence appears here.');
  let run;
  try {
    run = await api(`/api/v1/runs/${runId}`);
  } catch (error) {
    return empty(error.message);
  }
  const events = run.events || [];
  const accepted = {};
  events.forEach((e) => { if (e.type === 'artifact.accepted' && e.data.artifact) accepted[e.data.name] = e.data.artifact; });
  const criteria = (accepted.task_spec?.acceptance_criteria || []).map((c) => ({ ...c }));
  events.filter((e) => e.type === 'criterion.changed').forEach((e) => {
    const criterion = criteria.find((c) => c.id === e.data.criterion_id);
    if (criterion) criterion.statement = e.data.statement;
  });
  events.filter((e) => e.type === 'criterion.amended').forEach((e) => {
    const criterion = criteria.find((c) => c.id === e.data.criterion_id);
    if (criterion) criterion.amended = `${e.data.current} → ${e.data.proposed}`;
  });
  const cases = accepted.test_plan?.cases || [];
  const qa = accepted.qa_report;
  const results = Object.fromEntries((qa?.results || []).map((r) => [r.case_id, r]));
  const testRuns = events.filter((e) => e.type === 'build.checks');
  const visual = events.filter((e) => ['visual.reviewed', 'visual.skipped', 'visual.fixed'].includes(e.type));
  if (!criteria.length && !cases.length && !testRuns.length) return empty('No checks yet. The Tester plans them before the build; real test runs and the QA report follow it.');

  const sections = [];

  // Summary: the verdict and what the numbers are.
  const summary = el('section', 'check-summary');
  const counts = { passed: 0, failed: 0, blocked: 0, not_run: 0 };
  Object.values(results).forEach((r) => { counts[r.status] = (counts[r.status] || 0) + 1; });
  // Once the work is handed over, the facts say how it stands: the Tester's word stood as "Needs repair" beside checks that all passed.
  const ended = events.filter((e) => ['build.completed', 'revision.completed'].includes(e.type)).at(-1)?.data;
  const verdict = ended && hasOpenPoints(ended) ? ['warn', `${plural((ended.open || []).length || 1, 'thing')} to look at`]
    : ended && qa ? ['ok', counts.not_run ? `Passed, ${counts.not_run} not tried` : 'Passed'] : qa ? VERDICT[qa.verdict] || ['idle', qa.verdict] : ['idle', cases.length ? 'Planned, not run yet' : 'No QA report'];
  summary.append(el('span', `verdict ${verdict[0]}`, verdict[1]));
  const facts = el('p', 'check-facts');
  if (qa) {
    [['passed', 'passed'], ['failed', 'failed'], ['blocked', 'blocked'], ['not_run', 'not run']].forEach(([key, label]) => {
      if (!counts[key] && key !== 'passed') return;
      facts.append(el('b', '', counts[key]), ` ${label} · `);
    });
  } else facts.append(`${plural(cases.length, 'planned case')} · `);
  const last = testRuns.at(-1);
  facts.append(last ? `last test run ${last.data.passed ? 'passed' : 'failed'}${last.data.duration_ms ? ` in ${(last.data.duration_ms / 1000).toFixed(1)}s` : ''}` : 'tests not run yet');
  summary.append(facts);
  sections.push(summary);

  if (criteria.length) {
    const box = checkSection('What is tested', 'One line each. Open one for the exact wording and its test cases.');
    const list = el('ol', 'criteria');
    const short = shortPlan(accepted.project_plan).checks;
    criteria.forEach((c) => {
      const linked = cases.filter((tc) => (tc.criterion_ids || []).includes(c.id));
      const item = el('li', 'criterion');
      const row = el('details');
      const head = el('summary', 'criterion-head');
      head.append(icon('chevron', 'chev'), el('span', 'line', short[c.id] || atAGlance(c.statement)), outcomeMark(criterionStatus(linked, results, !!qa)));
      const text = el('p', '', `${c.id}: ${c.statement}`);
      const meta = el('p', 'check-meta', `${METHOD[c.verification] || c.verification || ''}${c.amended ? ` · threshold changed by you: ${c.amended}` : ''}`);
      row.append(head, text, meta);
      item.append(row);
      if (linked.length) {
        const chips = el('div', 'case-chips');
        linked.forEach((tc) => chips.append(el('span', `case-chip ${CASE_TONE[results[tc.id]?.status] || 'idle'}`, tc.id)));
        row.append(chips);
      }
      list.append(item);
    });
    box.append(list);
    sections.push(box);
  }

  if (cases.length) {
    const box = el('details', 'check-section check-fold');
    box.append(el('summary', '', `${plural(cases.length, 'test case')}, in the Tester's words`), el('p', 'check-note', qa ? 'Result and evidence, read from the real test output.' : 'Planned; nothing has run yet.'));
    const list = el('ul', 'cases');
    cases.forEach((tc) => {
      const result = results[tc.id];
      const row = el('li', 'case');
      const head = el('div', 'case-head');
      head.append(el('strong', '', tc.id), el('span', 'case-layer', `${words(tc.layer || '')}${tc.edge_case ? ' · edge case' : ''}`));
      if (qa) head.append(outcomeMark(result?.status || 'not_run'));
      row.append(head, el('p', '', tc.description || ''));
      if (result?.evidence) row.append(el('p', 'case-evidence', result.evidence));
      list.append(row);
    });
    box.append(list);
    sections.push(box);
  }

  if (qa?.defects?.length) {
    const box = checkSection('Defects');
    const list = el('ul', 'defects');
    qa.defects.forEach((d) => {
      const row = el('li', 'defect');
      const head = el('div', 'case-head');
      head.append(el('strong', '', d.id), el('span', `outcome ${d.severity === 'minor' ? 'idle' : 'bad'}`, d.severity), el('span', 'case-layer', `owner: ${AGENT_LABEL[d.owner] || d.owner}`));
      const dl = el('dl', 'defect-facts');
      dl.append(el('dt', '', 'Expected'), el('dd', '', d.expected), el('dt', '', 'Actual'), el('dd', '', d.actual));
      row.append(head, dl);
      list.append(row);
    });
    box.append(list);
    sections.push(box);
  }

  if (testRuns.length) {
    const box = checkSection('Automated test runs', 'Run by the platform, not by a model: the module\'s tests, then the app and every page rendered.');
    const list = el('ul', 'test-runs');
    testRuns.forEach((e) => {
      const d = e.data;
      const row = el('li', `test-run ${d.passed ? 'ok' : 'bad'}`);
      const head = el('div', 'case-head');
      head.append(icon(d.passed ? 'check' : 'x'), el('strong', '', `${d.label || 'Tests'}${d.round ? ` · repair ${d.round}` : ''}`),
        el('span', 'case-layer', `${d.passed ? 'passed' : 'failed'}${d.duration_ms ? ` · ${(d.duration_ms / 1000).toFixed(1)}s` : ''} · ${clock(e.created_at)}`));
      row.append(head);
      if (d.command) row.append(el('code', 'test-command', d.command));
      if (d.output) {
        const more = el('details', 'test-output');
        more.append(el('summary', '', 'Output'), el('pre', '', d.output));
        row.append(more);
      }
      list.append(row);
    });
    box.append(list);
    sections.push(box);
  }

  if (visual.length) {
    const box = checkSection('Visual review', 'Screenshots of the page and every tab, reviewed by the Designer against the design.');
    visual.forEach((e) => {
      if (e.type === 'visual.skipped') box.append(el('p', 'check-meta', `Skipped: ${e.data.reason}`));
      if (e.type === 'visual.fixed') box.append(el('p', 'check-meta', e.data.passed ? `Fixed in ${plural(e.data.files.length, 'file')}; the checks passed again.` : 'A fix was tried but broke the checks, so it was undone.'));
      if (e.type === 'visual.reviewed') {
        box.append(el('p', '', e.data.verdict === 'looks_right' ? 'The page and every tab look as designed.' : `${plural(e.data.issues.length, 'issue')} found:`));
        if (e.data.issues?.length) {
          const list = el('ul', 'visual-issues');
          e.data.issues.forEach((issue) => {
            const li = el('li');
            if (typeof issue === 'string') li.textContent = issue;
            else li.append(el('strong', '', `${issue.where || 'Page'}: `), issue.problem || '', issue.fix ? el('span', 'check-meta', ` Fix: ${issue.fix}`) : '');
            list.append(li);
          });
          box.append(list);
        }
      }
    });
    sections.push(box);
  }

  body.replaceChildren(...sections);
  // The tab says when something needs a look: failed or blocked cases, a failed test run, open points, or,
  // before the work is handed over, a verdict that is not "ready for review".
  const bad = counts.failed + counts.blocked + (last && !last.data.passed ? 1 : 0);
  const flagged = bad || (ended ? hasOpenPoints(ended) : qa && qa.verdict !== 'ready_for_review');
  $('#checks-badge').hidden = !flagged;
  $('#checks-badge').textContent = bad || '!';
  $('#checks-badge').setAttribute('aria-label', flagged ? `${verdict[1]}${bad ? `, ${bad} failing` : ''}` : '');
}

const AGENT_LABEL = { project_manager: 'Project Manager', researcher: 'Researcher', designer: 'Designer', builder: 'Module Builder', tester: 'Tester' };
const money = (value) => `$${(value || 0).toFixed(4)}`;
const words = (text) => text.split('_').join(' ');
const modelName = (id) => (/^claude-[a-z]+(-\d+)+$/.test(id) ? id.replace(/^claude-/, '').replace(/^(\w)/, (c) => c.toUpperCase()).replace(/-(\d+)-(\d+)$/, ' $1.$2') : id);

function cell(row, text) {
  const td = document.createElement('td');
  td.textContent = text;
  row.append(td);
}

function issueList(target, items, empty) {
  target.replaceChildren(...(items.length ? items : [empty]).map((text) => {
    const li = document.createElement('li');
    li.textContent = text;
    if (!items.length) li.className = 'muted';
    return li;
  }));
}

function usageBar(item, top) {
  const bar = document.createElement('div');
  bar.className = 'usage-bar';
  bar.setAttribute('role', 'img');
  const label = AGENT_LABEL[item.agent] || modelName(item.agent);
  bar.setAttribute('aria-label', `${label}: ${money(item.cost_usd)}, ${Math.round(item.share * 100)} percent`);
  const name = document.createElement('span');
  name.textContent = label;
  const track = document.createElement('span');
  track.className = 'track';
  const fill = document.createElement('span');
  fill.className = 'fill';
  fill.style.width = `${(item.cost_usd / top) * 100}%`;
  track.append(fill);
  const value = document.createElement('span');
  value.className = 'value';
  value.textContent = `${money(item.cost_usd)} · ${Math.round(item.share * 100)}%`;
  bar.append(name, track, value);
  return bar;
}

async function loadUsage() {
  const runId = state.runId || state.project?.runs?.[0]?.id;
  try {
    if (runId) {
      const report = await api(`/api/v1/runs/${runId}/report`);
      $('#usage-run-summary').textContent = report.replayed
        ? `${report.calls} calls · replayed run, no real cost`
        : `${report.calls} calls · ${report.output_tokens} output tokens · ${money(report.cost_usd)} · ${report.repair_rounds} repair rounds · ${report.revisions} changes`;
      $('#usage-run-agents').replaceChildren(...report.agents.map((row) => {
        const tr = document.createElement('tr');
        cell(tr, AGENT_LABEL[row.agent] || row.agent);
        cell(tr, row.models.map(modelName).join(', '));
        cell(tr, row.calls);
        cell(tr, row.output_tokens);
        cell(tr, money(row.cost_usd));
        return tr;
      }));
      $('#usage-run-models').replaceChildren(...report.models.map((row) => {
        const tr = document.createElement('tr');
        cell(tr, modelName(row.model));
        cell(tr, row.calls);
        cell(tr, row.output_tokens);
        cell(tr, money(row.cost_usd));
        return tr;
      }));
      issueList($('#usage-run-issues'), [
        ...report.rejections.map((r) => `${AGENT_LABEL[r.agent] || r.agent} output rejected (${words(r.kind)}) ×${r.count}`),
        ...report.test_failures.map((f) => `Tests failed: ${words(f.kind)} ×${f.count}`),
      ], 'No rejected output and no failed tests.');
    } else {
      $('#usage-run-summary').textContent = 'No run yet.';
      $('#usage-run-agents').replaceChildren();
      $('#usage-run-models').replaceChildren();
      issueList($('#usage-run-issues'), [], 'Nothing to report.');
    }
    const summary = await api(`/api/v1/reports${state.projectId ? `?project_id=${state.projectId}` : ''}`);
    $('#usage-project-summary').textContent = summary.runs
      ? `${summary.runs} run${summary.runs === 1 ? '' : 's'} · ${money(summary.cost_usd)}${summary.avg_cost_per_built_run ? ` · ${money(summary.avg_cost_per_built_run)} per built run` : ''}`
      : 'No runs with real cost yet.';
    const top = Math.max(...summary.by_agent.map((a) => a.cost_usd), 1e-9);
    $('#usage-bars').replaceChildren(...summary.by_agent.map((a) => usageBar(a, top)));
    const modelTop = Math.max(...summary.by_model.map((m) => m.cost_usd), 1e-9);
    $('#usage-model-bars').replaceChildren(...summary.by_model.map((m) => usageBar({ agent: m.model, cost_usd: m.cost_usd, share: summary.cost_usd ? m.cost_usd / summary.cost_usd : 0 }, modelTop)));
    issueList($('#usage-recurring'), summary.recurring.map((r) => `${words(r.source.replace(':', ' '))} (${AGENT_LABEL[r.agent] || r.agent}, ×${r.count}): ${r.hint}`),
      'Nothing has recurred yet.');
  } catch (error) {
    $('#usage-run-summary').textContent = error.message;
  }
}

/* ---------- event handling ---------- */

function handle(event) {
  const data = event.data;
  const hub = HUB.id;
  state.eventTime = event.created_at;
  if (['build.checks', 'build.completed', 'build.failed', 'visual.reviewed', 'visual.fixed', 'visual.skipped', 'criterion.amended', 'criterion.changed'].includes(event.type)
    || (event.type === 'artifact.accepted' && ['task_spec', 'test_plan', 'qa_report'].includes(data.name))) scheduleChecks();
  switch (event.type) {
    case 'run.created':
      state.asked = data.goal || '';
      state.runKind = data.kind;
      break;
    case 'workflow.started':
      setPhase('running');
      setNode(hub, 'running', 'Coordinating');
      addTimeline('Workflow started', 'blue', `Steps: ${[...new Set(data.steps)].map((id) => NAMES[id]).join(' → ')}`);
      break;
    case 'brief.proposed': {
      const brief = data.brief || data;
      state.briefs[brief.round] = brief;
      state.brief = { ...brief, status: 'proposed' };
      state.briefBusy = null;
      renderBrief();
      setNode('researcher', 'done', 'Brief ready');
      setNode(hub, 'waiting', 'Needs you');
      addTimeline(brief.round > 1 ? `Brief updated (round ${brief.round})` : `${NAMES.researcher} drafted a brief`, 'amber',
        `${plural(brief.features.length, 'feature')} to tick${brief.questions.length ? ` · ${plural(brief.questions.length, 'question')}` : ''}`);
      $('#brief-gate-title').textContent = brief.round > 1 ? `The agents updated the brief (round ${brief.round})` : 'The agents drafted a brief';
      setPhase('brief');
      // Live, or the open brief of a reopened run: show it. An older round replayed from history stays put.
      if (event.sequence > state.replayUntil || brief.round === state.briefRound) showTab('brief');
      break;
    }
    case 'run.stopping':
      setStopping(true);
      setRunStatus('Stopping. The agents finish what they are in the middle of…');
      addTimeline('Stopping: the agents finish the answer they are writing', 'amber');
      break;
    case 'run.interrupted':
      if (data.by === 'user') {
        setFailure({ title: 'You stopped the agents', reason: 'Your request and the work accepted so far are kept.', actions: [{ action: 'retry' }] });
        setPhase(state.built ? 'built' : 'failed');
        setNode(data.agent_id, 'idle', 'Stopped');
        break;
      }
      setFailure({ title: 'The platform was closed while the agents were working',
        reason: 'Nothing is wrong with your request, and your files are safe. Keep going and the agents pick up where they stopped.',
        actions: [{ action: 'retry' }] });
      setPhase(state.built ? 'built' : 'failed');
      setNode(data.agent_id, 'idle', 'Stopped');
      addTimeline('The platform was closed during this run', 'amber', data.message);
      break;
    case 'plan.stale':
      setStale(data);
      addTimeline('The module changed since this plan was made', 'amber', data.message);
      break;
    case 'brief.answered':
      addTimeline(`You sent your choices (round ${data.round})`, 'blue');
      break;
    case 'brief.skipped':
      state.briefBusy = null;
      if (state.brief) renderBrief();
      addTimeline(data.round > 1 ? 'The brief could not be updated this time' : 'The agents plan straight from your message', 'amber',
        data.round > 1 ? 'Your choices are kept in the brief; confirm it, or add notes.'
          : 'They could not draft a brief this time. Nothing is lost: they plan from what you wrote, and you approve the plan as usual.');
      break;
    case 'brief.confirmed':
      if (state.brief) state.brief.status = 'confirmed';
      if (data.features || data.answers) state.briefConfirmed = { ...state.briefConfirmed, ...data };
      state.briefBusy = null;
      if (event.sequence > state.replayUntil) dropDraft();
      renderBrief();
      setNode(hub, 'running', 'Writing plan');
      addTimeline('You confirmed the brief', 'blue', 'The agents plan the module from it.');
      setPhase('running');
      break;
    case 'run.stage_changed':
      // Before the plan is approved every agent only plans its part: the bar stays on Plan, so nobody
      // reads Build and Test as done when nothing was built.
      renderStages(state.approved || state.built || data.to === 'intake' ? data.to : 'planning');
      break;
    case 'handoff.requested':
      setNode(data.to, 'running', 'Briefed');
      addTimeline(`${NAMES[data.from]} → ${NAMES[data.to]}`, 'blue', data.task);
      break;
    case 'agent.started': {
      const label = data.step === 'setup' ? 'Drafting the brief' : data.agent_id === hub ? (data.step === 0 ? 'Scoping' : 'Writing plan') : 'Working';
      setNode(data.agent_id, 'running', data.step === 'colleague' ? 'Answering' : data.step === 'acceptance' ? 'Accepting the work' : label);
      setWorking(data.agent_id, true);
      if (data.step === 'colleague') break; // the question and the answer are shown themselves
      if (data.step === 'acceptance') addTimeline(`${NAMES[data.agent_id]} checks the code against what you asked`, 'blue');
      else if (data.step === 'setup') addTimeline(`${NAMES[data.agent_id]} is looking into the topic to draft a brief`, '', `${(data.skills || []).join(', ')}`);
      else addTimeline(`${NAMES[data.agent_id]} loaded ${data.skills.length} skills`, '', `${data.skills.join(', ')} · ~${data.prompt_tokens_est} prompt tokens`);
      break;
    }
    case 'agent.completed': {
      setWorking(data.agent_id, false);
      const seconds = (data.latency_ms / 1000).toFixed(1);
      const tokens = (data.usage?.input_tokens ?? 0) + (data.usage?.output_tokens ?? 0);
      if (data.step === 'colleague') break;
      if (data.step === 'acceptance') {
        addTimeline(data.missing?.length ? `${NAMES[data.agent_id]} sends it back` : `${NAMES[data.agent_id]} accepts the work`, data.missing?.length ? 'amber' : 'green',
          (data.missing || []).join(' · '));
        break;
      }
      const retry = data.attempts > 1 ? ` · ${data.attempts} attempts` : '';
      addTimeline(`${NAMES[data.agent_id]} replied`, 'green', `${seconds}s${tokens ? ` · ${tokens} tokens` : ''}${retry}`);
      break;
    }
    case 'artifact.accepted':
      addTimeline(`${data.name} accepted`, 'green', data.summary);
      break;
    case 'artifact.rejected':
      addTimeline(`${data.name} rejected (attempt ${data.attempt})`, 'amber', data.errors.join('; '));
      break;
    case 'plan.ready':
      addTimeline('Project plan ready for approval', 'green', 'Nothing has been built or run.');
      state.plan = data.plan;
      renderBrief();
      if (event.sequence > state.replayUntil) showTab('brief');
      break;
    case 'workflow.retried':
      setPhase('running');
      addTimeline(data.auto ? `${NAMES[data.agent_id] || data.agent_id} is trying the step again on its own` : `${NAMES[data.agent_id] || data.agent_id} step retried`,
        'blue', data.auto ? plainReason(data.error || '') : data.note ? `Your hint: ${data.note}` : 'Artifacts accepted before it are kept.');
      break;
    case 'agent.retried':
      addTimeline(`${NAMES[data.agent_id] || data.agent_id} is trying again on its own`, 'blue', plainReason(data.error || ''));
      break;
    case 'build.diagnosed':
      if (data.available) addTimeline('Builder diagnosed the failing tests', 'amber', `${data.cause} Fix: ${data.fix}`);
      break;
    case 'build.continued':
      setPhase('running');
      if (data.auto) addTimeline('Builder keeps fixing on its own', 'blue', `Repairing again with its diagnosis (attempt ${data.attempt}).`);
      else addTimeline('Continuing from the failed attempt', 'blue', data.note || 'The Builder fixes it with its diagnosis.');
      break;
    case 'build.repair_skipped':
      addTimeline(`${data.label}: repair round ${data.round} skipped`, 'amber', 'Its answer did not pass the checks; the next round starts fresh.');
      break;
    case 'qa.skipped':
      addTimeline('QA report skipped', 'amber', 'The module passed its tests; the Tester could not write a valid report.');
      break;
    case 'build.retried':
      setPhase('running');
      addTimeline('Build retried', 'blue', data.note ? `Your hint: ${data.note}` : 'The approved plan is used again.');
      break;
    case 'plan.approved':
      state.approved = true;
      if (state.brief) renderBrief();
      setStale(null);
      setPhase('running');
      addTimeline('You approved the plan', 'blue', 'The Builder starts writing the module.');
      break;
    case 'build.files_written':
      addTimeline(`${data.label}: ${plural(data.files.length, 'file')} written`, 'blue',
        data.scaffolded?.length ? `Platform added ${data.scaffolded.join(', ')}` : '', { files: data.files });
      break;
    case 'build.files_read':
      addTimeline(`Builder read ${data.paths.length} file(s)`, 'blue', `${data.paths.join(', ')}${data.reason ? ` · ${data.reason}` : ''}`);
      break;
    case 'module.uncommitted':
      addTimeline(`${plural(data.count, 'file')} already changed in the module folder`, 'amber', data.paths.join(', '));
      break;
    case 'module.restored':
      addTimeline(`Undone: ${plural(data.files.length, 'file')} put back`, 'amber', data.files.join(', '));
      break;
    case 'build.checks':
      // Minutes before a first build is finished it can be used (5 to 10 of 15, measured 2026-12-30): nobody has to wait for the rest.
      if (data.passed && state.runKind === 'module' && !state.built && state.phase === 'running') $('#early').hidden = false;
      addTimeline(data.passed ? 'Automated tests passed' : `Automated tests failed${data.round ? ` (after repair ${data.round})` : ''}`,
        data.passed ? 'green' : 'red', data.passed ? `${data.command} · ${(data.duration_ms / 1000).toFixed(1)}s` : data.output.slice(-200));
      break;
    case 'build.completed':
      state.built = true;
      if (state.brief) renderBrief();
      showOpenPoints(data);
      setPhase('built');
      [...SPECIALISTS.map((a) => a.id), hub].forEach((id) => setNode(id, 'done'));
      loadTeam(false);
      if (hasOpenPoints(data)) addTimeline(data.kind === 'feature' ? 'Feature added, with points to look at' : 'Module built, with points to look at', 'amber', `${data.version} · ${data.files.length} files in the module`);
      else addTimeline(data.kind === 'feature' ? 'Feature verified' : 'Build verified', 'green', `${data.version} · ${data.files.length} files in the module`);
      scheduleRefresh(true);
      break;
    case 'build.failed':
      state.built = !data.rolled_back;
      if (data.rolled_back) {
        setFailure({ title: 'The feature was rolled back', detail: data.reason,
          reason: 'It could not pass the tests yet, so the module was put back exactly as it was; the attempt is kept.',
          actions: [{ action: 'retry', label: 'Keep going' }] });
        setPhase('failed');
      } else {
        setFailure({ title: 'The build did not pass its tests', detail: data.reason,
          reason: 'The files are kept. The Builder can keep going from here, or you describe what is wrong.',
          actions: [{ action: 'retry', label: 'Keep going' }, { action: 'change' }] });
        setPhase('built');
      }
      scheduleRefresh();
      addTimeline('Build failed its tests', 'red', data.reason);
      break;
    case 'revision.requested':
      state.built = true; // a change run on an uploaded module has a module from the start
      state.asked = data.request || '';
      setPhase('running');
      addTimeline(`Change request ${data.number}`, 'blue', data.request);
      break;
    case 'revision.completed':
      showOpenPoints(data);
      setPhase('built');
      scheduleRefresh();
      scheduleRefresh(true);
      if (hasOpenPoints(data)) addTimeline(`Change ${data.number} applied, with points to look at`, 'amber', '', { files: data.files });
      else addTimeline(`Change ${data.number} applied`, 'green', '', { files: data.files });
      loadTeam(false);
      break;
    case 'build.accepted':
      setPhase('built');
      scheduleRefresh();
      addTimeline('You kept it as it is', 'blue');
      break;
    case 'build.undone':
      setPhase('built');
      scheduleRefresh(true);
      addTimeline('You undid this change', 'blue', 'The version before it is back.');
      loadTeam(false);
      break;
    case 'revision.failed':
      setFailure({ title: `Change ${data.number} was rolled back`,
        reason: 'Its tests did not pass, so the module was restored to the version before it. Describe the change differently, or in smaller steps.',
        actions: [{ action: 'change', label: 'Describe it again' }] });
      setPhase('built');
      addTimeline(`Change ${data.number} rolled back`, 'amber', 'Tests did not pass, previous version restored.');
      break;
    case 'message.created': {
      // A reopened run places each stored message where its event is, between the activity rows.
      const stored = state.pendingMessages.get(data.message_id);
      if (stored) {
        state.pendingMessages.delete(data.message_id);
        addMessage(stored);
      } else if (!state.shown.has(data.message_id)) return syncMessages();
      break;
    }
    case 'question.asked':
      setNode(data.agent_id, 'waiting', 'Needs you');
      addTimeline(`${NAMES[data.agent_id]} needs your input`, 'amber', data.question);
      break;
    case 'criterion.question':
      $('#criterion-title').textContent = `${data.criterion_id}: ${data.statement}`;
      $('#criterion-measured').textContent = data.measured;
      $('#criterion-current').textContent = data.current || '(see the criterion)';
      $('#criterion-proposed').textContent = data.proposed || '(none)';
      $('#criterion-reason').textContent = data.reason;
      setNode('builder', 'waiting', 'Needs you');
      addTimeline(`${data.criterion_id} cannot be reached`, 'amber', `Measured ${data.measured}; proposed ${data.proposed}.`);
      setPhase('criterion');
      break;
    case 'criterion.checked':
      if (data.verdict === 'code_bug') addTimeline('Builder: the code, not the threshold, is wrong', '', 'Repairing instead of asking.');
      break;
    case 'criterion.answered':
      setPhase('running');
      setNode('builder', 'running', 'Working');
      addTimeline(`You chose: ${{ accept: 'accept the new threshold', keep: 'keep the threshold', stop: 'stop the build' }[data.decision]}`, 'blue');
      break;
    case 'criterion.changed':
      if (NAMES[data.by]) addTimeline(`${data.criterion_id} was an estimate and now reads: ${data.statement}`, 'green', data.why || '');
      break;
    case 'artifact.accepted_with_notes':
      addTimeline(`${NAMES[data.agent_id] || 'The agent'}'s work was accepted with open remarks`, '', (data.notes || []).join(' '));
      break;
    case 'criterion.amended':
      addTimeline(`${data.criterion_id} changed: ${data.current} → ${data.proposed}`, 'green', 'Approved by you; recorded in the run.');
      break;
    case 'workflow.paused':
      setPhase('waiting', `${NAMES[data.agent_id]} is waiting for your answer.`);
      break;
    case 'question.answered':
      setPhase('running');
      setNode(data.agent_id, 'running', 'Resumed');
      addTimeline('You answered', 'blue');
      break;
    case 'team.asked':
      setAsking(data);
      addTimeline(`${NAMES[data.from]} asks ${NAMES[data.to]}`, 'blue', data.question);
      break;
    case 'team.answered':
      setAsking(null);
      addTimeline(`${NAMES[data.to]} answers ${NAMES[data.from]}`, 'green', `${data.answer}${data.changed?.length ? ` Corrected in their own part: ${data.changed.join(', ')}.` : ''}`);
      break;
    case 'handoff.returned':
      setNode(data.from, 'done');
      addTimeline(`${NAMES[data.from]} → ${NAMES[data.to]}`, 'green', data.summary);
      break;
    case 'workflow.completed':
      setPhase('plan');
      setNode(hub, 'done');
      break;
    case 'agent.failed':
      setFailure({ title: `${NAMES[data.agent_id] || 'An agent'} could not finish`, detail: data.error,
        reason: `${plainReason(data.error)} ${state.built ? 'The module is unchanged.' : 'The work accepted before this step is kept.'}`,
        actions: state.built ? [{ action: 'change', label: 'Try the change again' }] : [{ action: 'retry' }] });
      setPhase(state.built ? 'built' : 'failed');
      setWorking(data.agent_id, false);
      setNode(data.agent_id, 'failed');
      addTimeline(`${NAMES[data.agent_id] || data.agent_id} failed`, 'red', data.error); // the card is the message; no toast
      break;
  }
}

function hasOpenPoints(data) {
  return data.checks_passed === false || (data.open || []).length > 0; // passing tests do not show everything
}

// The module was delivered with points that are not right yet: a card to look at, not an error.
function showOpenPoints(data) {
  if (!hasOpenPoints(data)) return;
  setFailure({ kind: 'open_points', title: 'The module is ready to open; a few points are worth a look', open: data.open,
    reason: 'You can use it now. This is not right yet:', actions: [{ action: 'change', label: 'Describe what to fix' }] });
}

// Messages without a message.created event (older runs) are shown once the replay has caught up.
function flushPending(sequence) {
  if (!state.pendingMessages.size || sequence < state.replayUntil) return;
  state.pendingMessages.forEach(addMessage);
  state.pendingMessages.clear();
}

function openStream(after) {
  state.source?.close();
  const source = new EventSource(`/api/v1/runs/${state.runId}/events/stream?after=${after}`);
  state.source = source;
  setLive(null); // the stream begins with the lines of now
  source.addEventListener('activity', (message) => { const lines = JSON.parse(message.data); state.queue = state.queue.then(() => setLive(lines)).catch(console.error); });
  source.addEventListener('run_event', (message) => {
    const event = JSON.parse(message.data);
    state.cursor = event.sequence;
    state.queue = state.queue.then(() => handle(event)).then(() => flushPending(event.sequence)).catch(console.error);
  });
  const ended = () => { if (state.source === source) state.queue.then(loadRun); };
  source.addEventListener('end', () => { source.close(); ended(); });
  // A dropped connection reconnects by itself; a refused one does not.
  source.addEventListener('error', () => { if (source.readyState === EventSource.CLOSED) setTimeout(ended, 3000); });
}

/* ---------- guided setup: the brief ---------- */
// A run started with setup: true answers the first message with a brief (brief.proposed): what the agents
// understood, features to tick and questions with a recommended answer. What the developer changes is kept
// per run in localStorage until they confirm, so a reload or the next round never loses it.
const LEVELS = [
  ['core', 'Core', 'The lesson needs these.'],
  ['recommended', 'Recommended', 'Worth having. Untick to keep the module small.'],
  ['advanced', 'Advanced', 'For a deeper module; each one adds build time.'],
];
const BRIEF_ROUNDS = 3;
const briefKey = () => `mf-brief:${state.runId}`;

function loadDraft() {
  try { return JSON.parse(localStorage.getItem(briefKey())) || {}; } catch { return {}; }
}

function storeDraft(draft) {
  try { localStorage.setItem(briefKey(), JSON.stringify(draft)); } catch { /* storage off: choices last until a reload */ }
}

function dropDraft() {
  try { localStorage.removeItem(briefKey()); } catch { /* nothing stored */ }
}

// What the form shows. The brief carries what was sent before (answers, other, features' selected); the local
// draft only holds edits not sent yet in this round. A question the developer was unsure about takes the new
// recommendation. A server that does not echo answers yet falls back to the draft of the round before.
function briefChoices(brief) {
  const stored = loadDraft();
  const sameRound = stored.round === brief.round;
  const echoes = brief.answers !== undefined;
  const draft = sameRound || !echoes ? stored : {};
  const sentUnsure = new Set([...(brief.unsure || []), ...(!echoes && !sameRound ? stored.unsure || [] : [])]);
  const features = Object.fromEntries(brief.features.map((f) => [f.id, draft.features && f.id in draft.features ? draft.features[f.id] : !!f.selected]));
  const answers = {};
  brief.questions.forEach((q) => {
    const known = new Set(q.options.map((o) => o.value));
    const pick = (values) => (values ? values.filter((v) => known.has(v)) : null);
    const mine = sameRound ? pick(draft.answers?.[q.id]) : null;
    const sent = sentUnsure.has(q.id) ? null : pick(echoes ? brief.answers[q.id] : draft.answers?.[q.id]);
    answers[q.id] = mine ?? sent ?? q.recommended.filter((v) => known.has(v));
    if (!q.multiple) answers[q.id] = answers[q.id].slice(0, 1);
  });
  const other = { ...(echoes ? brief.other || {} : {}), ...(draft.other || {}) };
  return { features, answers, other, unsure: sameRound ? draft.unsure || [] : [], notes: sameRound ? draft.notes || '' : '' };
}

function briefTag(text, tone) {
  return el('span', `brief-tag ${tone}`, text);
}

function briefSection(title, note) {
  const section = el('section', 'brief-section');
  const id = `brief-${title.toLowerCase().replace(/[^a-z]+/g, '-')}`;
  const heading = el('h3', '', title);
  heading.id = id;
  section.setAttribute('aria-labelledby', id);
  section.append(heading);
  if (note) section.append(el('p', 'brief-sub', note));
  return section;
}

function briefList(items, empty) {
  const list = el('ul', 'brief-list');
  (items.length ? items : [empty]).forEach((text) => list.append(el('li', items.length ? '' : 'muted', text)));
  return list;
}

// Round 2 and later: what the agents changed since the round before, from the two briefs.
function briefChanges(before, now) {
  const items = [];
  const titles = (list) => new Map(list.map((x) => [x.id, x]));
  const oldF = titles(before.features);
  const newF = titles(now.features);
  now.features.filter((f) => !oldF.has(f.id)).forEach((f) => items.push(['plus', `New feature: ${f.title}`]));
  before.features.filter((f) => !newF.has(f.id)).forEach((f) => items.push(['minus', `Feature dropped: ${f.title}`]));
  const oldQ = titles(before.questions);
  const newQ = titles(now.questions);
  before.questions.filter((q) => !newQ.has(q.id)).forEach((q) => items.push(['check', `Settled for you: ${q.question}`]));
  now.questions.filter((q) => !oldQ.has(q.id)).forEach((q) => items.push(['help', `New question: ${q.question}`]));
  now.questions.filter((q) => oldQ.has(q.id) && String(oldQ.get(q.id).recommended) !== String(q.recommended))
    .forEach((q) => items.push(['edit', `New recommendation for: ${q.question}`]));
  if (before.understanding !== now.understanding) items.push(['edit', 'Their understanding of the module is updated (above).']);
  now.assumptions.filter((a) => !before.assumptions.includes(a)).forEach((a) => items.push(['plus', `Assumption: ${a}`]));
  now.out_of_scope.filter((a) => !before.out_of_scope.includes(a)).forEach((a) => items.push(['minus', `Left out: ${a}`]));
  return items;
}

function renderFeatures(brief, choices, open) {
  const section = briefSection('Features', open ? 'Untick what you do not want. Every feature you keep becomes a check the Tester runs.' : '');
  LEVELS.forEach(([level, name, note]) => {
    const features = brief.features.filter((f) => (f.level || 'recommended') === level);
    if (!features.length) return;
    const group = el('fieldset', `brief-group level-${level}`);
    const legend = el('legend', '', name);
    legend.append(el('span', 'legend-note', note));
    const list = el('div', 'feature-list');
    group.append(legend, list);
    features.forEach((feature) => {
      const row = el('label', 'feature');
      const box = el('input');
      Object.assign(box, { type: 'checkbox', checked: choices.features[feature.id], disabled: !open });
      box.dataset.feature = feature.id;
      const text = el('span', 'feature-text');
      text.append(el('span', 'feature-title', feature.title), el('span', 'feature-why', feature.why || ''));
      row.append(box, text);
      list.append(row);
    });
    section.append(group);
  });
  return section;
}

function renderQuestion(question, choices, open) {
  const box = el('fieldset', 'question');
  box.dataset.question = question.id;
  const legend = el('legend', 'q-title', question.question);
  if (question.multiple) legend.append(el('span', 'q-multi', 'Pick any'));
  box.append(legend);
  if (question.why) {
    const why = el('p', 'q-why', question.why);
    why.id = `why-${question.id}`;
    box.setAttribute('aria-describedby', why.id);
    box.append(why);
  }
  const unsure = choices.unsure.includes(question.id);
  const options = el('div', 'q-options');
  question.options.forEach((option) => {
    const row = el('label', 'option');
    const input = el('input');
    Object.assign(input, { type: question.multiple ? 'checkbox' : 'radio', name: `q-${question.id}`, value: option.value,
      checked: choices.answers[question.id].includes(option.value), disabled: !open || unsure });
    const text = el('span', 'opt-text');
    const label = el('span', 'opt-label', option.label);
    if (question.recommended.includes(option.value)) label.append(briefTag('Recommended', 'blue'));
    text.append(label);
    if (option.explain) text.append(el('span', 'opt-explain', option.explain));
    row.append(input, text);
    options.append(row);
  });
  box.append(options);
  const extra = el('div', 'q-extra');
  const otherRow = el('label', 'q-other');
  const other = el('input');
  Object.assign(other, { type: 'text', value: choices.other[question.id] || '', placeholder: question.multiple ? 'Add your own' : 'Your own answer',
    maxLength: 300, disabled: !open || unsure, autocomplete: 'off' });
  other.dataset.other = question.id;
  otherRow.append(el('span', 'q-other-label', 'Something else'), other);
  const unsureRow = el('label', 'q-unsure');
  const toggle = el('input');
  Object.assign(toggle, { type: 'checkbox', checked: unsure, disabled: !open });
  toggle.dataset.unsure = question.id;
  unsureRow.append(toggle, 'I don\u2019t know yet');
  extra.append(otherRow, unsureRow);
  box.append(extra);
  box.classList.toggle('is-unsure', unsure);
  return box;
}

function renderQuestions(brief, choices, open) {
  const section = briefSection('Questions', 'Answer what you can. Anything you leave takes the recommended choice; \u201cI don\u2019t know yet\u201d asks the agents to suggest one.');
  const groups = [...new Set(brief.questions.map((q) => q.group || 'Other'))];
  groups.forEach((name) => {
    const group = el('div', 'q-group');
    group.append(el('h4', 'q-group-title', name));
    brief.questions.filter((q) => (q.group || 'Other') === name).forEach((q) => group.append(renderQuestion(q, choices, open)));
    section.append(group);
  });
  return section;
}

const SOURCE = { user: ['You', 'blue'], request: ['Your request', 'green'], recommended: ['Recommended', 'amber'] };

// Decisions from earlier rounds (brief.settled): who decided and what, so nothing seems to vanish between rounds.
function renderSettled(settled, open) {
  const section = briefSection('Decided so far', open ? 'To change one, say so in the notes and press \u201cAsk me more / update\u201d.' : '');
  const list = el('dl', 'brief-answers');
  settled.forEach((d) => {
    const answer = el('dd');
    answer.append(d.answer || '\u2014');
    const [label, tone] = SOURCE[d.source] || [];
    if (label) answer.append(' ', briefTag(label, tone));
    list.append(el('dt', '', d.question), answer);
  });
  section.append(list);
  return section;
}

// A sentence of the agents, cut to what a person reads at a glance: for a plan written without its short part. It ends where
// the sentence can end: at its first comma or side clause, else before the words that only lead on.
function atAGlance(text) {
  let plain = String(text || '').replace(/\s*\([^()]*\)/g, '').split(/(?<=[a-z0-9)])[.;](?:\s|$)/)[0].trim();
  const parts = plain.split(/,\s+/);
  if (parts.length > 1 && /^(when|with|after|before|once|if|while)\b/i.test(plain)) { // the condition goes, what happens stays
    parts.shift();
    while (parts.length > 1 && (/=/.test(parts[0]) || parts[0].split(/\s+/).length < 5)) parts.shift();
    plain = parts.join(', ').replace(/^and\s+/, '').replace(/^./, (c) => c.toUpperCase());
  }
  if (plain.split(/\s+/).length <= 14) return plain.replace(/\.$/, '');
  const [first] = plain.split(/,\s|\s(?:in which|which|whose|where|while|so that|and the|and shows|and reports)\s/).reduce(([kept, done], part) => (
    done ? [kept, done] : kept ? [`${kept}, ${part}`, true] : [part, part.split(/\s+/).length >= 5]), ['', false]);
  const words = first.split(/\s+/);
  if (words.length <= 18) return first;
  const cut = words.slice(0, 15);
  while (cut.length > 5 && /^(a|an|the|and|or|of|to|with|for|in|on|at|as|by|from|same|its|their|two)$/i.test(cut.at(-1))) cut.pop();
  return `${cut.join(' ')}\u2026`;
}

// What a person reads of a plan: `short`, or its own sentences cut down. One line for each criterion, by its id.
function shortPlan(plan) {
  const short = plan?.short || {};
  const said = Object.fromEntries((short.checks || []).map((c) => [c.criterion_id, c.text]));
  return {
    willDo: short.will_do?.length ? short.will_do : (plan?.what_it_does || []).map(atAGlance),
    checks: Object.fromEntries((plan?.success_definition || []).map((s) => [s.criterion_id, said[s.criterion_id] || atAGlance(s.statement)])),
    watch: short.watch?.length ? short.watch : (plan?.risks || []).slice(0, 3).map(atAGlance),
  };
}

function renderPlan(body) {
  const short = shortPlan(state.plan);
  const box = el('section', 'plan-short');
  const title = el('h3', '', 'The plan');
  title.id = 'plan-short-title';
  box.setAttribute('aria-labelledby', title.id);
  const head = el('div', 'plan-head');
  head.append(title, state.built ? briefTag('Built', 'green') : state.approved ? briefTag('Approved', 'green') : briefTag('Needs your approval', 'amber'));
  box.append(head);
  [['What you will get', short.willDo], ['What the agents will test', Object.values(short.checks)], ['Good to know', short.watch]].forEach(([name, items]) => {
    if (items.length) box.append(el('h4', '', name), briefList(items, ''));
  });
  body.append(box);
}

// A confirmed brief reads as a short record: what is in, what was answered, what was left out.
function renderBriefRecord(brief, body) {
  const picked = state.briefConfirmed || briefChoices(brief);
  const kept = brief.features.filter((f) => picked.features?.[f.id] ?? f.selected);
  const dropped = brief.features.filter((f) => !kept.includes(f));
  const features = briefSection('Features');
  features.append(briefList(kept.map((f) => f.title), 'None'));
  if (dropped.length) features.append(el('p', 'brief-sub', `Not included: ${dropped.map((f) => f.title).join(', ')}.`));
  body.append(features);
  if (brief.settled?.length) body.append(renderSettled(brief.settled, false));
  else if (brief.questions.length) {
    const answers = briefSection('Answers');
    const list = el('dl', 'brief-answers');
    brief.questions.forEach((q) => {
      const values = picked.answers?.[q.id];
      const labels = q.options.filter((o) => (values?.length ? values : q.recommended).includes(o.value)).map((o) => o.label);
      const own = picked.other?.[q.id];
      let text = [...labels, ...(own ? [own] : [])].join(', ');
      if ((picked.unsure || []).includes(q.id)) text = 'Left to the agents';
      else if (!values?.length && !own) text = `${text} (recommended)`;
      list.append(el('dt', '', q.question), el('dd', '', text || '\u2014'));
    });
    answers.append(list);
    body.append(answers);
  }
  if (picked.notes) {
    const notes = briefSection('Your notes');
    notes.append(el('p', 'brief-text', picked.notes));
    body.append(notes);
  }
}

function renderBrief() {
  const brief = state.brief;
  let body = $('#brief-body');
  $('#tab-brief').hidden = !brief && !state.plan;
  if (!brief) {
    body.replaceChildren();
    $('#brief-actions').hidden = true;
    if (state.plan) renderPlan(body);
    return;
  }
  const busy = !!state.briefBusy;
  const open = brief.status === 'proposed' && !busy;
  const confirmed = brief.status === 'confirmed';
  const choices = briefChoices(brief);
  body.replaceChildren();
  $('#brief-form').classList.toggle('is-busy', busy);
  $('#brief-form').setAttribute('aria-busy', String(busy));

  const head = el('header', 'brief-head');
  const title = el('h2', 'brief-topic', brief.topic || 'Your module');
  title.id = 'brief-topic';
  title.tabIndex = -1;
  const meta = el('p', 'brief-meta');
  meta.append(confirmed ? briefTag('Confirmed', 'green') : busy ? briefTag('Updating', 'blue') : briefTag('Needs your choices', 'amber'),
    `Round ${brief.round} of up to ${BRIEF_ROUNDS} \u00b7 drafted by the Researcher`);
  head.append(title, meta);
  if (open) head.append(el('p', 'brief-hurry', 'In a hurry? The recommended choices are already picked: press \u201cLooks right, make the plan\u201d.'));
  // The line follows the run: a brief read after the build must not say that nothing is built.
  if (confirmed) head.append(el('p', 'brief-hurry', state.built ? 'The module was built from this brief.'
    : state.approved ? 'You approved the plan made from this brief; the Builder is working on it.'
    : state.plan ? 'Read the plan below. Nothing is built until you approve it.'
    : 'The agents plan the module from this brief. Nothing is built until you approve the plan.'));
  body.append(head);
  // With a plan, the plan comes first and what it was made from folds away.
  const sheet = body;
  if (state.plan && confirmed) {
    renderPlan(sheet);
    const before = el('details', 'brief-before');
    before.append(el('summary', '', 'What you asked for: features, answers and assumptions'));
    sheet.append(before);
    body = el('div', 'brief-before-body');
    before.append(body);
  }

  const understood = briefSection('What the agents understood');
  understood.append(el('p', 'brief-text', brief.understanding || ''));
  body.append(understood);

  const before = state.briefs[brief.round - 1];
  if ((before || brief.changes?.length) && brief.round > 1 && !confirmed) {
    const changes = briefSection(`What changed since round ${brief.round - 1}`);
    const written = (brief.changes || []).filter((c) => c?.text);
    const items = written.length ? written.map((c) => ['edit', c.text, c.why]) : before ? briefChanges(before, brief) : [];
    const list = el('ul', 'brief-changes');
    if (!items.length) list.append(el('li', 'muted', 'No changes to the features or questions. Your choices are kept.'));
    items.forEach(([name, text, why]) => {
      const item = el('li');
      const words = el('span', '', text);
      if (why) words.append(el('span', 'change-why', ` ${why}`));
      item.append(icon(name), words);
      list.append(item);
    });
    changes.append(list);
    if (items.length) changes.append(el('p', 'brief-sub', 'Your earlier choices are kept where the question is the same.'));
    body.append(changes);
  }

  if (confirmed) renderBriefRecord(brief, body);
  else {
    if (brief.settled?.length) body.append(renderSettled(brief.settled, open));
    body.append(renderFeatures(brief, choices, open));
    if (brief.questions.length) body.append(renderQuestions(brief, choices, open));
  }

  const scope = el('div', 'brief-two');
  const assumptions = briefSection('Assumptions', open ? 'Correct any of these in the notes.' : '');
  assumptions.append(briefList(brief.assumptions || [], 'None'));
  const out = briefSection('Left out');
  out.append(briefList(brief.out_of_scope || [], 'Nothing'));
  scope.append(assumptions, out);
  body.append(scope);

  if (!confirmed) {
    const notes = el('div', 'brief-notes');
    const label = el('label', '', 'Notes for the agents');
    label.htmlFor = 'brief-notes';
    const area = el('textarea');
    Object.assign(area, { id: 'brief-notes', rows: 3, maxLength: 2000, value: choices.notes, disabled: !open,
      placeholder: 'Anything the brief missed, or something to change' });
    notes.append(label, area);
    body.append(notes);
  }
  $('#brief-actions').hidden = confirmed;
  syncBriefActions();
}

function syncBriefActions() {
  const brief = state.brief;
  if (!brief) return;
  const open = brief.status === 'proposed' && !state.briefBusy;
  const last = brief.round >= BRIEF_ROUNDS;
  $('#brief-confirm').disabled = !open;
  $('#brief-refine').disabled = !open || last;
  const unsure = document.querySelectorAll('#brief-body [data-unsure]:checked').length;
  let hint = 'Anything you leave takes the recommended choice.';
  if (state.briefBusy === 'refine') hint = 'The agents are updating the brief\u2026';
  else if (state.briefBusy === 'confirm') hint = 'Starting the plan\u2026';
  else if (last) hint = 'This is the last round: make the plan, or add notes and the agents take them into the plan.';
  else if (unsure) hint = `You are unsure about ${plural(unsure, 'question')}: \u201cAsk me more\u201d gets a suggestion first.`;
  $('#brief-hint').textContent = hint;
}

function collectBrief() {
  const body = $('#brief-body');
  const features = {};
  body.querySelectorAll('[data-feature]').forEach((box) => { features[box.dataset.feature] = box.checked; });
  const answers = {};
  const other = {};
  const unsure = [];
  state.brief.questions.forEach((q) => {
    const box = body.querySelector(`[data-question="${CSS.escape(q.id)}"]`);
    if (!box) return;
    if (box.querySelector('[data-unsure]').checked) unsure.push(q.id);
    else answers[q.id] = [...box.querySelectorAll('input[name^="q-"]:checked')].map((input) => input.value);
    const text = box.querySelector('[data-other]').value.trim();
    if (text) other[q.id] = text;
  });
  return { features, answers, other, unsure, notes: $('#brief-notes')?.value.trim() || '' };
}

// Keep only what the developer changed, so the agents' next round can still move the rest.
function saveBriefInput(target) {
  const brief = state.brief;
  const draft = loadDraft();
  const now = collectBrief();
  draft.round = brief.round;
  draft.features = { ...(draft.features || {}) };
  draft.answers = { ...(draft.answers || {}) };
  if (target?.dataset.feature) draft.features[target.dataset.feature] = target.checked;
  const box = target?.closest('[data-question]');
  if (box) {
    const id = box.dataset.question;
    if (target.name?.startsWith('q-')) draft.answers[id] = now.answers[id] || [];
  }
  Object.assign(draft, { other: now.other, unsure: now.unsure, notes: now.notes });
  storeDraft(draft);
}

function briefInput(event) {
  const target = event.target;
  const box = target.closest('[data-question]');
  if (box && target.dataset.unsure !== undefined) {
    box.classList.toggle('is-unsure', target.checked);
    box.querySelectorAll('input[name^="q-"], [data-other]').forEach((input) => { input.disabled = target.checked; });
  }
  // One answer per single-choice question: typing your own replaces the picked option, and picking one clears yours.
  if (box && !box.querySelector('input[type=checkbox][name^="q-"]')) {
    if (target.dataset.other !== undefined && target.value.trim()) box.querySelectorAll('input[name^="q-"]').forEach((input) => { input.checked = false; });
    if (target.name?.startsWith('q-') && target.checked) box.querySelector('[data-other]').value = '';
  }
  saveBriefInput(target);
  syncBriefActions();
}

// said: a chat message sent while the brief is open; it travels as notes with the form's choices.
async function submitBrief(action, said = '') {
  const choices = collectBrief();
  const notes = [said, choices.notes].filter(Boolean).join('\n').slice(0, 4000);
  state.briefBusy = action;
  renderBrief();
  setPhase('running');
  setRunStatus(action === 'confirm' ? 'Brief confirmed. The agents start the plan\u2026' : 'The agents are updating the brief\u2026', 'Working');
  try {
    await api(`/api/v1/runs/${state.runId}/brief`, { method: 'POST', body: JSON.stringify({
      action, features: choices.features, answers: choices.answers, unsure: choices.unsure, other: choices.other, notes }) });
    if (action === 'confirm') {
      state.briefConfirmed = choices;
      dropDraft();
    } else {
      const draft = loadDraft();
      storeDraft({ ...draft, notes: '' });
    }
    openStream(state.cursor);
  } catch (error) {
    state.briefBusy = null;
    renderBrief();
    setPhase('brief');
    showError(error.message);
  }
}

function openBrief() {
  showTab('brief');
  $('#brief-topic')?.focus({ preventScroll: true });
  $('#panel-brief').scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
}

/* ---------- team: a module shared through its own GitHub repo ---------- */
// The loop: Get latest, prompt, open a pull request, review, merge on GitHub. GET /projects/{id}/team says
// where the folder stands and which buttons may run (actions: {ok, why}); it is checked when a project opens
// and on the button, never in a loop. Plain words first; git terms only under Git details.
const team = { state: null, busy: null, here: null, picked: null, browsing: null, branches: null, review: null, draft: null, result: null };
const CHANGE_WORD = { modified: 'Changed', added: 'New', untracked: 'New', deleted: 'Deleted', renamed: 'Renamed' };

// A refusal (409) means the platform did nothing, so it is safe to say so; any other error, it is not.
const refused = (error, text) => (error.status === 409 && !error.data?.saved && !/nothing (in your folder )?was changed/i.test(error.message) ? text : '');

function githubWeb(remote) {
  if (!remote) return null;
  const ssh = remote.match(/^git@github\.com:(.+?)(\.git)?$/);
  const web = ssh ? `https://github.com/${ssh[1]}` : remote.replace(/\.git$/, '');
  return web.startsWith('https://github.com/') ? web : null;
}

function setUpButton() {
  const button = el('button', 'ghost small', 'Set up this computer');
  button.type = 'button';
  button.addEventListener('click', () => checkComputer(true));
  $('#team-actions').append(button);
}

function teamButton(action, label, iconName, primary) {
  const button = el('button', `${primary ? 'primary' : 'ghost'} small`);
  button.type = 'button';
  button.append(icon(iconName), label);
  button.disabled = !!team.busy;
  button.addEventListener('click', () => runTeamAction(action));
  $('#team-actions').append(button);
}

function teamLink(url, label) {
  const link = el('a', 'team-link');
  Object.assign(link, { href: url, target: '_blank', rel: 'noopener' });
  link.append(label, icon('external'));
  return link;
}

// Changes that can go out: blocked files (a secret, a large file) are never shared, so they do not count.
const shareable = (t) => (t.changes || []).filter((c) => !c.blocked).length + (t.unpushed ?? t.ahead ?? 0);

// After a merge, what comes next goes into a new pull request.
const inPullRequest = (t) => !!(t?.work_branch && t.pull_request && t.pull_request.pushed !== false && !t.pull_request.merged);

// Which step of the loop the folder is at, for the small steps on a linked project.
function renderTeam() {
  const t = team.state;
  const strip = $('#team');
  strip.hidden = !t;
  if (!t) return showTeamPanel(false);
  const actions = t.actions || {};
  const blocked = (name) => (actions[name] && !actions[name].ok ? actions[name].why || '' : '');
  const text = $('#team-text');
  const whys = [];
  $('#team-actions').replaceChildren();
  $('#team-incoming').hidden = true;
  strip.dataset.tone = '';
  $('#team-check').disabled = !!team.busy;
  const linked = t.linked && t.repo !== false && t.git_installed !== false;
  $('#team-how').hidden = !linked;

  if (!t.linked) {
    text.textContent = 'This module is only on this computer';
    whys.push('Share it, and your teammates can open it, try it and work on it too.');
    if (actions.publish?.ok) teamButton('publish', 'Share with my team', 'users', false);
    else if (blocked('publish')) whys.splice(0, 1, blocked('publish'));
    $('#team-check').hidden = true;
  } else {
    $('#team-check').hidden = false;
    $('#team-check').title = `Check GitHub for updates${t.fetched_at && !t.fetch_error ? `. Checked ${ago(t.fetched_at)}` : ''}`;
    $('#team-git').textContent = [t.work_branch ? `On branch ${t.work_branch}` : t.branch && `On ${t.branch}`, t.remote_url,
      t.repo ? `${t.ahead || 0} ahead, ${t.behind || 0} behind${t.diverged ? ', diverged' : ''}` : '', t.path].filter(Boolean).join(' \u00b7 ');
    if (t.git_installed === false) {
      text.textContent = 'Git is not installed on this computer';
      whys.push('The team buttons need it. Your files are fine.');
      setUpButton();
      strip.dataset.tone = 'amber';
    } else if (t.repo === false) {
      text.textContent = 'This folder is not on GitHub yet';
      whys.push('To share the module, make a copy of it with New module > Upload existing module, then press Share with my team there.');
    } else {
      const pr = t.pull_request;
      const unshared = shareable(t);
      // Both changed the same lines: git cannot combine them, the agents can (in a copy; what the two together still fail is named, for the Builder).
      const clash = t.mergeable === false && t.behind > 0 && t.ahead > 0 && !pr?.merged && !t.in_progress;
      if (pr?.merged) {
        text.textContent = pr.empty ? 'Your branch has nothing that the team does not have. Get latest to go back to main.'
          : actions.pull?.ok ? 'Your pull request was merged. Get latest to carry on from the team\u2019s version.'
          : 'Your pull request was merged. What you have changed since goes into a new one.';
        strip.dataset.tone = 'green';
      } else if (t.in_progress) {
        text.textContent = `A ${t.in_progress} in this folder is not finished`;
        whys.push('The team buttons wait until it is. Your files are safe.');
        strip.dataset.tone = 'red';
      } else if (clash) {
        const files = t.conflicts || [];
        const where = files.length ? ` in ${files.length > 2 ? plural(files.length, 'file') : files.join(' and ')}` : '';
        text.textContent = t.work_branch && pr ? `A teammate changed the same lines as your pull request${where}`
          : `You and a teammate changed the same lines${where}`;
      } else if (t.work_branch && pr && pr.pushed === false) {
        text.textContent = 'Your changes are saved on this computer but not sent to GitHub yet.';
      } else if (t.work_branch && pr) {
        text.replaceChildren(pr.created ? 'Your pull request is open' : 'Your pull request is ready to open on GitHub', ' ',
          pr.url ? teamLink(pr.url, pr.created ? 'View it' : 'Finish it on GitHub') : el('span', 'team-when', pr.message || ''));
        if (unshared) text.append(el('span', 'team-when', ` \u00b7 ${plural(unshared, 'newer change')} not in it yet`));
        if (actions.combine?.ok) text.append(el('span', 'team-when', ' \u00b7 main has moved'));
      } else {
        const theirs = `Your team shared ${plural(t.behind, 'new change')}`;
        text.textContent = t.behind && unshared ? `${theirs}, and you have ${unshared} of your own`
          : t.behind ? theirs : unshared ? `You have ${plural(unshared, 'change')} your team cannot see yet` : 'You and your team have the same version';
        if (unshared && !t.behind && actions.share?.ok) whys.push('Open a pull request to show them.');
      }
      if (t.behind && !t.work_branch) strip.dataset.tone = 'blue';
      if (t.incoming?.length && !pr?.merged) {
        const rest = Math.max(t.behind || 0, t.incoming.length) - 5;
        $('#team-incoming').replaceChildren(...t.incoming.slice(0, 5).map((c) => {
          const item = el('li');
          item.append(el('b', '', c.author), ` ${c.subject}`, el('span', 'team-when', c.when ? ` \u00b7 ${ago(c.when)}` : ''));
          return item;
        }), ...(rest > 0 ? [el('li', 'team-when', `and ${rest} more`)] : []));
        $('#team-incoming').hidden = false;
      }
      if (t.fetch_error) {
        whys.push(`Could not reach GitHub, so this may be out of date. Your files are safe. ${t.fetch_error}`);
        strip.dataset.tone = 'amber';
      }
      if (t.conflicts?.length) strip.dataset.tone = clash ? 'amber' : 'red';
      if (clash && actions.resolve?.ok) {
        teamButton('resolve', 'Let the agents combine them', 'merge', true);
        whys.push('The agents work on a copy and run the checks. Your folder then gets both parts together, and you see what they had to choose.');
      } else if (clash && blocked('resolve')) whys.push(blocked('resolve'));
      if (actions.pull?.ok) teamButton('pull', 'Get latest', 'download', true);
      if (actions.combine?.ok) {
        teamButton('combine', t.work_branch ? 'Bring it in' : 'Combine', 'merge', !actions.pull?.ok);
        whys.push(t.work_branch ? 'Teammates changed the shared version (main) since you started. Bring it in so your pull request stays up to date; the checks run again.'
          : 'You and the team both changed the module. Combine puts the two together and runs the checks.');
      }
      if (actions.share?.ok) teamButton('share', inPullRequest(t) ? 'Update the pull request' : 'Open a pull request', 'up', !actions.pull?.ok && !actions.combine?.ok && !(clash && actions.resolve?.ok));
      if (t.behind && !t.diverged && !t.work_branch && blocked('pull')) whys.push(blocked('pull'));
      if (t.diverged && !clash && blocked('combine')) whys.push(blocked('combine'));
      if (unshared && !t.behind && blocked('share')) whys.push(blocked('share'));
      if (pr?.merged && !actions.pull?.ok && blocked('pull')) whys.push(blocked('pull'));
      if (!$('#team-actions').childElementCount && t.behind && t.changes?.length && blocked('share')) whys.push(blocked('share'));
    }
  }
  if (whys.some((why) => why.includes('\u201cThis computer\u201d'))) setUpButton();
  if (team.busy) whys.splice(0, whys.length, team.busy);
  $('#team-why').textContent = [...new Set(whys)].join(' ');
  strip.setAttribute('aria-busy', String(!!team.busy));
  renderTeamButton(t);
  renderTeamResult();
  renderBranches();
}

// What is up with the team, in the few words the top bar has room for; nothing when there is nothing to do.
function teamWord(t) {
  const pr = t.pull_request;
  const mine = shareable(t);
  if (team.busy) return team.busyWord || 'Checking GitHub\u2026';
  if (!t.linked) return t.actions?.publish?.ok ? '' : 'Sharing is not set up';
  if (t.git_installed === false) return 'Git is missing';
  if (t.repo === false) return 'Not on GitHub';
  if (pr?.merged) return 'Merged';
  if (t.in_progress) return 'Unfinished merge';
  if (t.mergeable === false && t.behind > 0 && t.ahead > 0) return 'Same lines changed';
  if (t.fetch_error) return 'GitHub not reached';
  if (t.work_branch && pr && !(t.behind && t.actions?.combine?.ok)) return pr.pushed === false ? 'Not sent yet' : mine ? `${plural(mine, 'change')} to share` : pr.created ? 'In review' : 'One step left';
  if (t.behind) return `${t.behind} new from the team`;
  return mine ? `${plural(mine, 'change')} to share` : '';
}

// The button opens the panel. The one thing to do now stands beside it, not in the panel, so it is there once and in reach.
function renderTeamButton(t) {
  const word = teamWord(t);
  const alone = !t.linked && !word; // only on this computer: the one button says it all
  $('#team-word').textContent = word || 'Team';
  $('#team-button').hidden = alone;
  $('#team').dataset.quiet = String(!word);
  const link = !t.pull_request?.created && $('#team-text .team-link');
  const main = $(alone ? '#team-actions button' : '#team-actions .primary') || link || null;
  if (main && main === link) main.className = 'primary small';
  $('#team-quick').replaceChildren(...(main ? [main] : []));
}

function showTeamPanel(open) {
  const panel = $('#team-panel');
  if (panel.hidden === !open) return;
  panel.hidden = !open;
  $('#team-button').setAttribute('aria-expanded', String(open));
  if (open) panel.focus({ preventScroll: true });
}

// What a combination did, or which checks the team's version fails, kept until it is read: a toast would be gone too soon.
function renderTeamResult() {
  const box = $('#team-result');
  const result = team.result;
  box.hidden = !result;
  if (!result) return;
  box.dataset.tone = result.failed ? 'red' : result.title ? '' : 'green';
  $('#team-result-title').textContent = result.title ? result.title : result.failed ? 'The agents could not combine them' : 'Both versions are combined';
  $('#team-result-text').textContent = result.message || '';
  const choices = result.choices || [];
  $('#team-result-choices-label').hidden = !choices.length;
  $('#team-result-choices').hidden = !choices.length;
  $('#team-result-choices').replaceChildren(...choices.map((choice) => el('li', '', choice)));
  const output = result.checks && !result.checks.passed ? result.checks.output || '' : '';
  $('#team-result-more').hidden = !output;
  $('#team-result-output').textContent = output.slice(-4000);
  $('#team-result-next').textContent = result.failed ? ''
    : team.state?.work_branch && team.state?.pull_request ? 'Try the module in the Module tab before you update the pull request.'
    : 'Try the module in the Module tab before you share it.';
  // The backend's message already says to try the module before sharing; the line is for a message that does not.
  $('#team-result-next').hidden = !!result.failed || !!result.title || /try the module/i.test(result.message || '');
  // One button: with failing checks it opens the module with the change request written, for the person to read and send.
  const next = $('#team-result-try');
  next.hidden = !!result.failed;
  next.textContent = result.request ? 'Ask the Builder to fix it' : 'Try the module';
  next.onclick = result.request ? () => askForRepair(result.request) : null;
}

function askForRepair(request) {
  const typed = $('#prompt').value.trim();
  // A change is asked for in the chat of a finished build, or in a new one; the run that is open stays in the list.
  if (state.phase !== 'built' && !(state.phase === 'idle' && !state.runId)) resetConsole();
  $('#prompt').value = typed && !typed.includes(request) ? `${typed}\n\n${request}` : request;
  closeTeamResult();
  showTab('module');
  setChat(true);
  describeProblem();
}

// A result is read, not flashed: it opens the panel and takes the focus.
function showTeamResult() {
  showTeamPanel(true);
  $('#team-result-title').focus();
}

function closeTeamResult() {
  team.result = null;
  renderTeamResult();
  showTeamPanel(false);
}

// quiet: a background refresh hides the team button if the team endpoint is not there; a button press says why.
async function loadTeam(fetchRemote = false, quiet = true) {
  const project = state.project;
  // state.project is read when the console opens: a first build that just finished has files it does not count yet.
  if (!project || (!project.external && !project.files && !state.built)) {
    team.state = null;
    team.branches = null;
    renderTeam();
    return;
  }
  if (fetchRemote && team.state) {
    team.busy = 'Checking GitHub\u2026';
    team.busyWord = null;
    renderTeam();
  }
  try {
    const result = await api(`/api/v1/projects/${project.id}/team${fetchRemote ? '?fetch=1' : ''}`);
    if (state.project?.id === project.id) {
      team.state = result;
      syncReviewFromState(result);
    }
  } catch (error) {
    if (quiet) {
      console.error(error);
      team.state = null;
    } else notice(error.message, 'alert');
  } finally {
    team.busy = null;
  }
  renderTeam();
  if (team.state?.linked && team.state.repo !== false) loadBranches(project.id);
}

// Teammates' open work. The backend may add this last: without the endpoint the button stays hidden.
async function loadBranches(projectId) {
  try {
    const result = await api(`/api/v1/projects/${projectId}/team/branches`);
    if (state.project?.id !== projectId) return;
    team.branches = Array.isArray(result) ? result : result.items || result.branches || [];
  } catch {
    team.branches = null;
  }
  renderBranches();
}

function renderBranches() {
  const list = team.branches;
  const count = team.state?.linked && list ? list.length : 0;
  $('#team-mates').hidden = !count;
  $('#team-count').hidden = !count;
  $('#team-count').textContent = count;
  $('#team-count').title = `${plural(count, 'pull request')} from teammates to try`;
  if (!count) return;
  const web = githubWeb(team.state?.remote_url);
  const base = team.state?.default_branch || 'main';
  $('#team-mates-list').replaceChildren(...list.map((b) => {
    const item = el('li', 'mate');
    const words = el('div', 'mate-text');
    words.append(el('b', '', b.author || 'A teammate'), ` ${b.subject || b.branch}`);
    const files = Array.isArray(b.files) ? b.files.length : b.files;
    if (Array.isArray(b.files)) words.title = b.files.join('\n');
    const facts = [files !== undefined ? plural(files, 'file') : '', b.when ? ago(b.when) : '', b.mergeable === false ? 'needs the newest main brought in' : ''].filter(Boolean);
    words.append(el('span', 'mate-facts', facts.join(' \u00b7 ')));
    const buttons = el('div', 'mate-actions');
    const reviewing = team.review?.branch === b.branch;
    const tryIt = el('button', 'ghost small', reviewing ? 'Trying it' : 'Try it');
    tryIt.type = 'button';
    tryIt.disabled = reviewing || !!team.busy;
    tryIt.addEventListener('click', () => startReview(b));
    buttons.append(tryIt);
    if (web) buttons.append(teamLink(`${web}/compare/${encodeURIComponent(base)}...${encodeURIComponent(b.branch)}`, 'Open on GitHub'));
    item.append(words, buttons);
    return item;
  }));
}

const TEAM_BUSY = { pull: 'Getting the newest version from GitHub and running its checks\u2026', combine: 'Bringing the team\u2019s changes in and running the checks\u2026',
  resolve: 'The agents are combining both versions in a copy and running the checks. This can take a few minutes; your folder stays as it is until they finish. Do not edit the module meanwhile.' };
const TEAM_BUSY_WORD = { pull: 'Getting the latest\u2026', combine: 'Combining\u2026', resolve: 'The agents combine\u2026' };
const TEAM_DONE = { pull: 'You have the newest version', combine: 'The team\u2019s changes are in. The checks passed.', resolve: 'The agents combined both versions.' };

async function runTeamAction(action) {
  if (action === 'share' || action === 'publish') {
    showTeamPanel(false);
    return action === 'share' ? openShare() : openPublish();
  }
  team.busy = TEAM_BUSY[action];
  team.busyWord = TEAM_BUSY_WORD[action];
  team.result = null;
  renderTeam();
  try {
    const result = await api(`/api/v1/projects/${state.projectId}/team/${action}`, { method: 'POST' });
    team.busy = null;
    if (action === 'resolve') team.result = { ...result.done, message: result.done?.message || TEAM_DONE.resolve };
    else if (result.done?.failing?.length || result.done?.request) {
      const got = action === 'pull' ? 'You have the newest version' : 'Both versions are combined';
      team.result = { ...result.done, title: !result.done.failing?.length ? `${got}. One thing needs a look` : result.done.request ? `${got}, and some checks fail` : `${got}. Something is missing on this computer` };
    }
    else notice(result.done?.message || TEAM_DONE[action]);
    afterTeamChange(result);
    if (team.result) showTeamResult();
  } catch (error) {
    team.busy = null;
    if (action === 'resolve' && error.status === 409) {
      // The message says nothing was changed and how to do it by hand; it stays until it is read.
      team.result = { failed: true, message: error.message, checks: error.data?.checks };
      renderTeam();
      showTeamResult();
      return;
    }
    renderTeam();
    $('#team-why').textContent = `${error.message}${refused(error, ' Nothing in your folder was changed.')}`;
    $('#team').dataset.tone = 'red';
    showTeamPanel(true);
  }
}

// The module folder changed: show the new team state, reload the live module and the file list.
function afterTeamChange(result) {
  if (result?.actions) {
    team.state = result;
    renderTeam();
    if (team.state.linked) loadBranches(state.projectId);
  } else loadTeam(false);
  scheduleRefresh(true);
  if (state.tab === 'files') loadFiles();
}

/* Open a pull request (or update it): title and text written from the runs, the files to include. */
function syncShareCount() {
  const boxes = [...document.querySelectorAll('#share-list input:not(:disabled)')];
  const picked = boxes.filter((box) => box.checked).length;
  const updating = inPullRequest(team.state);
  const direct = $('#share-direct').checked;
  $('#share-count').textContent = boxes.length ? `${picked} of ${plural(boxes.length, 'file')} selected` : '';
  $('#share-all').textContent = picked === boxes.length ? 'Select none' : 'Select all';
  $('#share-all').hidden = !boxes.length;
  $('#share-submit').textContent = direct ? 'Send to main' : updating ? 'Update the pull request' : 'Open the pull request';
  $('#share-submit').disabled = !picked && !team.state?.ahead;
}

function listShared(t, suggested) {
  const changes = t.changes || [];
  $('#share-list').replaceChildren(...changes.map((change) => {
    const item = el('li', change.blocked ? 'is-blocked' : '');
    const row = el('label', 'share-row');
    const box = el('input');
    Object.assign(box, { type: 'checkbox', value: change.path, disabled: !!change.blocked,
      checked: !change.blocked && (!suggested || suggested.has(change.path)) });
    row.append(box, el('span', 'share-path', change.path), el('span', `share-status ${change.status}`, CHANGE_WORD[change.status] || change.status));
    item.append(row);
    if (change.blocked) item.append(el('span', 'share-blocked', `Left out: ${change.blocked}`));
    return item;
  }));
  const saved = t.unpushed ?? t.ahead ?? 0;
  if (!changes.length && saved) $('#share-list').append(el('li', 'muted', `${plural(saved, 'saved change')} ready to send.`));
}

async function openShare() {
  await loadTeam(false); // what is shown may be older than the folder: a send that stopped halfway left a commit
  const t = team.state || {};
  const updating = inPullRequest(t);
  $('#share-compose').hidden = false;
  $('#share-done').hidden = true;
  $('#share-title').textContent = updating ? 'Update the pull request' : 'Open a pull request';
  $('#share-lead').textContent = updating
    ? 'Your newer changes are added to the same pull request, so teammates review the latest version.'
    : 'Your changes go to GitHub as a proposal your teammates can try and review. The team\u2019s shared version does not change until someone merges it.';
  $('#share-other').hidden = !!t.work_branch; // straight to main only from main
  $('#share-direct').checked = false;
  $('#share-error').textContent = '';
  let draft = {};
  try { draft = await api(`/api/v1/projects/${state.projectId}/team/share-draft`); } catch { /* no draft: the fields start empty */ }
  team.draft = draft;
  $('#share-pr-title').value = draft.title || draft.message || '';
  $('#share-description').value = draft.description || '';
  listShared(t, draft.paths ? new Set(draft.paths) : null);
  syncShareCount();
  $('#share-dialog').showModal();
  $('#share-pr-title').focus();
}

async function submitShare(event, anyway = false) {
  event?.preventDefault();
  const title = $('#share-pr-title').value.trim();
  const description = $('#share-description').value.trim();
  const paths = [...document.querySelectorAll('#share-list input:checked')].map((box) => box.value);
  const direct = $('#share-direct').checked;
  if (!title) {
    $('#share-error').textContent = 'Give it a title: one line your teammates read first.';
    $('#share-pr-title').focus();
    return;
  }
  $('#share-submit').disabled = true;
  $('#share-submit').textContent = 'Running the checks and sending\u2026';
  $('#share-error').textContent = '';
  try {
    const result = await api(`/api/v1/projects/${state.projectId}/team/share`, { method: 'POST',
      body: JSON.stringify({ message: title, title, description, paths, mode: direct ? 'direct' : 'pull_request', share_anyway: anyway }) });
    const pr = result.pull_request || (result.actions ? result.pull_request : null);
    $('#share-compose').hidden = true;
    $('#share-done').hidden = false;
    const link = $('#share-done-link');
    if (direct || !pr?.url) {
      $('#share-done-title').textContent = direct ? 'Sent to main' : 'Sent to GitHub';
      $('#share-done-text').textContent = result.done?.message || pr?.message || 'Your teammates get it with Get latest.';
      link.hidden = true;
    } else {
      link.hidden = false;
      link.href = pr.url;
      $('#share-done-title').textContent = pr.created ? 'Your pull request is open' : 'One step left on GitHub';
      // The backend's message already says where the changes are; the UI adds only the one next step.
      const next = pr.created
        ? 'Teammates can try it from Team at the top right, review it and merge it on GitHub.'
        : 'Press \u201cCreate pull request\u201d there and it is open for review.';
      $('#share-done-text').textContent = result.done?.message ? `${result.done.message} ${next}`
        : pr.created ? next : `GitHub opens with the title and text filled in. ${next}`;
      link.lastChild.textContent = pr.created ? 'View it on GitHub' : 'Finish it on GitHub';
    }
    $('#share-done-title').focus();
    afterTeamChange(result.actions ? result : null);
  } catch (error) {
    if (error.code === 'open_points' && !anyway) { // what the last build left unfinished: named here, and in the pull request
      const open = (error.data.open || []).map((point) => `\u2022 ${[point.test, point.says].filter(Boolean).join(': ')}`);
      const where = direct ? 'The saved change' : 'The pull request';
      if (confirm(`The last build left this open:\n\n${open.join('\n')}\n\nShare it anyway? ${where} will list it for your teammates.`)) return submitShare(null, true);
    }
    $('#share-error').textContent = `${error.message}${refused(error, ' Nothing was sent; your files are as they were.')}`;
    if (error.data?.saved || error.code === 'nothing_to_share') { // the list on screen is older than the folder
      await loadTeam(false);
      listShared(team.state || {}, null);
    }
    syncShareCount();
  }
}

/* Try a teammate's pull request: its checks and its preview, in a separate folder; one's own folder is untouched. */
async function startReview(branch) {
  team.busy = `Getting ${branch.author || 'the teammate'}\u2019s version and running its checks\u2026`;
  team.busyWord = 'Getting their version\u2026';
  renderTeam();
  try {
    const result = await api(`/api/v1/projects/${state.projectId}/team/review`, { method: 'POST', body: JSON.stringify({ branch: branch.branch }) });
    team.review = { ...result, branch: branch.branch, author: branch.author, subject: branch.subject };
    renderReview();
    showTeamPanel(false);
    showTab('module');
    ensurePreview(true);
  } catch (error) {
    notice(error.message, 'alert');
  } finally {
    team.busy = null;
    renderTeam();
  }
}

// A review survives a reload: the state names it; one that ended elsewhere goes away here too.
function syncReviewFromState(t) {
  if (t.review && team.review?.branch !== t.review.branch) {
    const known = team.branches?.find((b) => b.branch === t.review.branch);
    team.review = { ...t.review, author: known?.author, subject: known?.subject };
    renderReview();
    if (state.tab === 'module') ensurePreview(true);
  } else if (!t.review && team.review) {
    team.review = null;
    renderReview();
  }
}

function renderReview() {
  const r = team.review;
  $('#review-bar').hidden = !r;
  document.body.classList.toggle('reviewing', !!r);
  if (!r) return;
  $('#review-title').textContent = `You are trying ${r.author || 'a teammate'}\u2019s version: ${r.subject || r.branch}`;
  const checks = r.checks;
  const verdict = checks ? (checks.passed ? 'Its checks passed.' : 'Its checks failed; the output is below.') : '';
  $('#review-detail').textContent = `${verdict} The Module tab shows their version; Files and Checks still show your own folder, which is untouched. Review and merge it on GitHub.`.trim();
  $('#review-more').hidden = !checks?.output;
  $('#review-output').textContent = checks?.output || '';
}

function endReviewQuietly() {
  const projectId = state.projectId;
  if (projectId) fetch(`/api/v1/projects/${projectId}/team/review`, { method: 'DELETE' }).catch(() => {});
  team.review = null;
  renderReview();
}

async function closeReview() {
  try { await api(`/api/v1/projects/${state.projectId}/team/review`, { method: 'DELETE' }); } catch (error) { console.error(error); }
  team.review = null;
  renderReview();
  renderBranches();
  ensurePreview(true);
}

function openPublish() {
  $('#publish-error').textContent = '';
  // The example link uses this module's name, so it reads as the repo to make.
  const slug = (state.project?.name || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  $('#publish-url').placeholder = `https://github.com/your-team/${slug || 'gas-laws'}`;
  $('#publish-dialog').showModal();
  $('#publish-url').focus();
}

async function submitPublish(event) {
  event.preventDefault();
  const url = $('#publish-url').value.trim();
  if (!url) {
    $('#publish-error').textContent = 'Paste the link of the empty repo first.';
    return;
  }
  $('#publish-submit').disabled = true;
  $('#publish-submit').textContent = 'Sharing\u2026';
  $('#publish-error').textContent = '';
  try {
    const result = await api(`/api/v1/projects/${state.projectId}/team/publish`, { method: 'POST', body: JSON.stringify({ remote_url: url }) });
    $('#publish-dialog').close();
    $('#publish-url').value = '';
    state.project = await api(`/api/v1/projects/${state.projectId}`);
    notice(result.done?.message || 'Shared. Teammates can now open it with Open from GitHub.');
    afterTeamChange(result);
  } catch (error) {
    $('#publish-error').textContent = `${error.message}${refused(error, ' Your module is unchanged and still here.')}`;
  } finally {
    $('#publish-submit').disabled = false;
    $('#publish-submit').textContent = 'Share';
  }
}

/* New module: walk the folders of this computer. A folder opens on a click; a module is chosen by a click. */
async function browseFolders(path = '') {
  const list = $('#folder-list');
  const turn = team.browsing = Symbol('browse');
  list.setAttribute('aria-busy', 'true');
  try {
    const here = await api(`/api/v1/folders?path=${encodeURIComponent(path)}`);
    if (team.browsing !== turn) return; // a later click already asked for another folder
    team.here = here;
    $('#folder-places').replaceChildren(...here.places.map((place) => {
      const button = el('button', 'browser-place', place.name);
      Object.assign(button, { type: 'button', title: place.path });
      button.setAttribute('aria-pressed', String(place.path === here.path));
      button.addEventListener('click', () => browseFolders(place.path));
      return button;
    }));
    $('#folder-up').disabled = !here.parent;
    $('#folder-here').replaceChildren(el('b', '', here.name), el('span', 'folder-path', here.path));
    list.replaceChildren(...here.items.map(folderRow));
    if (here.more) list.append(el('p', 'field-note', `${here.more} more folders are not shown. Type the path below if yours is one of them.`));
    if (!here.items.length) list.append(el('p', 'field-note', here.empty ? 'This folder is empty.' : 'No folders inside this one.'));
    list.scrollTop = 0;
    chooseFolder(here);
  } catch (error) {
    if (team.browsing !== turn) return;
    $('#folder-hint').textContent = `${error.message.charAt(0).toUpperCase()}${error.message.slice(1)}.`;
    $('#folder-hint').classList.add('warn');
    if (!team.here) list.replaceChildren(el('p', 'field-note', 'Type the path of the folder below.'));
  } finally {
    if (team.browsing === turn) list.removeAttribute('aria-busy');
  }
}

function folderRow(item) {
  const row = el('button', 'browser-row');
  row.type = 'button';
  row.dataset.path = item.path;
  row.append(icon(item.module ? 'flask' : 'folder'), el('span', 'browser-name', item.name));
  if (item.module) {
    row.classList.add('is-module');
    row.setAttribute('aria-pressed', 'false');
    row.append(el('span', `brief-tag ${item.linked_project_id ? 'green' : 'blue'}`, item.linked_project_id ? 'Already open here' : 'Module'));
    row.addEventListener('click', () => chooseFolder({ ...item, entry: true }));
  } else {
    const arrow = icon('chevron');
    arrow.classList.add('browser-into');
    row.append(arrow);
    row.addEventListener('click', () => browseFolders(item.path));
  }
  return row;
}

function chooseFolder(item) {
  team.picked = item;
  $('#folder-path').value = item.path;
  document.querySelectorAll('.browser-row.is-module').forEach((row) => row.setAttribute('aria-pressed', String(row.dataset.path === item.path)));
  const hint = $('#folder-hint');
  hint.classList.toggle('warn', !!(item.entry && item.blocked));
  if (item.linked_project_id) hint.textContent = 'This module is already in your list. Open takes you to it.';
  else if (item.entry && item.blocked) hint.textContent = `This folder cannot be used: ${item.blocked}.`;
  else if (item.entry) hint.textContent = `${item.name} is ready to open.`;
  else if (item.blocked) hint.textContent = 'Click a folder to look inside, until you see your module.';
  else if (item.empty) hint.textContent = 'An empty folder: open it to have the agents build a new module here.';
  else hint.textContent = 'No module right here. Click a folder to look inside, or open this one as it is.';
  $('#project-submit').disabled = !!item.blocked && !item.linked_project_id;
}

function pickedFolder() {
  return team.picked && team.picked.path === $('#folder-path').value.trim() ? team.picked : null;
}

/* Saving a file that changed underneath (a teammate's update, an agent): keep what was typed. */
function showConflict(message, mine) {
  editor.mine = mine;
  $('#editor-conflict-text').textContent = `${message || 'This file changed since you opened it.'} What you typed is kept.`;
  $('#conflict-reload').hidden = false;
  $('#conflict-restore').hidden = true;
  $('#conflict-copy').hidden = true;
  $('#editor-conflict').hidden = false;
  setStatus('Not saved', 'warn');
}

function hideConflict() {
  $('#editor-conflict').hidden = true;
  editor.mine = null;
}

async function loadNewVersion() {
  try {
    const response = await fetch(`/api/v1/projects/${state.projectId}/files/${editor.path}`);
    if (!response.ok) throw new Error('Could not read the new version.');
    const text = await response.text();
    editor.original = text;
    editor.hash = response.headers.get('X-File-Hash');
    $('#file-editor').value = text;
    $('#editor-conflict-text').textContent = 'Showing the new version. Put your text back to save over it, or copy the part you need.';
    $('#conflict-reload').hidden = true;
    $('#conflict-restore').hidden = false;
    $('#conflict-copy').hidden = !navigator.clipboard;
    setStatus('');
    syncEditor();
    $('#conflict-restore').focus();
  } catch (error) {
    $('#editor-conflict-text').textContent = error.message;
  }
}

function restoreMine() {
  $('#file-editor').value = editor.mine ?? $('#file-editor').value;
  hideConflict();
  syncEditor();
  setStatus('Your text is back. Saving replaces the new version.', 'warn');
  $('#file-editor').focus();
}

/* The platform was closed during a run, or the module changed since the plan: the server's words. */
function setRunNotice(message) {
  $('#run-notice').hidden = !message;
  $('#run-notice-text').textContent = message || '';
}

// The plan is older than the module (a teammate's update came in): say so at the approve button. Approving stays allowed.
function setStale(stale) {
  const files = stale?.files || [];
  $('#plan-stale').hidden = !stale;
  $('#plan-stale-text').textContent = stale ? stale.message || 'The module changed after this plan was made.' : '';
  $('#plan-stale-files').replaceChildren(...files.slice(0, 8).map((f) => el('li', '', f)));
  if (files.length > 8) $('#plan-stale-files').append(el('li', 'muted', `and ${files.length - 8} more`));
}

// The plan's criteria, each in a box the person can correct; approving saves what they changed first (saveCriteria).
async function loadCriteria() {
  const runId = state.runId;
  $('#plan-criteria').hidden = true;
  $('#plan-criteria-list').replaceChildren();
  let criteria = [];
  try { criteria = (await api(`/api/v1/runs/${runId}/artifacts`)).task_spec?.acceptance_criteria || []; } catch (error) { console.error(error); }
  if (runId !== state.runId || state.phase !== 'plan') return;
  $('#plan-criteria').hidden = !criteria.length;
  $('#plan-criteria-list').replaceChildren(...criteria.map((criterion) => {
    const row = el('div', 'gate-note');
    const label = el('label', '', `${criterion.id}${criterion.source === 'planner' ? ' (suggested by the agents)' : ''}`);
    const text = el('textarea');
    label.htmlFor = text.id = `criterion-${criterion.id}`;
    text.dataset.criterion = criterion.id;
    text.maxLength = 1000;
    text.value = text.defaultValue = criterion.statement;
    row.append(label, text);
    return row;
  }));
}

async function saveCriteria() {
  for (const text of document.querySelectorAll('#plan-criteria-list textarea')) {
    if (text.value.trim() === text.defaultValue.trim()) continue;
    await api(`/api/v1/runs/${state.runId}/criteria`, { method: 'POST', body: JSON.stringify({ criterion_id: text.dataset.criterion, statement: text.value }) });
    text.defaultValue = text.value;
  }
}

/* ---------- actions ---------- */
function emptyState() {
  const node = $('#empty-template').content.cloneNode(true);
  const plain = () => {
    node.querySelector('.empty').classList.remove('guide');
    node.querySelectorAll('.guide-label, .guide-points, .starters').forEach((part) => part.remove());
  };
  if (state.project?.has_module && !state.project?.versions) {
    node.querySelector('h2').textContent = `Change ${state.project.name}`;
    plain();
    // A linked folder is the team's: edits land there and go to the team with a pull request, not a .zip.
    node.querySelector('p').textContent = 'Change this module: the Builder edits the files directly and the tests run. New feature: the agents research and plan it first. '
      + (state.project.external
        ? 'Edits happen in this module\'s folder on your computer; your team sees them once you open a pull request.'
        : 'Edits happen in the platform\'s copy; Download .zip under Modules takes them home.');
  } else if (state.project?.versions > 0) {
    plain();
    node.querySelector('h2').textContent = 'Describe a feature to add';
    node.querySelector('p').textContent = 'The agents research and plan the feature first, exactly like the first build, using the module that already exists in this project.';
  }
  return node;
}

function syncUrl() {
  const report = state.runId ? `/api/v1/runs/${state.runId}/problem-report` : null;
  $('#run-report-line').hidden = !report;
  $('#failure-report').closest('.report-line').hidden = !report;
  if (report) {
    $('#run-report').href = report;
    $('#failure-report').href = report;
  }
  const params = new URLSearchParams();
  if (state.projectId) params.set('project', state.projectId);
  if (state.runId) params.set('run', state.runId);
  if (state.projectId) remember('last', { project: state.projectId, run: state.runId });
  history.replaceState(null, '', params.size ? `?${params}` : location.pathname);
}

function resetConsole() {
  state.source?.close();
  state.approved = false;
  state.built = false;
  Object.assign(state, { runId: null, cursor: 0, asked: '', runKind: null, shown: new Set(), queue: Promise.resolve(), pendingMessages: new Map(), replayUntil: 0,
    brief: null, briefs: {}, briefBusy: null, briefConfirmed: null, briefRound: null, plan: null });
  renderBrief();
  setRunNotice('');
  setStale(null);
  $('#messages').replaceChildren(emptyState());
  $('#prompt').value = '';
  buildGraph();
  renderStages('');
  setPhase('idle');
  populateRuns();
  syncUrl();
  showTab(state.project?.versions ? 'module' : 'agents');
  scheduleChecks();
}

// "New feature" in the message box, and "Plan it again": a blank console whose next message is planned first.
function newFeature(goal = '') {
  resetConsole();
  document.querySelector('input[name=mode][value=feature]').checked = true;
  $('#prompt').value = goal;
  $('#prompt').focus();
}

/* ---------- home and projects ---------- */
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

const COLUMN_LABEL = { planning: 'Planning', needs_you: 'Needs you', building: 'Building', ready: 'Ready', failed: 'Failed' };
// A run's state in a list: the tone of its dot, and the word for it.
const RUN_STATE = {
  ready_for_review: ['ok', 'Built'],
  needs_review: ['warn', 'Tests failed'],
  failed: ['bad', 'Failed'],
  awaiting_user: ['wait', 'Needs you'],
  active: ['live', 'Working'],
  cancelled: ['', 'Cancelled'],
};
// A plan to approve is stored as ready for review: it waits, it is not built.
const runState = (run) => RUN_STATE[run.needs_you ? 'awaiting_user' : run.status] || ['', run.status];
const shortAgo = (iso) => ago(iso).replace(/ ago$/, '').replace('just now', 'now');

function stateDot(tone, word) {
  const dot = el('span', `state-dot ${tone}`);
  dot.append(el('span', 'visually-hidden', `${word}: `));
  return dot;
}

/* The library remembers, on this computer only, what was open last and which modules are folded in the column. */
function remembered(key, fallback) {
  try { return JSON.parse(localStorage.getItem(`foundry.${key}`)) ?? fallback; } catch { return fallback; }
}
function remember(key, value) {
  try { localStorage.setItem(`foundry.${key}`, JSON.stringify(value)); } catch { /* private window: nothing is kept */ }
}

function sideRun(project, run, current) {
  const li = el('li');
  const button = el('button', 'side-row');
  const [tone, word] = runState(run);
  button.type = 'button';
  button.title = `${word}: ${run.goal.slice(0, 300)}`;
  if (current) button.setAttribute('aria-current', 'true');
  button.append(stateDot(tone, word), el('span', 'side-name', run.name), el('span', 'side-when', shortAgo(run.updated_at)));
  button.addEventListener('click', () => openProject(project.id, run.id));
  li.append(button);
  return li;
}

const SIDE_RUNS = 6;

// One module in the left column: its name as a quiet heading that folds, its features under it.
function sideGroup(project, last) {
  const group = el('section', 'side-group');
  const list = el('ul', 'side-list');
  const head = el('button', 'side-row side-head');
  const runs = project.runs || [];
  const fold = (closed) => {
    head.setAttribute('aria-expanded', String(!closed));
    list.hidden = closed;
  };
  list.id = `side-${project.id}`;
  head.type = 'button';
  head.setAttribute('aria-controls', list.id);
  head.append(el('span', 'side-name', project.name), icon('down'));
  head.addEventListener('click', () => {
    const closed = head.getAttribute('aria-expanded') === 'true';
    const others = remembered('folded', []).filter((id) => id !== project.id);
    remember('folded', closed ? [...others, project.id] : others);
    fold(closed);
  });
  fold(remembered('folded', []).includes(project.id));
  const currentRun = last.project === project.id ? (runs.find((run) => run.id === last.run) || runs[0])?.id : null;
  const rows = runs.map((run) => sideRun(project, run, run.id === currentRun));
  const older = rows.slice(SIDE_RUNS);
  older.forEach((row) => { row.hidden = !row.querySelector('[aria-current]'); });
  list.append(...rows);
  const hiddenRows = older.filter((row) => row.hidden);
  if (hiddenRows.length) {
    const li = el('li');
    const more = el('button', 'side-row side-more', `Show ${hiddenRows.length} older`);
    more.type = 'button';
    more.addEventListener('click', () => {
      hiddenRows.forEach((row) => { row.hidden = false; });
      hiddenRows[0].querySelector('button').focus();
      li.remove();
    });
    li.append(more);
    list.append(li);
  }
  if (!runs.length) {
    const li = el('li');
    const open = el('button', 'side-row');
    open.type = 'button';
    open.append(stateDot('', 'No runs'), el('span', 'side-name', project.has_module ? 'Uploaded, no features yet' : 'Not built yet'));
    open.addEventListener('click', () => openProject(project.id));
    li.append(open);
    list.append(li);
  }
  group.append(head, list);
  return group;
}

// The left column: what needs the developer first, then every module with its features.
function renderSide(items, last) {
  $('.side-needs').hidden = !items.length; // nothing can need you in an empty library
  const needs = items.filter((p) => p.column === 'needs_you' || p.column === 'failed')
    .sort((a, b) => Number(b.column === 'needs_you') - Number(a.column === 'needs_you'));
  $('#needs-count').textContent = needs.length;
  $('#needs-count').classList.toggle('alert', needs.length > 0);
  $('#needs-list').replaceChildren(...needs.map((project) => {
    const li = el('li');
    const button = el('button', 'side-row side-need');
    const text = el('span', 'side-name');
    button.type = 'button';
    text.append(project.name, el('small', '', project.reason));
    button.title = project.reason;
    button.append(stateDot(project.column === 'needs_you' ? 'wait' : 'bad', COLUMN_LABEL[project.column]), text);
    button.addEventListener('click', () => openProject(project.id, project.runs?.[0]?.id));
    li.append(button);
    return li;
  }));
  $('#side-groups').replaceChildren(...items.map((project) => sideGroup(project, last)));
}

const ROW_RUNS = 4;

// One module in the list: a quiet row that opens in place.
function libraryRow(project, open) {
  const item = el('article', 'shelf-item');
  const heading = el('h2');
  const head = el('button', 'shelf-head');
  const body = el('div', 'shelf-body');
  const runs = project.runs || [];
  const name = project.title || project.name;

  body.id = `module-${project.id}`;
  head.type = 'button';
  head.setAttribute('aria-controls', body.id);
  const text = el('span', 'shelf-text');
  text.append(el('span', 'shelf-title', name));
  if (name !== project.name) text.append(el('span', 'shelf-project', project.name));
  const facts = [project.versions ? `v${project.versions}` : project.has_module ? 'uploaded' : 'not built', project.last_activity && ago(project.last_activity)];
  const points = project.open_points || 0; // it opens, and something in it is not right yet: not the same green word as a module that passed
  head.append(text, el('span', `pill ${points ? 'needs_you' : project.column}`, points ? `Ready, ${points} to look at` : COLUMN_LABEL[project.column] || 'Planning'),
    el('span', 'shelf-facts', facts.filter(Boolean).join(', ')), icon('down'));
  heading.append(head);

  const about = el('div', 'shelf-about');
  about.append(el('p', 'shelf-goal', project.learning_objective || project.summary || 'Open the module and describe what it should teach.'));
  if (['needs_you', 'failed'].includes(project.column)) about.append(el('p', `shelf-reason ${project.column}`, project.reason));
  if (runs.length) {
    const list = el('ul', 'shelf-runs');
    list.append(...runs.slice(0, ROW_RUNS).map((run) => {
      const li = el('li');
      const button = el('button', 'shelf-run');
      const [tone, word] = runState(run);
      button.type = 'button';
      button.title = run.goal.slice(0, 300);
      const dot = el('span', `state-dot ${tone}`);
      button.append(dot, el('span', 'side-name', run.name), el('span', 'shelf-when', `${word}, ${shortAgo(run.updated_at)}`));
      button.addEventListener('click', () => openProject(project.id, run.id));
      li.append(button);
      return li;
    }));
    if (runs.length > ROW_RUNS) list.append(el('li', 'shelf-older', `and ${runs.length - ROW_RUNS} older`));
    about.append(list);
  }
  const actions = el('div', 'shelf-actions');
  const link = el('a', 'primary', 'Open module');
  link.href = `?project=${encodeURIComponent(project.id)}`;
  link.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return; // keep "open in new tab"
    event.preventDefault();
    openProject(project.id);
  });
  actions.append(link);
  if (project.files) {
    const download = el('a', 'bar-btn', 'Download .zip');
    download.href = `/api/v1/projects/${project.id}/download`;
    download.setAttribute('download', `${project.download_name || 'module'}.zip`);
    actions.append(download);
  }
  const remove = el('button', 'bar-btn danger', 'Delete');
  remove.type = 'button';
  remove.setAttribute('aria-label', `Delete ${name}`);
  remove.addEventListener('click', () => askDelete(project.id));
  actions.append(remove);
  about.append(actions);
  body.append(about);

  item.append(heading, body);
  const show = (on) => {
    head.setAttribute('aria-expanded', String(on));
    body.hidden = !on;
  };
  show(open);
  head.addEventListener('click', () => {
    const on = head.getAttribute('aria-expanded') !== 'true';
    // One module open at a time, so the list stays short enough to scan.
    document.querySelectorAll('.shelf-head[aria-expanded="true"]').forEach((other) => { if (other !== head) other.click(); });
    show(on);
  });
  return item;
}

function renderLab(items, spend) {
  const library = $('#module-library');
  let last = remembered('last', {});
  if (!items.some((p) => p.id === last.project)) last = { project: items[0]?.id };
  library.replaceChildren(...items.map((project) => libraryRow(project, project.id === last.project)));
  if (!items.length) library.append(el('p', 'library-empty', 'No modules yet. Use New module to create one with the agents, upload one you already have, or open one your team shares on GitHub.'));
  renderSide(items, last);
  const waiting = items.filter((p) => p.column === 'needs_you').length;
  const stats = $('#lab-stats');
  stats.replaceChildren();
  if (waiting) stats.append(el('span', 'alert', `${waiting} ${waiting > 1 ? 'need' : 'needs'} you`));
  $('#lab-budget').hidden = !spend;
  if (spend) {
    // Everything spent with the key: this platform's own runs, and test rounds written down in spend-elsewhere.json.
    const all = spend.all_usd ?? spend.total_usd;
    const share = Math.min(1, all / spend.budget_usd);
    $('#budget-fill').style.width = `${Math.max(share * 100, 1)}%`;
    $('#budget-text').textContent = `$${all.toFixed(2)} of $${spend.budget_usd.toFixed(0)}`;
    $('#lab-budget').title = [`This platform: $${spend.total_usd.toFixed(2)}`, ...(spend.elsewhere || []).map((item) => `${item.label}: $${item.usd.toFixed(2)}`)].join('\n');
    $('#budget-meter').setAttribute('aria-label', `API spend ${all.toFixed(2)} of ${spend.budget_usd} dollars`);
    state.moduleBudget = spend.module_budget_usd;
  }
}

function setCrumb(name) {
  $('#crumb').textContent = name || '';
  $('#crumb').hidden = !name;
  $('#crumb-sep').hidden = !name;
  // On the library itself its heading says where you are; the trail appears inside a project.
  $('#crumb-home').hidden = !name;
}

/* ---------- delete a project ---------- */
// One confirmation for the library and the open project. It reads the project fresh,
// so the run count, the folder and "still working" are current; the server refuses while a run works.
let deleting = null;

async function askDelete(id) {
  let project;
  try {
    project = await api(`/api/v1/projects/${id}`);
  } catch (error) {
    notice(error.message, 'x');
    return;
  }
  deleting = project;
  const name = project.title || project.name;
  const runs = project.run_count || 0;
  const working = (project.runs || []).some((run) => run.status === 'active');
  $('#delete-title').textContent = `Delete “${name}”?`;
  let text;
  if (project.external) {
    text = runs
      ? `This removes the platform's records only: ${plural(runs, 'run')} and their history. Your folder stays where it is:`
      : 'This removes the project from the platform. Your folder stays where it is:';
  } else {
    const what = [project.files ? 'its module files' : '', runs ? plural(runs, 'run') : ''].filter(Boolean).join(' and ');
    text = `This permanently deletes ${what || 'the project'}. It cannot be undone.`;
  }
  $('#delete-text').textContent = text;
  $('#delete-path').hidden = !project.external;
  $('#delete-path').textContent = project.external ? project.module_dir : '';
  $('#delete-error').textContent = working ? 'A run in this project is still working. Wait for it to finish, then delete.' : '';
  $('#delete-confirm').disabled = working;
  $('#delete-confirm').textContent = 'Delete';
  $('#delete-dialog').showModal();
}

async function confirmDelete() {
  const project = deleting;
  if (!project) return;
  const button = $('#delete-confirm');
  button.disabled = true;
  button.textContent = 'Deleting…';
  try {
    await api(`/api/v1/projects/${project.id}`, { method: 'DELETE' });
    $('#delete-dialog').close();
    if (framedProject === project.id) frameFor(null);
    remember('folded', remembered('folded', []).filter((id) => id !== project.id));
    await showHome();
    notice(`Deleted ${project.title || project.name}`);
  } catch (error) {
    $('#delete-error').textContent = error.message;
    button.disabled = false;
    button.textContent = 'Delete';
  }
}

let noticeTimer = null;
function notice(text, iconName = 'check') {
  const box = $('#notice');
  box.replaceChildren(icon(iconName), el('span', '', text));
  box.classList.add('show');
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => box.classList.remove('show'), 4000);
}

async function showHome() {
  setFullView(false);
  state.source?.close();
  Object.assign(state, { projectId: null, project: null, runId: null });
  document.body.classList.add('at-home');
  $('#home').hidden = false;
  $('#console').hidden = true;
  $('#new-project').hidden = false;
  if (team.review) endReviewQuietly();
  team.state = null;
  renderTeam();
  setCrumb('');
  document.title = 'Modules · STEM VISUALIZATION';
  history.replaceState(null, '', location.pathname);
  const [{ items }, { spend }] = await Promise.all([api('/api/v1/projects'), api('/api/v1/spend').catch(() => ({ spend: null }))]);
  items.sort((a, b) => (b.last_activity || '').localeCompare(a.last_activity || ''));
  renderLab(items, spend);
}

function enterConsole(project) {
  state.projectId = project?.id ?? null;
  state.project = project ?? null;
  frameFor(state.projectId);
  document.body.classList.remove('at-home');
  $('#home').hidden = true;
  $('#console').hidden = false;
  setCrumb(project ? project.name : 'Developer console');
  document.title = `${project ? project.name : 'Developer console'} · STEM VISUALIZATION`;
  $('#new-project').hidden = true;
  if (team.review) endReviewQuietly();
  resetConsole();
  if (project?.folder_missing) setRunNotice(`The module folder is not where it was (${project.module_dir}). Nothing was deleted by the platform. Move it back, or open it where it is now with New module \u2192 Open a folder.`);
  team.state = null;
  loadTeam(!!project?.external);
}

const SKIP_UPLOAD = new Set(['__pycache__', 'venv', 'env', 'node_modules', 'dist', 'build']);
const upload = { files: [], zip: null };

function projectMode() {
  return document.querySelector('input[name="project-mode"]:checked').value;
}

const PROJECT_MODES = {
  create: { submit: 'Create', note: 'Also the folder name in the download.' },
  upload: { submit: 'Upload', note: 'Optional: the folder or .zip name is used when empty.' },
  github: { submit: 'Open', note: 'Optional: the repo name is used when empty.' },
  folder: { submit: 'Open', note: 'Optional: the folder name is used when empty.' },
};

function syncProjectForm() {
  const mode = projectMode();
  $('#upload-field').hidden = mode !== 'upload';
  $('#github-field').hidden = mode !== 'github';
  $('#folder-field').hidden = mode !== 'folder';
  $('#project-name').required = mode === 'create';
  $('#project-name-note').textContent = PROJECT_MODES[mode].note;
  $('#project-submit').textContent = PROJECT_MODES[mode].submit;
  $('#project-submit').disabled = false;
}

function keepForUpload(file) {
  // A folder pick includes .git, environments and caches; never send them.
  const parts = (file.webkitRelativePath || file.name).split('/');
  return !parts.some((part) => part.startsWith('.') || SKIP_UPLOAD.has(part));
}

function chooseUpload(files, zip) {
  Object.assign(upload, { files, zip });
  const megabytes = (bytes) => `${(bytes / 1048576).toFixed(1)} MB`;
  if (zip) {
    $('#upload-summary').textContent = `${zip.name} · ${megabytes(zip.size)}`;
  } else if (files.length) {
    const top = files[0].webkitRelativePath.split('/')[0];
    $('#upload-summary').textContent = `${top}/ · ${plural(files.length, 'file')} · ${megabytes(files.reduce((n, f) => n + f.size, 0))}`;
  } else {
    $('#upload-summary').textContent = 'Nothing chosen yet.';
  }
}

async function submitProject(event) {
  event.preventDefault();
  $('#project-error').textContent = '';
  const name = $('#project-name').value.trim();
  try {
    let project;
    const mode = projectMode();
    if (mode === 'github') {
      const url = $('#github-url').value.trim();
      if (!url) throw new Error('Paste the link to the repo first.');
      $('#project-submit').disabled = true;
      $('#project-submit').textContent = 'Getting a copy…';
      project = await api('/api/v1/projects/clone', { method: 'POST', body: JSON.stringify(name ? { url, name } : { url }) });
      $('#github-url').value = '';
    } else if (mode === 'folder') {
      const path = $('#folder-path').value.trim();
      if (!path) throw new Error('Choose a folder first.');
      const known = pickedFolder();
      $('#project-submit').disabled = true;
      project = known?.linked_project_id ? { id: known.linked_project_id }
        : await api('/api/v1/projects', { method: 'POST', body: JSON.stringify({ name, module_path: path }) });
      Object.assign(team, { here: null, picked: null });
    } else if (mode === 'upload') {
      if (!upload.zip && !upload.files.length) throw new Error('Choose a module folder or a .zip first.');
      const form = new FormData();
      form.append('name', name);
      if (upload.zip) form.append('files', upload.zip, upload.zip.name);
      else upload.files.forEach((file) => form.append('files', file, file.webkitRelativePath));
      $('#project-submit').disabled = true;
      $('#project-submit').textContent = 'Uploading…';
      const response = await fetch('/api/v1/projects/upload', { method: 'POST', body: form });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error?.message || (response.status === 413 ? 'The upload is larger than 50 MB.' : 'Upload failed.'));
      project = body;
    } else {
      project = await api('/api/v1/projects', { method: 'POST', body: JSON.stringify({ name }) });
    }
    $('#project-form').hidden = true;
    $('#project-name').value = '';
    chooseUpload([], null);
    openProject(project.id);
  } catch (error) {
    $('#project-error').textContent = error.message;
  } finally {
    $('#project-submit').disabled = false;
    syncProjectForm();
  }
}

async function openProject(id, runId) {
  try {
    const project = await api(`/api/v1/projects/${id}`);
    enterConsole(project);
    const target = runId || project.runs[0]?.id;
    if (target) await restore(target);
  } catch (error) {
    await showHome();
    alert(error.message);
  }
}

// The feature on screen, last in the trail; the button lists the module's other features.
function populateRuns() {
  const runs = state.project?.runs ?? [];
  const run = runs.find((r) => r.id === state.runId);
  const title = $('#run-title');
  title.textContent = run ? run.name : state.runId ? 'This run' : state.project?.versions || state.project?.has_module ? 'New feature' : 'New module';
  $('#run-button').title = run ? run.goal.slice(0, 400) : '';
  $('#run-button').disabled = !runs.length;
  $('#run-menu').replaceChildren(...runs.map((r) => {
    const li = el('li');
    const button = el('button', 'side-row');
    const [tone, word] = runState(r);
    button.type = 'button';
    button.title = r.goal.slice(0, 300);
    if (r.id === state.runId) button.setAttribute('aria-current', 'true');
    button.append(el('span', `state-dot ${tone}`), el('span', 'side-name', r.name), el('span', 'side-when', word));
    button.addEventListener('click', () => {
      showRunMenu(false);
      $('#run-button').focus();
      openProject(state.projectId, r.id);
    });
    li.append(button);
    return li;
  }));
}

function showRunMenu(open) {
  $('#run-menu').hidden = !open;
  $('#run-button').setAttribute('aria-expanded', String(open));
}

let refreshTimer = null;
function scheduleRefresh(reloadModule = false) {
  if (!state.projectId) return;
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    try {
      state.project = await api(`/api/v1/projects/${state.projectId}`);
      populateRuns();
      if (reloadModule && (state.project.versions || state.project.files)) {
        $('#module-busy').hidden = true;
        showTab('module');
        ensurePreview(true);
      }
    } catch (error) { console.error(error); }
  }, 300);
}

async function send(event) {
  event.preventDefault();
  let content = $('#prompt').value.trim();
  if (!content) return;
  let previous = state.phase;
  const { failure } = state;
  if (previous === 'brief') {
    $('#prompt').value = '';
    return submitBrief('refine', content);
  }
  // Read now: setPhase('running') hides the choice.
  let mode = $('#mode-row').hidden ? null : document.querySelector('input[name=mode]:checked').value;
  const startOver = () => { mode = 'feature'; previous = 'idle'; newFeature(); };
  if (previous === 'built' && mode === 'feature') startOver();
  setPhase('running');
  try {
    if (previous === 'failed') {
      const run = await api(`/api/v1/runs/${state.runId}`);
      const actions = run.recovery?.actions || [];
      if (run.can_retry) {
        if (content.length > 1000) throw new Error(`A hint can have up to 1000 characters and this one has ${content.length}. Make it shorter and send it again.`);
        await api(`/api/v1/runs/${state.runId}/retry`, { method: 'POST', body: JSON.stringify({ note: content }) });
        $('#prompt').value = '';
        return openStream(state.cursor);
      }
      if (!actions.some((a) => a.action === 'change')) {
        // "Still broken" says nothing without the request it is about.
        content = `${actions.find((a) => a.action === 'new_run')?.prefill || run.goal}\n\n${content}`;
        startOver();
        setPhase('running');
      }
    }
    if (!state.runId) {
      // Everything that plans first starts with the guided setup; a direct change to an existing module does not.
      const run = await api('/api/v1/runs', { method: 'POST', body: JSON.stringify({ goal: content, project_id: state.projectId, mode, setup: mode !== 'change' }) });
      state.runId = run.id;
      syncUrl();
      scheduleRefresh();
    }
    await api(`/api/v1/runs/${state.runId}/chat`, { method: 'POST', body: JSON.stringify({ content }) });
    $('#prompt').value = '';
    openStream(state.cursor);
  } catch (error) {
    showError(error.message);
    setFailure(previous === 'idle' ? null : failure);
    setPhase(state.runId ? previous : 'idle');
    if (mode && !state.runId) document.querySelector(`input[name=mode][value=${mode}]`).checked = true;
    $('#prompt').value = content;
  }
}

async function restore(runId) {
  try {
    const run = await api(`/api/v1/runs/${runId}`);
    state.runId = runId;
    syncUrl();
    populateRuns();
    state.pendingMessages = new Map(run.messages.map((m) => [m.id, m]));
    state.replayUntil = run.events.at(-1)?.sequence ?? 0;
    state.briefRound = run.brief?.status === 'proposed' ? run.brief.round : null;
    setStale(run.stale);
    flushPending(0);
    openStream(0);
  } catch (error) {
    resetConsole();
    showError(error.message);
  }
}

/* ---------- this computer: what is missing, told before it stops someone's work ---------- */
const READY_SEEN = 'computer-missing-seen';

// `show`: open the panel. Without it the panel opens by itself only when something is missing that was not there the last time.
async function checkComputer(show = false) {
  if (show && !$('#computer-dialog').open) $('#computer-dialog').showModal();
  $('#computer-again').disabled = true;
  $('#computer-error').textContent = '';
  if (!state.computer) $('#computer-lead').textContent = 'Checking\u2026';
  try {
    state.computer = await api('/api/v1/readiness');
    renderComputer();
    const missing = state.computer.missing.join(' ');
    let seen = '';
    try { seen = localStorage.getItem(READY_SEEN) || ''; localStorage.setItem(READY_SEEN, missing); } catch { /* storage off: it opens at every start */ }
    if (!show && missing && missing !== seen && !document.querySelector('dialog[open]')) $('#computer-dialog').showModal();
  } catch (error) { $('#computer-error').textContent = error.message; }
  $('#computer-again').disabled = false;
}

function renderComputer() {
  const { items, ready, missing } = state.computer;
  const stops = !ready.build || !ready.team;
  $('#computer').hidden = false;
  $('#computer-dot').className = `state-dot ${!ready.build ? 'bad' : missing.length ? 'warn' : 'ok'}`;
  $('#computer-count').textContent = missing.length ? `${missing.length} to do` : 'ready';
  $('#computer-lead').textContent = !missing.length ? 'Everything is here, for building modules and for working with a team.'
    : !ready.build ? 'Something is missing that the agents cannot work without.'
      : !ready.team ? 'You can build and use modules. Working with a team needs a little more.'
        : 'You can start. What is marked below makes it work without interruptions.';
  $('#computer-close').textContent = missing.length && stops ? 'Later' : 'Close';
  ['build', 'team'].forEach((part) => {
    $(`#computer-${part}`).replaceChildren(...items.filter((item) => item.for === part).map(computerItem));
  });
}

function computerItem(item) {
  const row = el('li', `computer-item${item.ok ? '' : ' todo'}`);
  row.append(icon(item.ok ? 'check' : 'alert'));
  const body = el('div');
  body.append(el('strong', '', item.title), el('span', 'visually-hidden', item.ok ? ': ready. ' : ': to do. '), el('p', '', item.text));
  if (item.fix) body.append(el('p', 'computer-fix', item.fix));
  (item.commands || []).forEach((command) => {
    const line = el('div', 'computer-command');
    const copy = el('button', 'link-btn', 'Copy');
    copy.type = 'button';
    copy.setAttribute('aria-label', `Copy: ${command}`);
    copy.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(command); copy.textContent = 'Copied'; } catch { copy.textContent = 'Select and copy it'; }
    });
    line.append(el('code', '', command), copy);
    body.append(line);
  });
  if (item.link) {
    const link = el('a', 'computer-link', new URL(item.link).hostname.replace('www.', ''));
    Object.assign(link, { href: item.link, target: '_blank', rel: 'noopener' });
    link.append(icon('external'));
    body.append(link);
  }
  if (item.action === 'sign_in') {
    const button = el('button', 'primary small', 'Sign in to GitHub');
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      button.textContent = 'Finish in your browser\u2026';
      try {
        const { signed_in: done } = await api('/api/v1/readiness/github', { method: 'POST' });
        await checkComputer(true);
        if (!done) $('#computer-error').textContent = 'GitHub did not finish the sign-in. Try again.';
      } catch (error) { $('#computer-error').textContent = error.message; button.disabled = false; button.textContent = 'Sign in to GitHub'; }
    });
    body.append(button);
  }
  row.append(body);
  return row;
}

// When the wanted provider is not the one in use (no API key, so runs replay a recorded demo), say so on every page.
async function loadConfig() {
  try {
    const config = await api('/api/v1/config');
    $('#provider-notice').hidden = !config.notice;
    $('#provider-notice-text').textContent = config.notice || '';
  } catch (error) { console.error(error); }
  syncNoticeHeight();
}

function syncNoticeHeight() {
  const banner = $('#provider-notice');
  document.documentElement.style.setProperty('--notice', `${banner.hidden ? 0 : banner.offsetHeight}px`);
}

async function loadModels() {
  try {
    const { items } = await api('/api/v1/agents');
    items.forEach((agent) => {
      if (agent.model_label) state.models[agent.id] = agent.effort ? `${agent.model_label} · ${agent.effort}` : agent.model_label;
    });
    Object.entries(state.nodes).forEach(([id, node]) => { node.model.textContent = node.model.title = state.models[id] || ''; });
  } catch (error) { console.error(error); }
}

async function init() {
  loadModels();
  loadConfig();
  checkComputer();
  $('#composer').addEventListener('submit', send);
  $('#show-activity').addEventListener('change', (e) => $('#messages').classList.toggle('hide-activity', !e.target.checked));
  TABS.forEach((tab) => $(`#tab-${tab}`).addEventListener('click', () => showTab(tab)));
  $('#chat-toggle').addEventListener('click', () => setChat(!state.chatOpen));
  $('#delete-confirm').addEventListener('click', confirmDelete);
  $('#delete-cancel').addEventListener('click', () => $('#delete-dialog').close());
  $('#delete-dialog').addEventListener('close', () => { deleting = null; });
  $('#delete-dialog').addEventListener('click', (event) => { if (event.target === event.currentTarget) event.currentTarget.close(); });
  $('#preview-reload').addEventListener('click', () => ensurePreview(true));
  $('#full-view').addEventListener('click', () => setFullView(true));
  $('#full-exit').addEventListener('click', () => setFullView(false));
  $('#full-reload').addEventListener('click', () => ensurePreview(true));
  $('#module-frame').addEventListener('load', () => { moduleShown(); watchFrameKeys(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && document.body.classList.contains('full-view')) setFullView(false);
  });
  $('#full-screen').addEventListener('click', fillScreen);
  document.addEventListener('fullscreenchange', () => {
    syncFillScreen();
    // Esc ended the browser's full screen: the next Esc is for the page, not for the module's frame.
    if (!document.fullscreenElement && document.body.classList.contains('full-view')) $('#full-exit').focus();
  });
  $('#editor-save').addEventListener('click', saveFile);
  $('#brief-form').addEventListener('submit', (e) => { e.preventDefault(); if (!$('#brief-confirm').disabled) submitBrief('confirm'); });
  $('#brief-refine').addEventListener('click', () => submitBrief('refine'));
  $('#brief-form').addEventListener('change', briefInput);
  $('#brief-form').addEventListener('input', (e) => { if (e.target.matches('[data-other], textarea')) briefInput(e); });
  $('#brief-open').addEventListener('click', openBrief);
  $('#early-open').addEventListener('click', () => openEarly().catch((error) => showError(error.message)));
  $('#editor-revert').addEventListener('click', revertEdit);
  $('#file-editor').addEventListener('input', syncEditor);
  $('#file-editor').addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 's') { e.preventDefault(); if (!$('#editor-save').disabled) saveFile(); }
    if (e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); document.execCommand('insertText', false, '    '); }
  });
  $('#home-link').addEventListener('click', showHome);
  $('#new-project').addEventListener('click', () => {
    $('#project-form').hidden = false;
    $('#project-error').textContent = '';
    syncProjectForm();
    if (projectMode() === 'folder') browseFolders();
    $('#project-name').focus();
  });
  $('#editor-diff').addEventListener('click', toggleDiff);
  $('#changed-only').addEventListener('click', (e) => {
    e.currentTarget.setAttribute('aria-pressed', String(e.currentTarget.getAttribute('aria-pressed') !== 'true'));
    filterFiles();
  });
  $('#project-cancel').addEventListener('click', () => { $('#project-form').hidden = true; });
  $('#project-form').addEventListener('submit', submitProject);
  document.querySelectorAll('input[name="project-mode"]').forEach((radio) => radio.addEventListener('change', () => {
    syncProjectForm();
    if (projectMode() === 'folder') browseFolders(team.here?.path);
  }));
  $('#folder-up').addEventListener('click', () => browseFolders(team.here.parent));
  // A typed path: Enter opens it as a module, leaving the box shows what is in it.
  $('#folder-path').addEventListener('input', () => { $('#project-submit').disabled = false; });
  $('#folder-path').addEventListener('change', (e) => { if (e.target.value.trim() && !pickedFolder()) browseFolders(e.target.value.trim()); });
  $('#team-check').addEventListener('click', () => loadTeam(true, false));
  $('#team-result-close').addEventListener('click', closeTeamResult);
  $('#team-result-try').addEventListener('click', () => showTab('module'));
  $('#share-form').addEventListener('submit', submitShare);
  $('#share-list').addEventListener('change', syncShareCount);
  $('#share-all').addEventListener('click', () => {
    const boxes = [...document.querySelectorAll('#share-list input:not(:disabled)')];
    const all = boxes.every((box) => box.checked);
    boxes.forEach((box) => { box.checked = !all; });
    syncShareCount();
  });
  $('#share-cancel').addEventListener('click', () => $('#share-dialog').close());
  $('#share-close').addEventListener('click', () => $('#share-dialog').close());
  $('#share-direct').addEventListener('change', syncShareCount);
  $('#team-button').addEventListener('click', () => showTeamPanel($('#team-panel').hidden));
  // Back from GitHub, where a pull request may have been opened or merged: ask what is new.
  let onGitHub = false;
  document.addEventListener('click', (e) => { if (state.project && e.target.closest?.('#team a, #share-done a')) onGitHub = true; });
  window.addEventListener('focus', () => { if (onGitHub && !team.busy) { onGitHub = false; loadTeam(true); } });
  $('#team').addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || $('#team-panel').hidden) return;
    showTeamPanel(false);
    $('#team-button').focus();
  });
  $('#review-close').addEventListener('click', closeReview);
  window.addEventListener('resize', syncNoticeHeight);
  $('#publish-form').addEventListener('submit', submitPublish);
  $('#computer').addEventListener('click', () => checkComputer(true));
  $('#computer-again').addEventListener('click', () => checkComputer(true));
  $('#computer-close').addEventListener('click', () => $('#computer-dialog').close());
  $('#computer-dialog').addEventListener('close', () => { if (state.project) loadTeam(); });  // what was missing may be there now
  $('#publish-cancel').addEventListener('click', () => $('#publish-dialog').close());
  ['#share-dialog', '#publish-dialog'].forEach((id) => $(id).addEventListener('click', (event) => { if (event.target === event.currentTarget) event.currentTarget.close(); }));
  $('#conflict-reload').addEventListener('click', loadNewVersion);
  $('#conflict-restore').addEventListener('click', restoreMine);
  $('#conflict-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(editor.mine || ''); notice('Your text is on the clipboard'); } catch { notice('Could not copy; select the text instead', 'alert'); }
  });
  $('#pick-folder').addEventListener('click', () => $('#upload-folder').click());
  $('#pick-zip').addEventListener('click', () => $('#upload-zip').click());
  $('#upload-folder').addEventListener('change', (e) => { chooseUpload([...e.target.files].filter(keepForUpload), null); e.target.value = ''; });
  $('#upload-zip').addEventListener('change', (e) => { if (e.target.files[0]) chooseUpload([], e.target.files[0]); e.target.value = ''; });
  $('#run-button').addEventListener('click', () => showRunMenu($('#run-menu').hidden));
  $('#run-pick').addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || $('#run-menu').hidden) return;
    showRunMenu(false);
    $('#run-button').focus();
  });
  document.addEventListener('pointerdown', (e) => {
    if (!e.target.closest('#run-pick')) showRunMenu(false);
    if (!e.target.closest('#team')) showTeamPanel(false);
  });
  window.addEventListener('blur', () => { // a click into the module's frame is a click elsewhere too
    if (document.activeElement?.id !== 'module-frame') return;
    showRunMenu(false);
    showTeamPanel(false);
  });
  $('#run-pick').addEventListener('focusout', (e) => { if (e.relatedTarget && !e.relatedTarget.closest('#run-pick')) showRunMenu(false); });
  $('#stop-run').addEventListener('click', async () => {
    if (!state.runId) return;
    if (!confirm('Stop the agents?\n\nThey stop after the step they are in. Your module goes back to how it was before this request, and you can keep going later.')) return;
    setStopping(true);
    try {
      await api(`/api/v1/runs/${state.runId}/stop`, { method: 'POST' });
    } catch (error) {
      setStopping(false);
      setRunStatus(error.message);
    }
  });
  [['accept', '#criterion-accept'], ['keep', '#criterion-keep'], ['stop', '#criterion-stop']].forEach(([decision, id]) => {
    $(id).addEventListener('click', async () => {
      if (decision === 'stop' && !confirm(state.runKind === 'feature'
        ? 'Stop here?\n\nThe module goes back to how it was. What the agents wrote is kept, so you can still keep going from it later.'
        : 'Stop this build?\n\nThe files are kept and you can still ask for changes.')) return;
      setPhase('running');
      try {
        await api(`/api/v1/runs/${state.runId}/criterion`, { method: 'POST', body: JSON.stringify({ decision }) });
        openStream(state.cursor);
      } catch (error) {
        showError(error.message);
        setPhase('criterion');
      }
    });
  });
  const sendNote = () => actOnRun('retry', { note: $('#failure-note-text').value.trim() });
  $('#failure-note-send').addEventListener('click', sendNote);
  $('#failure-note-cancel').addEventListener('click', () => closeNote(true));
  $('#failure-note-text').addEventListener('input', (e) => { $('#failure-note-count').textContent = e.target.value.length; });
  $('#failure-note-text').addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeNote(true);
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); sendNote(); }
  });
  $('#plan-open').addEventListener('click', () => showTab('brief'));
  $('#plan-again').addEventListener('click', () => newFeature(state.asked));
  $('#approve').addEventListener('click', async () => {
    $('#approve').disabled = true;
    try {
      await saveCriteria();
    } catch (error) {
      showError(error.message);
      return;
    } finally {
      $('#approve').disabled = false;
    }
    setPhase('running');
    try {
      await api(`/api/v1/runs/${state.runId}/approve`, { method: 'POST' });
      openStream(state.cursor);
    } catch (error) {
      showError(error.message);
      setPhase('plan');
    }
  });
  // The example button is re-created by resetConsole(), so listen on the container.
  $('#messages').addEventListener('click', (e) => {
    const starter = e.target.closest('[data-starter]');
    if (starter) { $('#prompt').value = starter.dataset.starter; $('#prompt').focus(); }
    const chip = e.target.closest('[data-open-file]');
    if (chip) openFromChat(chip.dataset.openFile);
  });
  $('.tabs').addEventListener('keydown', (e) => { if (e.target.matches('.tab')) tabKeys(e); });
  $('#crumb-home').addEventListener('click', showHome);
  if (/Mac|iPhone|iPad/.test(navigator.platform)) $('#mod-key').textContent = '⌘';
  $('#prompt').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) $('#composer').requestSubmit();
  });
  buildGraph();
  const sizes = new ResizeObserver(layoutGraph);
  [$('#panel-agents'), $('#graph')].forEach((node) => sizes.observe(node)); // the chart too: a card with a longer line is taller
  const params = new URLSearchParams(location.search);
  const projectId = params.get('project');
  const runId = params.get('run');
  if (projectId) return openProject(projectId, runId);
  if (runId) {
    const run = await api(`/api/v1/runs/${runId}`);
    if (run.project_id) return openProject(run.project_id, runId);
    enterConsole(null);
    return restore(runId);
  }
  return showHome();
}

init().catch((error) => showError(error.message));
