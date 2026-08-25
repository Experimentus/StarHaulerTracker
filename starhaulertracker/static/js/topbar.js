(function () {
  const SHIP_STORAGE_KEY = 'starhaulertracker.selectedShip';
  const REFRESH_INTERVAL_MS = 15000;

  const select = document.getElementById('ship-select');
  const readout = document.getElementById('ship-capacity-readout');
  if (!select || !readout) return;

  let ships = [];
  let usedScu = 0;

  function fmtNumber(n) {
    if (n === null || n === undefined) return '0';
    return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  function render() {
    const shipName = select.value;
    const ship = ships.find(s => s.name === shipName);
    if (!ship) {
      readout.textContent = '—';
      readout.classList.remove('over-capacity');
      return;
    }
    readout.textContent = `${fmtNumber(usedScu)} / ${fmtNumber(ship.cargoCapacity)} SCU`;
    readout.classList.toggle('over-capacity', usedScu > ship.cargoCapacity);
  }

  async function loadShips() {
    try {
      const res = await fetch('/api/ships');
      const allShips = await res.json();
      // The picker is for choosing a hauler to check cargo space against --
      // fighters/ground vehicles (0 SCU) from the full ships.json list
      // would just be dead weight here.
      ships = allShips.filter(s => s.cargoCapacity > 0);
      select.innerHTML = '<option value="">Ship&hellip;</option>';
      for (const ship of ships) {
        const opt = document.createElement('option');
        opt.value = ship.name;
        opt.textContent = `${ship.name} (${fmtNumber(ship.cargoCapacity)} SCU)`;
        select.appendChild(opt);
      }
      const saved = localStorage.getItem(SHIP_STORAGE_KEY);
      if (saved && ships.some(s => s.name === saved)) {
        select.value = saved;
      }
      render();
    } catch (e) {
      // Ship list is a convenience widget -- fail silently if unreachable.
    }
  }

  async function loadCargoLoad() {
    try {
      const res = await fetch('/api/cargo-load');
      const data = await res.json();
      usedScu = data.used_scu || 0;
      render();
    } catch (e) {
      // Same as above -- non-critical.
    }
  }

  select.addEventListener('change', () => {
    try {
      localStorage.setItem(SHIP_STORAGE_KEY, select.value);
    } catch (e) {
      // localStorage can be unavailable (private browsing etc.) -- fine to skip.
    }
    render();
  });

  loadShips();
  loadCargoLoad();
  setInterval(loadCargoLoad, REFRESH_INTERVAL_MS);

  // Exposed so the dashboard's SSE handler can trigger an immediate refresh
  // on mission updates, instead of waiting for the next poll.
  window.refreshShipCapacity = loadCargoLoad;
})();
