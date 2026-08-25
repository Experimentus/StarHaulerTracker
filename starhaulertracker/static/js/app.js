let currentTab = 'active';
let missionsData = { active: [], completed: [], abandoned: [], failed: [] };
let contractNumbers = new Map();

const template = document.getElementById('mission-card-template');
const grid = document.getElementById('mission-grid');

function computeContractNumbers() {
  // Numbers only ever apply to currently-active contracts, and are always
  // recomputed from scratch as 1..N over the current active set (ordered by
  // acceptance) -- so completing #3 out of 5 compacts the rest down, and the
  // next accepted contract fills the freed-up slot at the end (becomes 5
  // again), rather than carrying a stable all-time number.
  const active = [...missionsData.active];
  active.sort((a, b) => new Date(a.accepted_at || 0) - new Date(b.accepted_at || 0));
  contractNumbers = new Map(active.map((m, i) => [m.mission_id, i + 1]));
}

function fmtNumber(n) {
  if (n === null || n === undefined) return '0';
  return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

function durationText(startIso, endIso) {
  if (!startIso || !endIso) return '';
  const start = new Date(startIso).getTime();
  const end = new Date(endIso).getTime();
  if (isNaN(start) || isNaN(end) || end < start) return '';
  const totalMinutes = Math.round((end - start) / 60000);
  const h = Math.floor(totalMinutes / 60);
  const m = totalMinutes % 60;
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

function renderMissions() {
  computeContractNumbers();
  const list = missionsData[currentTab] || [];
  grid.innerHTML = '';
  if (list.length === 0) {
    const p = document.createElement('p');
    p.className = 'empty-state';
    p.textContent = `No ${currentTab} contracts yet.`;
    grid.appendChild(p);
    return;
  }
  for (const mission of list) {
    grid.appendChild(buildCard(mission));
  }
}

function buildCard(mission) {
  const node = template.content.cloneNode(true);
  const card = node.querySelector('.mission-card');
  card.dataset.missionId = mission.mission_id;
  const contractNumber = contractNumbers.get(mission.mission_id);
  const subtitleEl = node.querySelector('.card-subtitle');
  if (contractNumber) {
    node.querySelector('.card-title').textContent = `Contract ${contractNumber}`;
    subtitleEl.textContent = mission.display_title || '(untitled contract)';
  } else {
    // No longer active -- numbering doesn't apply, so the real title is the
    // heading instead of a stale/duplicate "Contract N" label.
    node.querySelector('.card-title').textContent = mission.display_title || '(untitled contract)';
    subtitleEl.style.display = 'none';
  }

  const badge = node.querySelector('.status-badge');
  badge.textContent = mission.status;
  badge.classList.add('status-' + mission.status.toLowerCase());

  const cargoEl = node.querySelector('.card-cargo');
  cargoEl.innerHTML = '';
  const cargoMain = document.createElement('div');
  cargoMain.textContent = mission.cargo
    ? `${mission.cargo} — ${fmtNumber(mission.total_scu)} SCU total`
    : `${fmtNumber(mission.total_scu)} SCU total`;
  cargoEl.appendChild(cargoMain);
  appendBreakdownLine(cargoEl, boxBreakdownText(mission.total_scu, mission.container_size));
  if (mission.total_scu) {
    appendBreakdownLine(cargoEl, `25% for rep only: ${fmtNumber(Math.round(mission.total_scu * 0.25))} SCU`);
  }

  const staleHint = node.querySelector('.card-stale-hint');
  if (mission.status === 'Active' && isStale(mission.last_seen_at)) {
    staleHint.textContent = 'No recent activity — may be left over from an earlier session';
  } else {
    staleHint.style.display = 'none';
  }

  const objectives = mission.objectives || [];
  const pickups = objectives.filter(o => o.objective_type === 'Pickup');
  const deliveries = objectives.filter(o => o.objective_type !== 'Pickup');

  const pickupSection = node.querySelector('.pickups-section');
  const pickupList = node.querySelector('.pickup-list');
  if (pickups.length === 0) {
    pickupSection.style.display = 'none';
  } else {
    for (const o of pickups) {
      const li = document.createElement('li');
      li.className = o.status === 'Completed' ? 'done' : 'pending';
      buildPickupRow(li, o, mission);
      pickupList.appendChild(li);
    }
  }

  const deliverySection = node.querySelector('.deliveries-section');
  const deliveryList = node.querySelector('.delivery-list');
  if (deliveries.length === 0) {
    deliverySection.style.display = 'none';
  } else {
    for (const o of deliveries) {
      const li = document.createElement('li');
      li.className = o.status === 'Completed' ? 'done' : 'pending';
      buildDeliveryRow(li, o, mission);
      deliveryList.appendChild(li);
    }
  }

  const meta = node.querySelector('.card-meta');
  const metaBits = [];
  if (mission.accepted_at) metaBits.push(`Accepted ${fmtDate(mission.accepted_at)}`);
  if (mission.completed_at) metaBits.push(`${mission.status} ${fmtDate(mission.completed_at)}`);
  const dur = durationText(mission.accepted_at, mission.completed_at);
  if (dur) metaBits.push(`Duration ${dur}`);
  meta.textContent = metaBits.join(' • ');

  buildRewardWidget(node.querySelector('.card-reward'), mission);
  buildContainerSizeWidget(node.querySelector('.card-container-size'), mission);

  const detailsList = node.querySelector('.details-list');
  const details = {
    'Mission ID': mission.mission_id,
    Rank: mission.rank || '—',
    'Shipment size': mission.shipment_size || '—',
    Source: mission.source_summary || '—',
    Generator: mission.generator || '—',
    'Internal contract': mission.internal_contract || '—',
  };
  for (const [key, value] of Object.entries(details)) {
    const dt = document.createElement('dt');
    dt.textContent = key;
    const dd = document.createElement('dd');
    dd.textContent = value;
    dd.className = 'mono';
    detailsList.appendChild(dt);
    detailsList.appendChild(dd);
  }

  const abandonBtn = node.querySelector('.abandon-btn');
  if (mission.status === 'Abandoned') {
    abandonBtn.style.display = 'none';
  } else {
    abandonBtn.addEventListener('click', () => setMissionStatus(mission.mission_id, 'Abandoned'));
  }

  const deleteBtn = node.querySelector('.delete-btn');
  deleteBtn.addEventListener('click', () => {
    if (confirm(`Delete "${mission.display_title || mission.mission_id}"? This cannot be undone from the dashboard.`)) {
      deleteMission(mission.mission_id);
    }
  });

  return node;
}

const STALE_AFTER_MS = 3 * 60 * 60 * 1000; // 3 hours with no new log activity

function isStale(lastSeenIso) {
  if (!lastSeenIso) return false;
  const lastSeen = new Date(lastSeenIso).getTime();
  if (isNaN(lastSeen)) return false;
  return Date.now() - lastSeen > STALE_AFTER_MS;
}

async function setMissionStatus(missionId, status) {
  try {
    const res = await fetch(`/api/missions/${missionId}/status`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not update mission status.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

async function deleteMission(missionId) {
  try {
    const res = await fetch(`/api/missions/${missionId}`, { method: 'DELETE' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not delete mission.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

function suggestedPickupLocation(mission) {
  // Best-effort only: the contract title names pickup station(s), but never
  // says which named station goes with which pickup objective_id (handoff
  // doc section 24 -- a mission can have more pickups than named stations).
  // Only safe to suggest when the title names exactly one station, so this
  // is never a guess between multiple candidates.
  if (!mission.source_summary) return null;
  const names = mission.source_summary.split(',').map(s => s.trim()).filter(Boolean);
  return names.length === 1 ? names[0] : null;
}

function buildPickupRow(li, objective, mission) {
  li.innerHTML = '';
  li.classList.toggle('skipped', !!objective.skipped);
  const missionId = mission.mission_id;

  const mainLine = document.createElement('span');
  mainLine.className = 'pickup-main';
  if (objective.skipped) {
    mainLine.textContent = '⊘ Skipped';
  } else {
    const check = objective.status === 'Completed' ? '✓' : '○';
    mainLine.textContent = `${check} ${objective.destination || 'Pickup'}`;
  }
  li.appendChild(mainLine);

  if (objective.skipped) {
    appendUnskipButton(li, missionId, objective.objective_id);
    return;
  }
  const suggestion = objective.destination ? null : suggestedPickupLocation(mission);
  appendEditButton(li, li, objective, missionId, objective.destination ? 'Edit' : 'Set location', suggestion);
  appendSkipButton(li, missionId, objective.objective_id, 'a bugged Pyro contract where all cargo lands at the last pickup');
}

function buildDeliveryRow(li, objective, mission) {
  li.innerHTML = '';
  li.classList.toggle('skipped', !!objective.skipped);

  const mainLine = document.createElement('div');
  if (objective.skipped) {
    mainLine.textContent = '⊘ Skipped';
  } else {
    const check = objective.status === 'Completed' ? '✓' : '○';
    const scu = objective.total_scu != null ? `${fmtNumber(objective.total_scu)} SCU` : '';
    const dest = objective.destination || '(unknown destination)';
    mainLine.textContent = `${check} ${dest}  ${scu}`;
  }
  li.appendChild(mainLine);

  if (objective.skipped) {
    appendUnskipButton(li, mission.mission_id, objective.objective_id);
    return;
  }

  appendBreakdownLine(li, boxBreakdownText(objective.total_scu, mission.container_size));
  const actions = document.createElement('div');
  actions.className = 'delivery-actions';
  appendEditButton(actions, li, objective, mission.mission_id, objective.destination ? 'Edit' : 'Add station');
  appendSkipButton(actions, mission.mission_id, objective.objective_id, "you don't intend to complete this delivery (e.g. only chasing partial rep)");
  li.appendChild(actions);
}

function appendEditButton(buttonContainer, targetLi, objective, missionId, label, suggestion) {
  const editBtn = document.createElement('button');
  editBtn.type = 'button';
  editBtn.className = 'link-btn objective-edit-btn';
  editBtn.textContent = label;
  editBtn.addEventListener('click', () => showLocationInput(targetLi, objective, missionId, suggestion));
  buttonContainer.appendChild(editBtn);
}

function appendSkipButton(container, missionId, objectiveId, tooltip) {
  const skipBtn = document.createElement('button');
  skipBtn.type = 'button';
  skipBtn.className = 'link-btn objective-skip-btn';
  skipBtn.textContent = 'Skip';
  skipBtn.title = `Mark as skipped -- e.g. ${tooltip}`;
  skipBtn.addEventListener('click', () => setObjectiveSkipped(missionId, objectiveId, true));
  container.appendChild(skipBtn);
}

function appendUnskipButton(container, missionId, objectiveId) {
  const unskipBtn = document.createElement('button');
  unskipBtn.type = 'button';
  unskipBtn.className = 'link-btn';
  unskipBtn.textContent = 'Unskip';
  unskipBtn.addEventListener('click', () => setObjectiveSkipped(missionId, objectiveId, false));
  container.appendChild(unskipBtn);
}

async function setObjectiveSkipped(missionId, objectiveId, skipped) {
  try {
    const res = await fetch(`/api/missions/${missionId}/objectives/${objectiveId}/skip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ skipped }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not update objective.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

function showLocationInput(li, objective, missionId, suggestion) {
  li.innerHTML = '';
  const isDropoff = objective.objective_type === 'Dropoff';

  const locationInput = document.createElement('input');
  locationInput.type = 'text';
  locationInput.className = 'pickup-location-input';
  locationInput.setAttribute('list', 'known-locations-list');
  locationInput.placeholder = 'Search or type a station name';
  locationInput.value = objective.destination || suggestion || '';
  if (!objective.destination && suggestion) {
    locationInput.title = 'Suggested from the contract title — confirm with Save, or edit it first';
    locationInput.classList.add('suggested');
  }

  let cargoInput = null;
  let scuInput = null;
  if (isDropoff) {
    // Some contracts never get a "New Objective: Deliver" line for one of
    // their dropoffs at all (confirmed against real log backups) -- cargo
    // and SCU are just as unknown as the destination in that case, so let
    // the player fill in all three together.
    cargoInput = document.createElement('input');
    cargoInput.type = 'text';
    cargoInput.className = 'objective-cargo-input';
    cargoInput.placeholder = 'Cargo (optional)';
    cargoInput.value = objective.cargo || '';

    scuInput = document.createElement('input');
    scuInput.type = 'number';
    scuInput.className = 'objective-scu-input';
    scuInput.placeholder = 'SCU';
    scuInput.min = '0';
    scuInput.value = objective.total_scu != null ? objective.total_scu : '';
  }

  const doSave = () => saveObjectiveLocation(
    missionId,
    objective.objective_id,
    locationInput.value,
    isDropoff ? cargoInput.value : null,
    isDropoff ? scuInput.value : null,
  );

  const saveBtn = document.createElement('button');
  saveBtn.type = 'button';
  saveBtn.className = 'link-btn';
  saveBtn.textContent = 'Save';
  saveBtn.addEventListener('click', doSave);
  locationInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doSave(); });

  const row = document.createElement('div');
  row.className = 'objective-edit-row';
  row.appendChild(locationInput);
  if (isDropoff) {
    row.appendChild(cargoInput);
    row.appendChild(scuInput);
  }
  row.appendChild(saveBtn);
  if (objective.destination) {
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button';
    clearBtn.className = 'link-btn';
    clearBtn.textContent = 'Clear';
    clearBtn.addEventListener('click', () => clearObjectiveLocation(missionId, objective.objective_id));
    row.appendChild(clearBtn);
  }
  li.appendChild(row);
  locationInput.focus();
}

async function saveObjectiveLocation(missionId, objectiveId, rawLocation, rawCargo, rawScu) {
  const location = rawLocation.trim();
  if (!location) {
    alert('Enter a station name first.');
    return;
  }
  const body = { location };
  if (rawCargo) body.cargo = rawCargo.trim();
  if (rawScu !== null && rawScu !== '') body.total_scu = rawScu;
  try {
    const res = await fetch(`/api/missions/${missionId}/objectives/${objectiveId}/location`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not save location.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

async function clearObjectiveLocation(missionId, objectiveId) {
  try {
    const res = await fetch(`/api/missions/${missionId}/objectives/${objectiveId}/location`, { method: 'DELETE' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not clear location.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

function buildRewardWidget(container, mission) {
  container.innerHTML = '';
  if (mission.reward) {
    const span = document.createElement('span');
    span.className = 'reward-value';
    span.textContent = `${fmtNumber(mission.reward)} aUEC`;
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.className = 'link-btn';
    editBtn.textContent = 'Edit';
    editBtn.addEventListener('click', () => showRewardInput(container, mission));
    container.appendChild(span);
    container.appendChild(editBtn);
  } else {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'link-btn';
    btn.textContent = 'Enter reward';
    btn.addEventListener('click', () => showRewardInput(container, mission));
    container.appendChild(btn);
  }
}

function showRewardInput(container, mission) {
  container.innerHTML = '';
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'reward-input';
  input.placeholder = '745 250';
  input.value = mission.reward || '';
  const saveBtn = document.createElement('button');
  saveBtn.type = 'button';
  saveBtn.className = 'link-btn';
  saveBtn.textContent = 'Save';
  saveBtn.addEventListener('click', () => saveReward(mission.mission_id, input.value));
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') saveReward(mission.mission_id, input.value);
  });
  container.appendChild(input);
  container.appendChild(saveBtn);
  input.focus();
}

async function saveReward(missionId, rawValue) {
  try {
    const res = await fetch(`/api/missions/${missionId}/reward`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reward: rawValue }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not save reward.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

const STANDARD_CONTAINER_SIZES = [1, 2, 4, 8, 16, 24, 32];

function boxBreakdownText(totalScu, containerSize) {
  if (!totalScu || !containerSize) return '';
  const fullBoxes = Math.floor(totalScu / containerSize);
  const remainder = totalScu % containerSize;
  if (fullBoxes === 0) return `${remainder} SCU box`;
  const parts = [`${fullBoxes}×${containerSize} SCU`];
  if (remainder > 0) parts.push(`${remainder} SCU`);
  return parts.join(' + ');
}

function appendBreakdownLine(container, text) {
  if (!text) return;
  const line = document.createElement('div');
  line.className = 'breakdown-line';
  line.textContent = text;
  container.appendChild(line);
}

function buildContainerSizeWidget(container, mission) {
  container.innerHTML = '';
  const label = document.createElement('label');
  label.className = 'container-size-label';
  label.textContent = 'Container size ';
  const select = document.createElement('select');
  select.className = 'container-size-select';
  const blankOption = document.createElement('option');
  blankOption.value = '';
  blankOption.textContent = '—';
  select.appendChild(blankOption);
  for (const size of STANDARD_CONTAINER_SIZES) {
    const opt = document.createElement('option');
    opt.value = String(size);
    opt.textContent = `${size} SCU`;
    if (mission.container_size === size) opt.selected = true;
    select.appendChild(opt);
  }
  select.addEventListener('change', () => setContainerSize(mission.mission_id, select.value));
  label.appendChild(select);
  container.appendChild(label);
}

async function setContainerSize(missionId, rawValue) {
  try {
    const res = await fetch(`/api/missions/${missionId}/container_size`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ container_size: rawValue }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not save container size.');
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

async function refreshKnownLocations() {
  try {
    const res = await fetch('/api/known-locations');
    const locations = await res.json();
    const datalist = document.getElementById('known-locations-list');
    datalist.innerHTML = '';
    for (const loc of locations) {
      const opt = document.createElement('option');
      opt.value = loc;
      datalist.appendChild(opt);
    }
  } catch (e) {
    // Known-locations list is a convenience -- fail silently if unreachable.
  }
}

function renderStats(stats) {
  document.getElementById('stat-active').textContent = stats.active_contracts;
  document.getElementById('stat-completed').textContent = stats.completed_contracts;
  document.getElementById('stat-abandoned').textContent = stats.abandoned_contracts;
  document.getElementById('stat-scu').textContent = fmtNumber(stats.completed_scu);
  document.getElementById('stat-reward').textContent = fmtNumber(stats.reward_total);
  document.getElementById('stat-avg').textContent =
    stats.average_reward_per_scu != null ? fmtNumber(Math.round(stats.average_reward_per_scu)) : '—';

  const activeRewardEl = document.getElementById('active-reward-total');
  activeRewardEl.textContent = stats.active_reward_total
    ? `Active contracts reward: ${fmtNumber(stats.active_reward_total)} aUEC`
    : '';
}

function setStatus(status) {
  const el = document.getElementById('watcher-status');
  el.dataset.status = status;
  const text = el.querySelector('.status-text');
  if (status === 'not_configured') {
    text.innerHTML = '<a href="/settings">Set your Game.log path in Settings</a>';
    return;
  }
  const map = { watching: 'Game.log connected', not_found: 'Game.log not found' };
  text.textContent = map[status] || 'Waiting for Star Citizen…';
}

async function refreshAll() {
  try {
    const [missionsRes, statsRes, statusRes] = await Promise.all([
      fetch('/api/missions'),
      fetch('/api/stats'),
      fetch('/api/status'),
    ]);
    missionsData = await missionsRes.json();
    renderMissions();
    renderStats(await statsRes.json());
    const status = await statusRes.json();
    setStatus(status.status);
    refreshKnownLocations();
  } catch (e) {
    setStatus('not_found');
  }
}

function connectStream() {
  const source = new EventSource('/api/stream');
  source.onmessage = (evt) => {
    const payload = JSON.parse(evt.data);
    if (payload.kind === 'status') {
      setStatus(payload.status);
    } else if (payload.kind === 'mission_update') {
      missionsData = payload.missions;
      renderMissions();
      fetch('/api/stats').then(r => r.json()).then(renderStats).catch(() => {});
      refreshKnownLocations();
      if (window.refreshShipCapacity) window.refreshShipCapacity();
    }
  };
}

document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentTab = btn.dataset.tab;
    renderMissions();
  });
});

refreshAll();
connectStream();
