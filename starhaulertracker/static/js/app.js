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
  if (currentTab === 'delivery-route') return; // rendered separately, see renderDeliveryRoute()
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

// --- Delivery route tab: computed route across active-contract stops ---

function stopSummary(stop) {
  // Reuses the same contractNumbers map the mission cards use (computed in
  // computeContractNumbers() from missionsData.active) so a stop here always
  // matches the "Contract N" label shown on that contract's card.
  const number = contractNumbers.get(stop.mission_id);
  const label = number ? `Contract ${number}` : (stop.display_title || '(untitled contract)');
  const cargoPart = stop.cargo
    ? `${stop.cargo}${stop.total_scu != null ? ` (${fmtNumber(stop.total_scu)} SCU)` : ''}`
    : (stop.total_scu != null ? `${fmtNumber(stop.total_scu)} SCU` : null);
  return cargoPart ? `${label} — ${cargoPart}` : label;
}

const ROUTE_END_STORAGE_KEY = 'starhaulertracker.selectedEndLocation';

function getStoredStartLocation() {
  try { return localStorage.getItem('starhaulertracker.selectedStartLocation') || ''; } catch (e) { return ''; }
}

function getStoredEndLocation() {
  try { return localStorage.getItem(ROUTE_END_STORAGE_KEY) || ''; } catch (e) { return ''; }
}

function setStoredEndLocation(value) {
  try { localStorage.setItem(ROUTE_END_STORAGE_KEY, value); } catch (e) { /* ignore */ }
}

function updateRouteStartReadout() {
  const readout = document.getElementById('route-start-readout');
  const start = getStoredStartLocation();
  readout.textContent = start ? `Starting from: ${start}` : 'Choose a start location in the top bar first.';
}

let routePoints = [];

async function loadDeliveryRoutePoints() {
  updateRouteStartReadout();
  if (routePoints.length) return;
  const endSelect = document.getElementById('route-end-select');
  try {
    const res = await fetch('/api/delivery-route/points');
    routePoints = await res.json();
    endSelect.innerHTML = '';
    const fastestOption = document.createElement('option');
    fastestOption.value = '';
    fastestOption.textContent = 'Fastest (no fixed end)';
    endSelect.appendChild(fastestOption);
    for (const point of routePoints) {
      const option = document.createElement('option');
      option.value = point;
      option.textContent = point;
      endSelect.appendChild(option);
    }
    const savedEnd = getStoredEndLocation();
    if (savedEnd && routePoints.includes(savedEnd)) {
      endSelect.value = savedEnd;
    }
  } catch (e) {
    document.getElementById('route-result').innerHTML =
      '<p class="empty-state">Could not reach the StarHaulerTracker server.</p>';
  }
}

// The top bar's start-location picker (shared with the ship picker, see
// topbar.js) notifies here so the readout and tab stay in sync if it's
// changed while the Delivery Route tab is open.
window.onStartLocationChanged = () => {
  if (currentTab === 'delivery-route') updateRouteStartReadout();
};

function renderRouteResult(route) {
  const container = document.getElementById('route-result');
  container.innerHTML = '';

  if (route.unreachable && route.unreachable.length) {
    const warning = document.createElement('p');
    warning.className = 'route-unreachable-warning';
    warning.textContent =
      `No known distance for: ${route.unreachable.join(', ')} — left out of the route below.`;
    container.appendChild(warning);
  }

  if (!route.order || route.order.length === 0) {
    const p = document.createElement('p');
    p.className = 'empty-state';
    p.textContent = 'No route could be calculated between these points.';
    container.appendChild(p);
    return;
  }

  if (!route.exact) {
    const note = document.createElement('p');
    note.className = 'route-heuristic-note';
    note.textContent =
      'Too many stops for an exact solve — this route uses a nearest-neighbor approximation and may not be the shortest possible.';
    container.appendChild(note);
  }

  const list = document.createElement('ol');
  list.className = 'route-stop-list';
  let running = 0;
  const legByTo = new Map(route.legs.map(leg => [leg.to, leg]));
  // Only a genuine round trip (start === end) revisits a location -- in that
  // case alone, a pickup belongs to the departure visit and a delivery to
  // the return visit, so each is only shown once. Any other route shows
  // everything at a location's single visit.
  const isRoundTrip = route.order.length > 1 && route.order[0] === route.order[route.order.length - 1];

  route.order.forEach((location, i) => {
    const li = document.createElement('li');
    li.className = 'route-stop';

    const header = document.createElement('div');
    header.className = 'route-stop-header';
    const nameSpan = document.createElement('span');
    nameSpan.className = 'route-stop-name';
    nameSpan.textContent = location;
    header.appendChild(nameSpan);

    if (i > 0) {
      const leg = legByTo.get(location);
      if (leg) {
        running += leg.distance;
        const distSpan = document.createElement('span');
        distSpan.className = 'route-stop-distance';
        distSpan.textContent = `+${leg.distance.toFixed(2)} ${route.unit} (${running.toFixed(2)} ${route.unit} total)`;
        header.appendChild(distSpan);
      }
    }
    li.appendChild(header);

    const allStops = route.stops[location] || [];
    const isFirst = i === 0;
    const isLast = i === route.order.length - 1;
    let stops = allStops;
    if (isFirst && isRoundTrip) stops = stops.filter(s => s.objective_type !== 'delivery');
    if (isLast && isRoundTrip) stops = stops.filter(s => s.objective_type !== 'pickup');
    if (stops && stops.length) {
      const contractsDiv = document.createElement('div');
      contractsDiv.className = 'route-stop-contracts';
      for (const stop of stops) {
        const line = document.createElement('div');
        const typeSpan = document.createElement('span');
        typeSpan.className = `route-stop-type route-stop-type-${stop.objective_type}`;
        typeSpan.textContent = stop.objective_type === 'delivery' ? 'Delivery' : 'Pickup';
        line.appendChild(typeSpan);
        line.appendChild(document.createTextNode(` ${stopSummary(stop)}`));
        contractsDiv.appendChild(line);
      }
      li.appendChild(contractsDiv);
    }

    list.appendChild(li);
  });
  container.appendChild(list);

  const totalP = document.createElement('p');
  totalP.className = 'route-total';
  totalP.textContent = route.total_distance != null
    ? `Total distance: ${route.total_distance.toFixed(2)} ${route.unit}`
    : 'Total distance unknown.';
  container.appendChild(totalP);
}

