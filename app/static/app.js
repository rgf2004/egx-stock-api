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
