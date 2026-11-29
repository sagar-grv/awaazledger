const byId = (id) => document.getElementById(id);
const dashboard = byId('dashboard');
const notice = byId('notice');
const code = byId('access-code');
const signOut = byId('sign-out');
const login = byId('login-form');
const eventFilter = byId('event-filter');
const stateFilter = byId('state-filter');
const taskFilter = byId('task-filter');
const time = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', dateStyle: 'short', timeStyle: 'medium',
});
const number = new Intl.NumberFormat('en-IN');
let token;
let timer;
let snapshot;
let selectedTask;
let requestGeneration = 0;

async function api(path, method = 'GET', body) {
  const response = await fetch('/api/v1/sandbox/admin/' + path, {
    method, cache: 'no-store', credentials: 'omit', signal: AbortSignal.timeout(8000),
    headers: { ...(token && { Authorization: 'Bearer ' + token }), ...(body && { 'Content-Type': 'application/json' }) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.detail || 'Dashboard request failed.'), { status: response.status });
  return data;
}

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function table(id, labels, rows, empty) {
  const target = document.querySelector('#' + id + ' .table');
  if (!rows.length) {
    if (target.textContent !== empty) target.replaceChildren(element('p', empty, 'subtle'));
    return;
  }
  const listing = element('table');
  const header = listing.createTHead().insertRow();
  for (const label of labels) {
    const cell = element('th', label);
    cell.scope = 'col';
    header.append(cell);
  }
  const tbody = listing.createTBody();
  for (const { cells, tone } of rows) {
    const row = tbody.insertRow();
    if (tone) row.dataset.tone = tone;
    for (const value of cells) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? '—';
    }
  }
  if (listing.isEqualNode(target.firstChild)) return;
  const focusedTask = target.contains(document.activeElement) && document.activeElement.dataset.task;
  target.replaceChildren(listing);
  if (focusedTask) {
    listing.querySelector(`[data-task="${CSS.escape(focusedTask)}"]`)?.focus({ preventScroll: true });
  }
}

const label = (value) => value?.replaceAll('_', ' ');
const stamp = (value) => value ? time.format(new Date(value)) : null;
const millis = (value) => value == null ? null : number.format(value) + ' ms';
const shortTask = (value) => value?.slice(0, 10);
const alertStates = ['blocked', 'failed', 'denied'];
const pendingStates = ['awaiting_approval', 'needs_input', 'paused', 'handoff', 'pending'];
const attentionStates = ['queued', ...pendingStates, 'waiting'];
const tone = (state) => alertStates.includes(state) ? 'alert' : attentionStates.includes(state) ? 'wait' : '';
const failure = (event) => event.status === 'failed' || event.kind === 'retry'
  || (event.kind === 'model' && event.status !== 'ok');
const blocked = (event) => event.status === 'blocked' || event.decision === 'deny' || event.kind === 'fraud';

function renderEvents() {
  if (!snapshot) return;
  taskFilter.hidden = !selectedTask;
  taskFilter.querySelector('span').textContent = selectedTask ? 'Task ' + shortTask(selectedTask) : '';
  const predicate = {
    all: () => true,
    agent: (event) => ['agent', 'plan', 'replan', 'model', 'tool_call', 'tool_result', 'verification', 'fallback'].includes(event.kind),
    blocked,
    failed: failure,
    approval: (event) => event.kind === 'approval',
  }[eventFilter.value];
  const rows = snapshot.events.filter((event) => (!selectedTask || event.task_id === selectedTask) && predicate(event));
  table('events', ['Time IST', 'Event', 'Task', 'Details', 'Status', 'Latency', 'Tokens'], rows.map((event) => ({
    tone: blocked(event) || failure(event) ? 'alert' : '',
    cells: [
      stamp(event.timestamp), label(event.kind), element('span', shortTask(event.task_id) || '—', 'code'),
      element('div', [event.summary, event.tool, event.scope, event.risk && 'Risk ' + event.risk,
        event.reason && label(event.reason)].filter(Boolean).join(' · ')),
      label(event.status || event.decision || event.action), millis(event.latency_ms), event.total_tokens,
    ],
  })), 'No matching events in the latest 200.');
}

