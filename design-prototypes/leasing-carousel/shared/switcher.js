/* Keys 1-3 switch concepts. Inside index.html's frame, forward them to the parent; opened on its own,
 * go to the sibling concept folder. Never fires while typing in a field. */
(function () {
  "use strict";
  var DIRS = ["c1-swiss", "c2-runway", "c3-filmstrip"];
  document.addEventListener("keydown", function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    var t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    var i = ["1", "2", "3"].indexOf(e.key);
    if (i < 0) return;
    e.preventDefault();
    if (window.parent !== window) window.parent.postMessage({ concept: i + 1 }, "*");
    else location.href = "../" + DIRS[i] + "/index.html" + location.search;
  });
})();