async function calculateRoute() {
  const start = getStoredStartLocation();
  const end = document.getElementById('route-end-select').value;
  const container = document.getElementById('route-result');
  if (!start) {
    container.innerHTML = '<p class="empty-state">Choose a start location in the top bar first.</p>';
    return;
  }
  container.innerHTML = '<p class="empty-state">Calculating&hellip;</p>';
  try {
    const res = await fetch('/api/delivery-route', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start, end: end || null }),
    });
    const route = await res.json();
    if (!res.ok) {
      container.innerHTML = `<p class="empty-state">${route.error || 'Could not calculate a route.'}</p>`;
      return;
    }
    renderRouteResult(route);
  } catch (e) {
    container.innerHTML = '<p class="empty-state">Could not reach the StarHaulerTracker server.</p>';
  }
}

document.getElementById('route-calculate-btn').addEventListener('click', calculateRoute);
document.getElementById('route-end-select').addEventListener('change', (e) => {
  setStoredEndLocation(e.target.value);
});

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

function suggestedCargo(mission, objectiveType) {
  // Only safe when the mission has exactly one (non-skipped) Pickup and one
  // Dropoff -- then there's no ambiguity about which cargo goes with which,
  // so the other side's cargo name (once known) can be suggested here too.
  const objectives = (mission.objectives || []).filter(o => !o.skipped);
  const pickups = objectives.filter(o => o.objective_type === 'Pickup');
  const dropoffs = objectives.filter(o => o.objective_type !== 'Pickup');
  if (pickups.length !== 1 || dropoffs.length !== 1) return null;
  const other = objectiveType === 'Pickup' ? dropoffs[0] : pickups[0];
  return other.cargo || null;
}

function appendObjectiveCheck(container, completed) {
  const check = document.createElement('span');
  check.className = completed ? 'objective-check objective-check-done' : 'objective-check objective-check-pending';
  check.textContent = completed ? '✓' : '◇';
  container.appendChild(check);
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
    appendObjectiveCheck(mainLine, objective.status === 'Completed');
    const cargoSuffix = objective.cargo ? ` — ${objective.cargo}` : '';
    const scuSuffix = objective.total_scu != null ? `  ${fmtNumber(objective.total_scu)} SCU` : '';
    mainLine.appendChild(document.createTextNode(`${objective.destination || 'Pickup'}${cargoSuffix}${scuSuffix}`));
  }
  li.appendChild(mainLine);

  if (objective.skipped) {
    appendUnskipButton(li, missionId, objective.objective_id);
    return;
  }
  const suggestion = objective.destination ? null : suggestedPickupLocation(mission);
  const cargoSuggestion = objective.cargo ? null : suggestedCargo(mission, 'Pickup');
  appendEditButton(li, li, objective, missionId, objective.destination ? 'Edit' : 'Set location', suggestion, cargoSuggestion);
  appendSkipButton(li, missionId, objective.objective_id, 'a bugged Pyro contract where all cargo lands at the last pickup');
}

