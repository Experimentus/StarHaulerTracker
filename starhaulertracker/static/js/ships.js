let allShips = [];
let bankBalance = null;
let sortKey = 'cargoCapacity';
let sortAsc = false;
let searchTerm = '';
let haulersOnly = false;

function fmtNumber(n) {
  if (n === null || n === undefined) return '—';
  return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

function getFilteredSortedShips() {
  const term = searchTerm.trim().toLowerCase();
  let list = allShips.filter(s => {
    if (haulersOnly && s.cargoCapacity <= 0) return false;
    if (!term) return true;
    return s.name.toLowerCase().includes(term) || (s.manufacturer || '').toLowerCase().includes(term);
  });

  list = list.slice().sort((a, b) => {
    let va = a[sortKey];
    let vb = b[sortKey];
    if (sortKey === 'status') {
      va = affordabilityRank(a);
      vb = affordabilityRank(b);
    }
    if (va === null || va === undefined) va = sortKey === 'name' || sortKey === 'manufacturer' ? '' : Infinity;
    if (vb === null || vb === undefined) vb = sortKey === 'name' || sortKey === 'manufacturer' ? '' : Infinity;
    if (typeof va === 'string') {
      const cmp = va.localeCompare(vb);
      return sortAsc ? cmp : -cmp;
    }
    return sortAsc ? va - vb : vb - va;
  });

  return list;
}

function affordabilityRank(ship) {
  if (ship.price == null) return 2; // unknown price, sorts after "need to save"
  if (bankBalance == null) return 2;
  return bankBalance >= ship.price ? 0 : 1; // affordable first, then need-to-save, then unknown
}

function renderStatusCell(ship) {
  if (ship.price == null) {
    return { text: 'Price unknown', cls: 'ship-status-unknown' };
  }
  if (bankBalance == null) {
    return { text: 'Enter wallet balance', cls: 'ship-status-unknown' };
  }
  if (bankBalance >= ship.price) {
    return { text: '✓ Affordable', cls: 'ship-status-affordable' };
  }
  const shortfall = ship.price - bankBalance;
  return { text: `Need ${fmtNumber(shortfall)} more`, cls: 'ship-status-need' };
}

function render() {
  const list = getFilteredSortedShips();
  const tbody = document.getElementById('ships-table-body');
  tbody.innerHTML = '';

  if (list.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 5;
    td.className = 'empty-state';
    td.textContent = 'No ships match your search.';
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  for (const ship of list) {
    const tr = document.createElement('tr');
    const status = renderStatusCell(ship);

    const cells = [
      ship.name,
      ship.manufacturer || '—',
      `${fmtNumber(ship.cargoCapacity)} SCU`,
      ship.price != null ? `${fmtNumber(ship.price)} aUEC` : 'Unknown',
    ];
    for (const text of cells) {
      const td = document.createElement('td');
      td.textContent = text;
      tr.appendChild(td);
    }
    const statusTd = document.createElement('td');
    statusTd.textContent = status.text;
    statusTd.className = status.cls;
    tr.appendChild(statusTd);

    tbody.appendChild(tr);
  }

  renderStats(list);
}

function renderStats(list) {
  document.getElementById('stat-ships-total').textContent = list.length;

  const affordable = list.filter(s => s.price != null && bankBalance != null && bankBalance >= s.price);
  document.getElementById('stat-ships-affordable').textContent = bankBalance == null ? '—' : affordable.length;

  const lockedWithPrice = list
    .filter(s => s.price != null && (bankBalance == null || bankBalance < s.price))
    .sort((a, b) => a.price - b.price);
  const cheapestEl = document.getElementById('stat-ships-cheapest-locked');
  if (lockedWithPrice.length === 0) {
    cheapestEl.textContent = '—';
  } else {
    cheapestEl.textContent = `${lockedWithPrice[0].name} (${fmtNumber(lockedWithPrice[0].price)})`;
  }
}

async function loadShips() {
  try {
    const res = await fetch('/api/ships');
    allShips = await res.json();
    render();
  } catch (e) {
    document.getElementById('ships-table-body').innerHTML =
      '<tr><td colspan="5" class="empty-state">Could not reach the StarHaulerTracker server.</td></tr>';
  }
}

async function loadBankBalance() {
  try {
    const res = await fetch('/api/bank-balance');
    const data = await res.json();
    bankBalance = data.bank_balance;
    const input = document.getElementById('bank-balance-input');
    if (bankBalance != null) input.value = fmtNumber(bankBalance);
    render();
  } catch (e) {
    // Non-critical -- ships table still renders without affordability info.
  }
}

async function saveBankBalance() {
  const input = document.getElementById('bank-balance-input');
  try {
    const res = await fetch('/api/bank-balance', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bank_balance: input.value }),
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.error || 'Could not save wallet balance.');
      return;
    }
    bankBalance = data.bank_balance;
    if (bankBalance != null) input.value = fmtNumber(bankBalance);
    render();
    if (window.refreshBankBalance) window.refreshBankBalance();
    const confirm = document.getElementById('bank-balance-saved');
    confirm.hidden = false;
    setTimeout(() => { confirm.hidden = true; }, 2000);
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  }
}

document.getElementById('bank-balance-save-btn').addEventListener('click', saveBankBalance);
document.getElementById('bank-balance-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') saveBankBalance();
});

document.getElementById('ships-search').addEventListener('input', (e) => {
  searchTerm = e.target.value;
  render();
});
document.getElementById('ships-haulers-only').addEventListener('change', (e) => {
  haulersOnly = e.target.checked;
  render();
});

document.querySelectorAll('.ships-table th[data-sort]').forEach(th => {
  th.addEventListener('click', () => {
    const key = th.dataset.sort;
    if (sortKey === key) {
      sortAsc = !sortAsc;
    } else {
      sortKey = key;
      sortAsc = true;
    }
    document.querySelectorAll('.ships-table th[data-sort]').forEach(h => h.classList.remove('sort-asc', 'sort-desc'));
    th.classList.add(sortAsc ? 'sort-asc' : 'sort-desc');
    render();
  });
});

loadShips();
loadBankBalance();
