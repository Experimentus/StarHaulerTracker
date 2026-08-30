const SHIP_STORAGE_KEY = 'starhaulertracker.cargoLayoutShip';
const CONTRACT_PALETTE = [
  '#4fc3f7', '#66bb6a', '#ab47bc', '#ffa726', '#ef5350',
  '#26a69a', '#ec407a', '#7e57c2', '#d4e157', '#8d6e63',
];

let ships = [];
let selectedShipId = null;
let zones = [];
let manifest = [];
let placements = [];
let footprints = [];
let currentDrag = null;
let contractNumbers = new Map();

function fmtNumber(n) {
  if (n === null || n === undefined) return '—';
  return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

function letterRange(start, end) {
  const out = [];
  for (let c = start.charCodeAt(0); c <= end.charCodeAt(0); c++) out.push(String.fromCharCode(c));
  return out;
}

function boxKey(missionId, objectiveId, boxIndex) {
  return `${missionId}::${objectiveId}::${boxIndex}`;
}

function footprintFor(scu) {
  for (const f of footprints) {
    if (f.scu >= scu) return f;
  }
  return footprints.length ? footprints[footprints.length - 1] : null;
}

function contractColor(missionId) {
  // Colored by contract (mission), not destination/cargo -- in-game, a
  // physical box is bound to the contract it came from, so two different
  // active contracts hauling the same cargo to the same place are still not
  // interchangeable. Coloring by destination would make them look identical
  // and impossible to tell apart once dropped into the grid.
  const key = missionId || '(unknown contract)';
  let hash = 0;
  for (let i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  return CONTRACT_PALETTE[hash % CONTRACT_PALETTE.length];
}

function contractLabel(missionId) {
  const number = contractNumbers.get(missionId);
  return number ? `Contract ${number}` : null;
}

function placementsByKeyMap() {
  const map = new Map();
  for (const p of placements) map.set(boxKey(p.mission_id, p.objective_id, p.box_index), p);
  return map;
}

function manifestByKeyMap() {
  // A cargo_placements row only carries position/mission identity, not
  // cargo/destination/title -- those live on the matching manifest entry
  // and are looked up here so a placed box can still show them.
  const map = new Map();
  for (const box of manifest) map.set(boxKey(box.mission_id, box.objective_id, box.box_index), box);
  return map;
}

function stackHeightMap(excludeKey) {
  const map = new Map();
  for (const p of placements) {
    if (excludeKey && boxKey(p.mission_id, p.objective_id, p.box_index) === excludeKey) continue;
    const fp = footprintFor(p.box_scu);
    if (!fp) continue;
    const top = (p.height_pos || 0) + fp.height;
    // Every cell this placement's footprint actually covers, not just its
    // anchor -- otherwise a new box could be checked against an empty-looking
    // cell that's really covered by the far side of an existing box.
    const lStart = p.length_pos.charCodeAt(0);
    const wStart = p.width_pos.charCodeAt(0);
    for (let dl = 0; dl < fp.length; dl++) {
      for (let dw = 0; dw < fp.width; dw++) {
        const cellKey = `${p.zone_name}|${String.fromCharCode(lStart + dl)}|${String.fromCharCode(wStart + dw)}`;
        map.set(cellKey, Math.max(map.get(cellKey) || 0, top));
      }
    }
  }
  return map;
}

async function loadContractNumbers() {
  // Same numbering as the Dashboard/Delivery Route tab (Contract 1..N over
  // currently active missions, ordered by acceptance) -- fetched
  // independently here since this is a separate page with its own script,
  // not shared state with app.js.
  try {
    const res = await fetch('/api/missions');
    const data = await res.json();
    const active = [...(data.active || [])];
    active.sort((a, b) => new Date(a.accepted_at || 0) - new Date(b.accepted_at || 0));
    contractNumbers = new Map(active.map((m, i) => [m.mission_id, i + 1]));
  } catch (e) {
    // Non-critical -- boxes just fall back to their raw contract title.
  }
}

async function loadShips() {
  try {
    const res = await fetch('/api/cargo-layout/ships');
    ships = await res.json();
    const select = document.getElementById('cargo-ship-select');
    select.innerHTML = '<option value="">Choose a ship&hellip;</option>';
    for (const ship of ships) {
      const opt = document.createElement('option');
      opt.value = ship.id;
      opt.textContent = `${ship.name} (${fmtNumber(ship.cargoCapacity)} SCU)`;
      select.appendChild(opt);
    }
    let saved = null;
    try { saved = localStorage.getItem(SHIP_STORAGE_KEY); } catch (e) { /* ignore */ }
    const initial = saved && ships.some(s => String(s.id) === saved) ? saved : (ships[0] ? String(ships[0].id) : '');
    if (initial) {
      select.value = initial;
      loadShipState(initial);
    }
  } catch (e) {
    setStatus('Could not reach the StarHaulerTracker server.');
  }
}

function setStatus(text) {
  document.getElementById('cargo-layout-status').textContent = text || '';
}

async function loadShipState(shipId) {
  selectedShipId = shipId;
  try {
    localStorage.setItem(SHIP_STORAGE_KEY, shipId);
  } catch (e) { /* ignore */ }
  document.getElementById('cargo-auto-arrange-btn').disabled = true;
  document.getElementById('cargo-clear-all-btn').disabled = true;
  setStatus('Loading&hellip;');
  try {
    await loadContractNumbers();
    const res = await fetch(`/api/cargo-layout/${shipId}`);
    const data = await res.json();
    if (!res.ok) {
      setStatus(data.error || 'Could not load this ship.');
      return;
    }
    zones = data.zones || [];
    manifest = data.manifest || [];
    placements = data.placements || [];
    footprints = data.footprints || [];
    document.getElementById('cargo-auto-arrange-btn').disabled = false;
    document.getElementById('cargo-clear-all-btn').disabled = false;
    setStatus('');
    renderAll();
  } catch (e) {
    setStatus('Could not reach the StarHaulerTracker server.');
  }
}

function renderAll() {
  renderZones();
  renderManifest();
  renderLegend();
}

function renderZones() {
  const container = document.getElementById('cargo-zones');
  container.innerHTML = '';
  if (!zones.length) {
    container.innerHTML = '<p class="empty-state">This ship has no cargo grid defined yet.</p>';
    return;
  }
  const placedByCell = new Map();
  for (const p of placements) {
    const cellKey = `${p.zone_name}|${p.length_pos}|${p.width_pos}`;
    if (!placedByCell.has(cellKey)) placedByCell.set(cellKey, []);
    placedByCell.get(cellKey).push(p);
  }
  const manifestLookup = manifestByKeyMap();

  // Cell size is computed from the panel's actual width, not a fixed
  // pixel value -- a fixed size that looks fine on a wide window forces a
  // horizontal scrollbar on a narrower one (the widest zone here is 20
  // columns). Sized to always fit without scrolling, capped so it doesn't
  // get absurdly large on a very wide window either.
  const headerSize = 24;
  const maxColumns = Math.max(...zones.map(z => letterRange(z.length_start, z.length_end).length));
  const availableWidth = container.clientWidth || 400;
  const cellSize = Math.max(14, Math.min(32, Math.floor((availableWidth - headerSize - 4) / maxColumns)));
  const labelFontSize = Math.max(9, Math.floor(cellSize * 0.4));
  const headerFontSize = Math.max(9, Math.floor(cellSize * 0.35));

  for (const zone of zones) {
    const lengthPositions = letterRange(zone.length_start, zone.length_end);
    const widthPositions = letterRange(zone.width_start, zone.width_end);

    const wrap = document.createElement('div');
    wrap.className = 'cargo-zone';
    const title = document.createElement('h3');
    title.textContent = `${zone.name} — ${lengthPositions.length}×${widthPositions.length}, ${zone.height} SCU high`;
    wrap.appendChild(title);

    const grid = document.createElement('div');
    grid.className = 'cargo-zone-grid';
    grid.style.gridTemplateColumns = `${headerSize}px repeat(${lengthPositions.length}, ${cellSize}px)`;
    grid.style.gridTemplateRows = `${headerSize}px repeat(${widthPositions.length}, ${cellSize}px)`;

    // Every item in this grid gets an explicit grid-column/grid-row --
    // mixing auto-placed items (headers/cells) with explicitly-placed ones
    // (the box overlays below) makes the browser route the auto-placed
    // items around the explicit ones, scattering them to wrong cells. Fully
    // explicit placement for everything avoids that entirely.
    const corner = document.createElement('div');
    corner.style.gridColumn = '1';
    corner.style.gridRow = '1';
    grid.appendChild(corner);
    lengthPositions.forEach((l, i) => {
      const h = document.createElement('div');
      h.className = 'cargo-grid-header';
      h.textContent = l;
      h.style.gridColumn = `${i + 2}`;
      h.style.gridRow = '1';
      h.style.fontSize = `${headerFontSize}px`;
      grid.appendChild(h);
    });
    widthPositions.forEach((w, j) => {
      const rowHeader = document.createElement('div');
      rowHeader.className = 'cargo-grid-header';
      rowHeader.textContent = w;
      rowHeader.style.gridColumn = '1';
      rowHeader.style.gridRow = `${j + 2}`;
      rowHeader.style.fontSize = `${headerFontSize}px`;
      grid.appendChild(rowHeader);
      lengthPositions.forEach((l, i) => {
        const cell = document.createElement('div');
        cell.className = 'cargo-cell';
        cell.dataset.zone = zone.name;
        cell.dataset.length = l;
        cell.dataset.width = w;
        cell.style.gridColumn = `${i + 2}`;
        cell.style.gridRow = `${j + 2}`;
        attachDropTarget(cell, zone, lengthPositions, widthPositions);
        grid.appendChild(cell);
      });
    });

    // Overlay placed boxes on top of the same grid via explicit line placement.
    for (const [cellKey, boxesHere] of placedByCell) {
      const [zoneName, lengthPos, widthPos] = cellKey.split('|');
      if (zoneName !== zone.name) continue;
      const bottomBox = boxesHere.reduce((a, b) => ((a.height_pos || 0) <= (b.height_pos || 0) ? a : b));
      const fp = footprintFor(bottomBox.box_scu);
      if (!fp) continue;
      const lIdx = lengthPositions.indexOf(lengthPos);
      const wIdx = widthPositions.indexOf(widthPos);
      if (lIdx === -1 || wIdx === -1) continue;

      const boxEl = document.createElement('div');
      boxEl.className = 'cargo-box';
      boxEl.style.gridColumn = `${lIdx + 2} / span ${fp.length}`;
      boxEl.style.gridRow = `${wIdx + 2} / span ${fp.width}`;
      // A dropped box visually covers the cell(s) beneath it and would
      // otherwise swallow drop events meant for stacking on top of it --
      // giving it the same drop-target wiring, anchored at its own
      // position, is what lets a second box land on top of this one.
      boxEl.dataset.zone = zone.name;
      boxEl.dataset.length = lengthPos;
      boxEl.dataset.width = widthPos;
      attachDropTarget(boxEl, zone, lengthPositions, widthPositions);

      // One sub-element per stacked box, tallest-first so normal top-to-
      // bottom flex layout matches the real bottom-to-top stack: each
      // band's own contract color and share of the box's area (relative
      // to what's actually stacked here, not the zone's max height) is what
      // makes a mixed stack readable at a glance -- one box always fills
      // the whole cell, two split it evenly in half, three in thirds, and
      // so on, instead of leaving unfilled space for height headroom that
      // isn't relevant to "what's in this stack".
      const topToBottom = boxesHere.slice().sort((a, b) => (b.height_pos || 0) - (a.height_pos || 0));
      const stackFootprints = topToBottom.map(box => footprintFor(box.box_scu)).filter(Boolean);
      const totalStackHeight = stackFootprints.reduce((sum, fp) => sum + fp.height, 0) || 1;
      for (const box of topToBottom) {
        const layerFp = footprintFor(box.box_scu);
        if (!layerFp) continue;
        const meta = manifestLookup.get(boxKey(box.mission_id, box.objective_id, box.box_index)) || {};
        const layer = document.createElement('div');
        layer.className = 'cargo-box-layer';
        layer.style.flexBasis = `${(layerFp.height / totalStackHeight) * 100}%`;
        layer.style.background = contractColor(box.mission_id);
        layer.style.fontSize = `${labelFontSize}px`;
        layer.draggable = true;
        const label = contractLabel(box.mission_id) || meta.display_title || box.mission_id;
        layer.title = `${label} — ${meta.cargo || 'Cargo'} — ${meta.destination || '(unknown destination)'} — ${box.box_scu} SCU`;
        layer.textContent = box.box_scu;
        layer.addEventListener('dragstart', (e) => {
          currentDrag = { mission_id: box.mission_id, objective_id: box.objective_id, box_index: box.box_index, box_scu: box.box_scu };
          e.dataTransfer.effectAllowed = 'move';
        });
        layer.addEventListener('dragend', () => { currentDrag = null; renderZones(); });
        layer.addEventListener('click', (e) => {
          e.stopPropagation();
          unplaceBox(box.mission_id, box.objective_id, box.box_index);
        });
        boxEl.appendChild(layer);
      }
      grid.appendChild(boxEl);
    }

    wrap.appendChild(grid);
    container.appendChild(wrap);
  }
}

function wouldFit(zone, lengthPositions, widthPositions, lIdx, wIdx, footprint, stackMap) {
  if (lIdx + footprint.length > lengthPositions.length) return false;
  if (wIdx + footprint.width > widthPositions.length) return false;
  let base = 0;
  for (let dl = 0; dl < footprint.length; dl++) {
    for (let dw = 0; dw < footprint.width; dw++) {
      const cellKey = `${zone.name}|${lengthPositions[lIdx + dl]}|${widthPositions[wIdx + dw]}`;
      base = Math.max(base, stackMap.get(cellKey) || 0);
    }
  }
  return base + footprint.height <= zone.height;
}

function attachDropTarget(cell, zone, lengthPositions, widthPositions) {
  cell.addEventListener('dragover', (e) => {
    if (!currentDrag) return;
    e.preventDefault();
    // Without this, the browser defaults to a "not allowed" cursor for the
    // whole drag regardless of whether the drop would actually succeed --
    // the drop-ok/drop-bad cell highlighting is the real fit indicator.
    e.dataTransfer.dropEffect = 'move';
    const fp = footprintFor(currentDrag.box_scu);
    if (!fp) return;
    // Recomputed on every hover (not captured once at render time) so the
    // box currently being dragged is always excluded from its own occupied
    // cells -- otherwise a box dragged back over itself, or onto a
    // different stack, would be checked against stale occupancy.
    const excludeKey = boxKey(currentDrag.mission_id, currentDrag.objective_id, currentDrag.box_index);
    const liveStackMap = stackHeightMap(excludeKey);
    const lIdx = lengthPositions.indexOf(cell.dataset.length);
    const wIdx = widthPositions.indexOf(cell.dataset.width);
    const ok = wouldFit(zone, lengthPositions, widthPositions, lIdx, wIdx, fp, liveStackMap);
    cell.classList.toggle('drop-ok', ok);
    cell.classList.toggle('drop-bad', !ok);
  });
  cell.addEventListener('dragleave', () => {
    cell.classList.remove('drop-ok', 'drop-bad');
  });
  cell.addEventListener('drop', async (e) => {
    e.preventDefault();
    cell.classList.remove('drop-ok', 'drop-bad');
    if (!currentDrag) return;
    await placeBox(currentDrag, zone.name, cell.dataset.length, cell.dataset.width);
    currentDrag = null;
  });
}

async function placeBox(box, zoneName, lengthPos, widthPos) {
  try {
    const res = await fetch(`/api/cargo-layout/${selectedShipId}/place`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mission_id: box.mission_id,
        objective_id: box.objective_id,
        box_index: box.box_index,
        box_scu: box.box_scu,
        zone_name: zoneName,
        length_pos: lengthPos,
        width_pos: widthPos,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.error || 'Could not place this box there.');
      return;
    }
    await loadShipState(selectedShipId);
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

async function unplaceBox(missionId, objectiveId, boxIndex) {
  try {
    const res = await fetch(`/api/cargo-layout/${selectedShipId}/unplace`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mission_id: missionId, objective_id: objectiveId, box_index: boxIndex }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not remove this box.');
      return;
    }
    await loadShipState(selectedShipId);
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

async function autoArrange() {
  try {
    const res = await fetch(`/api/cargo-layout/${selectedShipId}/auto-arrange`, { method: 'POST' });
    const data = await res.json();
    if (!res.ok) {
      alert(data.error || 'Could not auto-arrange.');
      return;
    }
    if (data.unplaced_count) {
      setStatus(`${data.unplaced_count} box(es) didn't fit and were left unplaced.`);
    } else {
      setStatus('');
    }
    await loadShipState(selectedShipId);
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

async function clearAll() {
  if (!confirm('Remove every placed box from this ship\'s cargo grid?')) return;
  try {
    const res = await fetch(`/api/cargo-layout/${selectedShipId}/clear`, { method: 'POST' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      alert(err.error || 'Could not clear the cargo grid.');
      return;
    }
    setStatus('');
    await loadShipState(selectedShipId);
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

function renderManifest() {
  const placedKeys = placementsByKeyMap();
  const shipments = new Map();
  for (const box of manifest) {
    if (placedKeys.has(boxKey(box.mission_id, box.objective_id, box.box_index))) continue;
    const shipmentKey = `${box.mission_id}::${box.objective_id}`;
    if (!shipments.has(shipmentKey)) shipments.set(shipmentKey, { meta: box, boxes: [] });
    shipments.get(shipmentKey).boxes.push(box);
  }

  const container = document.getElementById('cargo-unplaced-list');
  container.innerHTML = '';
  container.addEventListener('dragover', (e) => {
    if (!currentDrag) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
  });
  container.addEventListener('drop', async (e) => {
    e.preventDefault();
    if (!currentDrag) return;
    await unplaceBox(currentDrag.mission_id, currentDrag.objective_id, currentDrag.box_index);
    currentDrag = null;
  });

  if (shipments.size === 0) {
    container.innerHTML = '<p class="empty-state">No unplaced cargo.</p>';
    return;
  }

  for (const { meta, boxes } of shipments.values()) {
    const group = document.createElement('div');
    group.className = 'cargo-shipment';

    const header = document.createElement('div');
    header.className = 'cargo-shipment-header';
    const dot = document.createElement('span');
    dot.className = 'cargo-color-dot';
    dot.style.background = contractColor(meta.mission_id);
    header.appendChild(dot);
    const label = document.createElement('span');
    const contractTag = contractLabel(meta.mission_id) || meta.display_title || meta.mission_id;
    label.textContent = `${contractTag} — ${meta.cargo || 'Cargo'} — ${meta.destination || '(unknown destination)'}`;
    header.appendChild(label);
    group.appendChild(header);

    const chips = document.createElement('div');
    chips.className = 'cargo-chip-row';
    for (const box of boxes) {
      const chip = document.createElement('div');
      chip.className = 'cargo-box-chip';
      chip.style.background = contractColor(box.mission_id);
      chip.textContent = `${box.box_scu} SCU`;
      chip.draggable = true;
      chip.addEventListener('dragstart', (e) => {
        currentDrag = { mission_id: box.mission_id, objective_id: box.objective_id, box_index: box.box_index, box_scu: box.box_scu };
        e.dataTransfer.effectAllowed = 'move';
      });
      chip.addEventListener('dragend', () => { currentDrag = null; renderZones(); });
      chips.appendChild(chip);
    }
    group.appendChild(chips);
    container.appendChild(group);
  }
}

function renderLegend() {
  // One row per contract (not per destination/shipment) -- that's the
  // actual grouping the box color reflects, so a multi-destination
  // contract's several shipments share one legend row, not several
  // identical-looking ones.
  const contracts = new Map();
  for (const box of manifest) {
    if (!contracts.has(box.mission_id)) contracts.set(box.mission_id, box.display_title || box.mission_id);
  }
  const legend = document.getElementById('cargo-legend');
  legend.innerHTML = '';
  const entries = Array.from(contracts.entries()).sort((a, b) => {
    const na = contractNumbers.get(a[0]) ?? Infinity;
    const nb = contractNumbers.get(b[0]) ?? Infinity;
    return na - nb;
  });
  for (const [missionId, title] of entries) {
    const li = document.createElement('li');
    const dot = document.createElement('span');
    dot.className = 'cargo-color-dot';
    dot.style.background = contractColor(missionId);
    li.appendChild(dot);
    const label = contractLabel(missionId);
    li.appendChild(document.createTextNode(label ? `${label} — ${title}` : title));
    legend.appendChild(li);
  }
}

document.getElementById('cargo-ship-select').addEventListener('change', (e) => {
  if (e.target.value) loadShipState(e.target.value);
});
document.getElementById('cargo-auto-arrange-btn').addEventListener('click', autoArrange);
document.getElementById('cargo-clear-all-btn').addEventListener('click', clearAll);

let resizeTimer = null;
window.addEventListener('resize', () => {
  // Cell size depends on the panel's current width -- re-render (debounced)
  // so resizing the window never leaves a stale size that scrolls.
  if (!zones.length) return;
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(renderZones, 150);
});

loadShips();
