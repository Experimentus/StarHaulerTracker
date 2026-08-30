let allEarningsDays = [];
let earningsSortKey = 'day';
let earningsSortAsc = false;

let allLocations = [];
let locationsSortKey = 'delivered_scu';
let locationsSortAsc = false;
let locationSearchTerm = '';

function fmtNumber(n) {
  if (n === null || n === undefined) return '—';
  return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

function sortRows(list, key, asc) {
  return list.slice().sort((a, b) => {
    let va = a[key];
    let vb = b[key];
    if (va === null || va === undefined) va = typeof vb === 'string' ? '' : -Infinity;
    if (vb === null || vb === undefined) vb = typeof va === 'string' ? '' : -Infinity;
    if (typeof va === 'string' || typeof vb === 'string') {
      const cmp = String(va).localeCompare(String(vb));
      return asc ? cmp : -cmp;
    }
    return asc ? va - vb : vb - va;
  });
}

function renderEarnings() {
  const list = sortRows(allEarningsDays, earningsSortKey, earningsSortAsc);
  const tbody = document.getElementById('history-earnings-table-body');
  tbody.innerHTML = '';
  if (list.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 5;
    td.className = 'empty-state';
    td.textContent = 'No completed contracts yet.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const day of list) {
    const tr = document.createElement('tr');
    const cells = [
      day.day,
      day.contracts_completed,
      `${fmtNumber(day.scu_delivered)} SCU`,
      `${fmtNumber(day.reward_total)} aUEC`,
      day.auec_per_scu != null ? fmtNumber(day.auec_per_scu) : '—',
    ];
    for (const text of cells) {
      const td = document.createElement('td');
      td.textContent = text;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

function renderLocations() {
  const term = locationSearchTerm.trim().toLowerCase();
  let list = allLocations.filter(l => !term || l.location.toLowerCase().includes(term));
  list = sortRows(list, locationsSortKey, locationsSortAsc);
  const tbody = document.getElementById('history-locations-table-body');
  tbody.innerHTML = '';
  if (list.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 3;
    td.className = 'empty-state';
    td.textContent = 'No location data yet.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const loc of list) {
    const tr = document.createElement('tr');
    const cells = [loc.location, `${fmtNumber(loc.delivered_scu)} SCU`, `${fmtNumber(loc.picked_up_scu)} SCU`];
    for (const text of cells) {
      const td = document.createElement('td');
      td.textContent = text;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

async function loadEarnings() {
  try {
    const res = await fetch('/api/history/earnings');
    allEarningsDays = await res.json();
    renderEarnings();
  } catch (e) {
    document.getElementById('history-earnings-table-body').innerHTML =
      '<tr><td colspan="5" class="empty-state">Could not reach the StarHaulerTracker server.</td></tr>';
  }
}

async function loadLocations() {
  try {
    const res = await fetch('/api/history/locations');
    allLocations = await res.json();
    renderLocations();
  } catch (e) {
    document.getElementById('history-locations-table-body').innerHTML =
      '<tr><td colspan="3" class="empty-state">Could not reach the StarHaulerTracker server.</td></tr>';
  }
}

document.getElementById('history-locations-search').addEventListener('input', (e) => {
  locationSearchTerm = e.target.value;
  renderLocations();
});

document.querySelectorAll('.history-earnings-table th[data-sort]').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    earningsSortAsc = earningsSortKey === key ? !earningsSortAsc : true;
    earningsSortKey = key;
    document.querySelectorAll('.history-earnings-table th[data-sort]').forEach(h => h.classList.remove('sort-asc', 'sort-desc'));
    th.classList.add(earningsSortAsc ? 'sort-asc' : 'sort-desc');
    renderEarnings();
  });
});

document.querySelectorAll('.history-locations-table th[data-sort]').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    locationsSortAsc = locationsSortKey === key ? !locationsSortAsc : true;
    locationsSortKey = key;
    document.querySelectorAll('.history-locations-table th[data-sort]').forEach(h => h.classList.remove('sort-asc', 'sort-desc'));
    th.classList.add(locationsSortAsc ? 'sort-asc' : 'sort-desc');
    renderLocations();
  });
});

loadEarnings();
loadLocations();
