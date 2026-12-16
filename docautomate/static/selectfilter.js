// Lists that follow another choice (a job follows the employer, a worker list follows the search).
// <option hidden> does NOT hide an option in Safari on Mac and iPhone: there every option left in a <select>
// is on screen (greyed when disabled). So the list must HOLD only what applies. filterOptions keeps every option
// the page was loaded with and puts back only those that pass `keep`; the empty "—" option always stays.
// The current choice stays when it passes, else the list falls back to "—". Flat lists only (no <optgroup>).
// Returns the options shown (without "—").
window.filterOptions = function (sel, keep) {
  if (!sel._allOptions) sel._allOptions = Array.prototype.slice.call(sel.options);
  var was = sel.value, shown = [], keepWas = false;
  while (sel.firstChild) sel.removeChild(sel.firstChild);
  sel._allOptions.forEach(function (o) {
    if (o.value && !keep(o)) return;
    o.hidden = false; o.disabled = false;
    sel.appendChild(o);
    if (o.value) shown.push(o);
    if (o.value === was) keepWas = true;
  });
  sel.value = keepWas ? was : '';
  return shown;
};
