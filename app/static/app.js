// Copy-to-clipboard buttons: <button data-copy-target="element-id">
document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-copy-target]");
    if (!button) return;
    var target = document.getElementById(button.getAttribute("data-copy-target"));
    if (!target || !navigator.clipboard) return;
    navigator.clipboard.writeText(target.textContent.trim()).then(function () {
        var original = button.textContent;
        button.textContent = "تم النسخ ✓";
        setTimeout(function () { button.textContent = original; }, 1800);
    });
});

// Stock index filter: <input id="stock-filter"> hides rows of #stock-table that do not match.
(function () {
    var input = document.getElementById("stock-filter");
    var table = document.getElementById("stock-table");
    if (!input || !table) return;
    var rows = table.querySelectorAll("tbody tr");
    var none = document.getElementById("no-match");
    input.addEventListener("input", function () {
        var q = input.value.trim().toLowerCase();
        var shown = 0;
        rows.forEach(function (row) {
            var match = !q || row.getAttribute("data-search").indexOf(q) !== -1;
            row.hidden = !match;
            if (match) shown++;
        });
        if (none) none.hidden = shown !== 0;
    });
})();