function renderOverview(data) {
  const latest = data.usage.find((item) => item.model === data.configured_model);
  byId('provider').textContent = data.configured_model ? 'Groq · ' + data.configured_model : 'Local deterministic planner';
  byId('provider-detail').textContent = latest
    ? 'Last response ' + (latest.last_status === 'ok' ? 'succeeded' : label(latest.last_status)) + ' · ' + stamp(latest.last_seen) + ' IST'
    : data.configured_model ? 'Awaiting the first recorded provider response.' : 'Offline workflows available.';
  byId('refresh-status').textContent = 'Updated ' + stamp(data.updated) + ' IST · refreshes every 2 seconds';
  byId('health').textContent = [
    'API ' + data.health.api, 'SQLite ' + data.health.storage, 'Worker mode ' + data.health.worker_mode,
  ].join(' · ');
  const apiMetrics = data.api_metrics;
  byId('api-metrics').replaceChildren(...Object.entries({
    'Requests': number.format(apiMetrics.requests), 'Mean latency': millis(apiMetrics.mean_latency_ms) ?? '—',
    'Client errors': number.format(apiMetrics.client_errors), 'Server errors': number.format(apiMetrics.server_errors),
  }).map(([name, value]) => {
    const item = element('div');
    item.append(element('dt', name), element('dd', value));
    return item;
  }));
  const metricNames = {
    total: 'Tasks', active: 'Active', completed: 'Completed', pending: 'Pending',
    awaiting_approval: 'Awaiting approval', blocked: 'Blocked', failed: 'Failed',
  };
  byId('metrics').replaceChildren(...Object.entries(metricNames).map(([key, name]) => {
    const item = element('div', null, 'metric');
    item.append(element('span', name), element('strong', number.format(data.counts[key])));
    return item;
  }));
}

function renderTasks() {
  if (!snapshot) return;
  const states = { active: ['queued'], completed: ['verified'], pending: pendingStates };
  const matching = snapshot.tasks.filter((task) => stateFilter.value === 'all'
    || (states[stateFilter.value] ?? [stateFilter.value]).includes(task.state));
  table('tasks', ['Task', 'Account', 'Agent', 'State', 'Provider', 'Calls', 'Updated IST'], matching.map((task) => {
    const filter = element('button', shortTask(task.id), 'text-button code');
    filter.type = 'button';
    filter.title = task.id;
    filter.dataset.task = task.id;
    filter.setAttribute('aria-label', 'View events for task ' + task.id);
    filter.addEventListener('click', () => {
      selectedTask = task.id;
      eventFilter.value = 'all';
      renderEvents();
      byId('events').scrollIntoView();
      eventFilter.focus({ preventScroll: true });
    });
    const provider = task.provider === 'groq' ? ['Groq', task.model].filter(Boolean).join(' · ') : 'Deterministic';
    return { tone: tone(task.state), cells: [filter, task.account, label(task.agent), label(task.state),
      [provider, task.fallback && label(task.fallback)].filter(Boolean).join(' · '),
      task.tool_calls, stamp(task.updated)] };
  }), 'No matching mobile tasks.');
}

