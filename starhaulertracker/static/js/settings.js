document.getElementById('detect-log-path-btn').addEventListener('click', async () => {
  const btn = document.getElementById('detect-log-path-btn');
  const input = document.getElementById('log-path-input');
  btn.disabled = true;
  btn.textContent = 'Searching…';
  try {
    const res = await fetch('/api/detect-log-path');
    const data = await res.json();
    if (data.log_path) {
      input.value = data.log_path;
    } else {
      alert("Couldn't find Star Citizen automatically. Enter the path to your Game.log manually.");
    }
  } catch (e) {
    alert('Could not reach the StarHaulerTracker server.');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Auto-detect';
  }
});