function buildDeliveryRow(li, objective, mission) {
  li.innerHTML = '';
  li.classList.toggle('skipped', !!objective.skipped);

  const mainLine = document.createElement('div');
  if (objective.skipped) {
    mainLine.textContent = '⊘ Skipped';
  } else {
    appendObjectiveCheck(mainLine, objective.status === 'Completed');
    const scu = objective.total_scu != null ? `${fmtNumber(objective.total_scu)} SCU` : '';
    const dest = objective.destination || '(unknown destination)';
    const cargoPrefix = objective.cargo ? `${objective.cargo} — ` : '';
    mainLine.appendChild(document.createTextNode(`${cargoPrefix}${dest}  ${scu}`));
  }
  li.appendChild(mainLine);

  if (objective.skipped) {
    appendUnskipButton(li, mission.mission_id, objective.objective_id);
    return;
  }

  appendBreakdownLine(li, boxBreakdownText(objective.total_scu, mission.container_size));
  const actions = document.createElement('div');
  actions.className = 'delivery-actions';
  const cargoSuggestion = objective.cargo ? null : suggestedCargo(mission, 'Dropoff');
  appendEditButton(actions, li, objective, mission.mission_id, objective.destination ? 'Edit' : 'Add station', null, cargoSuggestion);
  appendSkipButton(actions, mission.mission_id, objective.objective_id, "you don't intend to complete this delivery (e.g. only chasing partial rep)");
  li.appendChild(actions);
}

function appendEditButton(buttonContainer, targetLi, objective, missionId, label, suggestion, cargoSuggestion) {
  const editBtn = document.createElement('button');
  editBtn.type = 'button';
  editBtn.className = 'link-btn objective-edit-btn';
  editBtn.textContent = label;
  editBtn.addEventListener('click', () => showLocationInput(targetLi, objective, missionId, suggestion, cargoSuggestion));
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

function showLocationInput(li, objective, missionId, suggestion, cargoSuggestion) {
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

  // Cargo name is offered on both pickups and dropoffs: Game.log never names
  // what's picked up at a given station at all, so for pickups this is a
  // purely manual note the player enters for their own reference (never
  // affects SCU totals/breakdowns, which only ever come from dropoffs).
  const cargoInput = document.createElement('input');
  cargoInput.type = 'text';
  cargoInput.className = 'objective-cargo-input';
  cargoInput.setAttribute('list', 'known-cargo-list');
  cargoInput.placeholder = 'Cargo (optional)';
  cargoInput.value = objective.cargo || cargoSuggestion || '';
  if (!objective.cargo && cargoSuggestion) {
    cargoInput.title = 'Suggested from this mission\'s only other pickup/delivery — confirm with Save, or edit it first';
    cargoInput.classList.add('suggested');
  }

  // SCU is offered on pickups too, same reasoning as cargo above: purely a
  // manual note (e.g. "50 SCU picked up here"), stored on the objective but
  // deliberately excluded from the mission's total_scu so it's never added
  // on top of the matching dropoff's own SCU (see
  // _recompute_mission_cargo_totals).
  const scuInput = document.createElement('input');
  scuInput.type = 'number';
  scuInput.className = 'objective-scu-input';
  scuInput.placeholder = 'SCU';
  scuInput.min = '0';
  scuInput.value = objective.total_scu != null ? objective.total_scu : '';

  const doSave = () => saveObjectiveLocation(
    missionId,
    objective.objective_id,
    locationInput.value,
    cargoInput.value,
    scuInput.value,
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
  row.appendChild(cargoInput);
  row.appendChild(scuInput);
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

function decomposeIntoStandardBoxes(scu) {
  // There is no such thing as e.g. a "3 SCU" container in-game -- break a
  // leftover amount down into real standard sizes (largest-first) instead
  // of reporting a box size that doesn't actually exist.
  const sizes = [...STANDARD_CONTAINER_SIZES].sort((a, b) => b - a);
  const boxes = [];
  let remaining = scu;
  for (const size of sizes) {
    while (remaining >= size) {
      boxes.push(size);
      remaining -= size;
    }
  }
  return boxes;
}

function boxBreakdownText(totalScu, containerSize) {
  if (!totalScu || !containerSize) return '';
  const fullBoxes = Math.floor(totalScu / containerSize);
  const remainder = totalScu % containerSize;
  const parts = [];
  if (fullBoxes > 0) parts.push(`${fullBoxes}×${containerSize} SCU`);
  for (const size of decomposeIntoStandardBoxes(remainder)) parts.push(`${size} SCU`);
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

async function refreshKnownCargo() {
  try {
    const res = await fetch('/api/known-cargo');
    const cargoNames = await res.json();
    const datalist = document.getElementById('known-cargo-list');
    datalist.innerHTML = '';
    for (const name of cargoNames) {
      const opt = document.createElement('option');
      opt.value = name;
      datalist.appendChild(opt);
    }
  } catch (e) {
    // Known-cargo list is a convenience -- fail silently if unreachable.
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
    refreshKnownCargo();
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
      if (window.refreshBankBalance) window.refreshBankBalance();
    }
  };
}

document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    currentTab = btn.dataset.tab;
    const isDeliveryRoute = currentTab === 'delivery-route';
    grid.hidden = isDeliveryRoute;
    document.getElementById('locations-dashboard').hidden = !isDeliveryRoute;
    if (isDeliveryRoute) {
      loadDeliveryRoutePoints().then(() => {
        if (getStoredStartLocation()) calculateRoute();
      });
    } else {
      renderMissions();
    }
  });
});

refreshAll();
connectStream();