function render(data) {
  snapshot = data;
  renderOverview(data);
  renderTasks();
  table('agents', ['Agent', 'Tasks', 'Active', 'Completed', 'Pending', 'Blocked', 'Failed', 'Tool results', 'Tool failures',
    'Mean tool latency', 'Last activity IST'], data.agents.map((item) => ({
      cells: [label(item.agent), item.tasks, item.active, item.completed, item.pending, item.blocked, item.failed,
        item.tool_results, item.tool_failures, millis(item.mean_tool_latency_ms), stamp(item.last_seen)],
    })), 'Agent activity appears after a mobile task runs.');
  table('usage', ['Provider', 'Model', 'Last status', 'Calls', 'Errors', 'Input tokens', 'Output tokens', 'Total tokens', 'Mean latency'],
    data.usage.map((item) => ({ tone: item.last_status !== 'ok' ? 'alert' : '',
      cells: [item.provider, item.model, label(item.last_status), item.calls, item.errors, item.prompt_tokens,
        item.completion_tokens, item.total_tokens, millis(item.average_latency_ms)] })), 'No model calls recorded.');
  const pending = data.approvals.filter((item) => ['waiting', 'approved'].includes(item.status));
  table('approvals', ['Task', 'Account', 'Agent', 'State', 'Expires IST'], pending.map((item) => ({
    tone: tone(item.status), cells: [shortTask(item.task_id), item.account, label(item.agent), item.status, stamp(item.expires)],
  })), 'No open approvals.');
  const records = {
    'payment-cases': ['payment_case', 'No sandbox disputes.'],
    'travel-bookings': ['booking', 'No sandbox bookings.'],
    'merchant-cases': ['settlement_case', 'No reconciliation cases.'],
    'loan-applications': ['loan_application', 'No submitted sandbox applications.'],
    'escalations': ['handoff', 'No queued sandbox escalations.'],
    'support-cases': ['support_case', 'No sandbox support cases.'],
  };
  for (const [id, [kind, empty]] of Object.entries(records)) {
    table(id, ['Reference', 'Account', 'State'], data.records[kind].map((item) => ({
      cells: [element('span', item.reference, 'code'), item.account, item.status],
    })), empty);
  }
  table('fraud', ['Time IST', 'Task', 'Account', 'Risk'], data.fraud_alerts.map((event) => ({
    tone: 'alert', cells: [stamp(event.timestamp), shortTask(event.task_id), event.account, event.risk],
  })), 'No fraud alerts recorded.');
  table('denials', ['Time IST', 'Task', 'Scope', 'Reason'], data.policy_denials.map((event) => ({
    tone: 'alert', cells: [stamp(event.timestamp), shortTask(event.task_id), event.scope, element('div', event.summary)],
  })), 'No policy denials recorded.');
  table('errors', ['Time IST', 'Task', 'Event', 'Status', 'Retry'], data.errors_and_retries.map((event) => ({
    tone: 'alert', cells: [stamp(event.timestamp), shortTask(event.task_id), label(event.kind), label(event.status), event.attempt],
  })), 'No errors or retries recorded.');
  table('tools', ['Time IST', 'Task', 'Account', 'Tool', 'Event', 'Status', 'Latency'], data.tool_history.map((event) => ({
    tone: tone(event.status), cells: [stamp(event.timestamp), shortTask(event.task_id), event.account, event.tool,
      label(event.kind), label(event.status), millis(event.latency_ms)],
  })), 'No tool events recorded.');
  renderEvents();
}

async function refresh(generation) {
  try {
    const data = await api('overview');
    if (requestGeneration !== generation) return;
    notice.textContent = '';
    render(data);
  } catch (error) {
    if (requestGeneration !== generation) return;
    if (error.status === 401 || error.status === 403) {
      closeDashboard('Sign in again to view sandbox operations.');
      return;
    }
    notice.textContent = 'Dashboard refresh failed. Retrying…';
  }
  if (token && requestGeneration === generation) timer = setTimeout(() => refresh(generation), 2000);
}

function closeDashboard(message) {
  requestGeneration++;
  clearTimeout(timer);
  token = snapshot = selectedTask = undefined;
  dashboard.hidden = signOut.hidden = true;
  dashboard.querySelectorAll('.table, #metrics, #provider, #provider-detail, #refresh-status, #health, #api-metrics')
    .forEach((item) => item.replaceChildren());
  byId('sign-in').hidden = false;
  notice.textContent = message;
  code.focus();
}

login.addEventListener('submit', async (event) => {
  event.preventDefault();
  const submit = login.querySelector('button');
  submit.disabled = true;
  notice.textContent = '';
  try {
    const data = await api('session', 'POST', { account: 'admin', code: code.value });
    token = data.token;
    byId('sign-in').hidden = true;
    dashboard.hidden = signOut.hidden = false;
    signOut.focus();
    await refresh(++requestGeneration);
  } catch (error) {
    notice.textContent = error.status ? error.message : 'Could not reach the local sandbox.';
    code.focus();
  } finally {
    code.value = '';
    submit.disabled = false;
  }
});
signOut.addEventListener('click', async () => {
  const closing = api('logout', 'POST');
  closeDashboard('Signed out.');
  try { await closing; } catch { notice.textContent = 'Dashboard closed.'; }
});
eventFilter.addEventListener('change', renderEvents);
stateFilter.addEventListener('change', renderTasks);
taskFilter.querySelector('button').addEventListener('click', () => {
  selectedTask = undefined;
  renderEvents();
  eventFilter.focus();
});
