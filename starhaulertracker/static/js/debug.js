function addDebugRow(entry) {
  const body = document.getElementById('debug-body');
  const emptyRow = body.querySelector('.empty-state');
  if (emptyRow) emptyRow.closest('tr').remove();

  const tr = document.createElement('tr');
  const cells = [entry.time, entry.label, entry.mission_id, entry.objective_id || ''];
  for (const value of cells) {
    const td = document.createElement('td');
    td.textContent = value;
    tr.appendChild(td);
  }
  tr.children[2].classList.add('mono');
  tr.children[3].classList.add('mono');
  body.prepend(tr);

  while (body.children.length > 300) {
    body.removeChild(body.lastChild);
  }
}

const source = new EventSource('/api/stream');
source.onmessage = (evt) => {
  const payload = JSON.parse(evt.data);
  if (payload.kind === 'mission_update' && payload.event) {
    addDebugRow(payload.event);
  }
};
