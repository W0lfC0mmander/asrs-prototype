// Drag-and-drop file pickers
document.querySelectorAll('.drop').forEach(function (zone) {
  var input = zone.querySelector('input[type=file]'), label = zone.querySelector('.name');
  function show() { label.textContent = input.files.length ? input.files[0].name : ''; }
  input.addEventListener('change', show);
  ['dragenter', 'dragover'].forEach(function (e) { zone.addEventListener(e, function (ev) { ev.preventDefault(); zone.classList.add('over'); }); });
  ['dragleave', 'drop'].forEach(function (e) { zone.addEventListener(e, function (ev) { ev.preventDefault(); zone.classList.remove('over'); }); });
  zone.addEventListener('drop', function (ev) { if (ev.dataTransfer.files.length) { input.files = ev.dataTransfer.files; show(); } });
});
// Disable submit buttons after click so a slow upload is not sent twice
document.querySelectorAll('form[data-upload]').forEach(function (f) {
  f.addEventListener('submit', function () {
    var b = f.querySelector('button[type=submit]'); if (b) { b.disabled = true; b.textContent = 'Uploading…'; }
  });
});
// Filter chips on the results table
var chips = document.querySelectorAll('.filters button');
chips.forEach(function (chip) {
  chip.addEventListener('click', function () {
    chips.forEach(function (c) { c.setAttribute('aria-pressed', c === chip); });
    var want = chip.dataset.filter;
    document.querySelectorAll('tbody tr[data-state]').forEach(function (tr) {
      tr.hidden = want !== 'all' && tr.dataset.state !== want;
    });
  });
});
// Keyboard shortcuts on the review page: P = present, A = absent
var rv = document.querySelector('[data-review]');
if (rv) document.addEventListener('keydown', function (e) {
  if (e.target.matches('input,textarea,select') || e.ctrlKey || e.metaKey || e.altKey) return;
  var k = e.key.toLowerCase(), btn = k === 'p' ? rv.querySelector('[value=PRESENT_CONFIRMED]') : k === 'a' ? rv.querySelector('[value=ABSENT]') : null;
  if (btn) { e.preventDefault(); btn.click(); }
});
