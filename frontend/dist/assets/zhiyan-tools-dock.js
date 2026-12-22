(function () {
  function build() {
    const widgets = ["zy-theme-switch", "zy-model-switch", "zy-voice-switch"]
      .map(id => document.getElementById(id));
    if (widgets.some(widget => !widget)) return;

    const dock = document.createElement("div");
    dock.id = "zy-tools-dock";
    dock.innerHTML = '<div id="zy-tools-items" hidden></div>' +
      '<button id="zy-tools-toggle" type="button" aria-label="快捷工具" ' +
      'aria-controls="zy-tools-items" aria-expanded="false" title="快捷工具">🐾</button>';
    const items = dock.querySelector("#zy-tools-items");
    const toggle = dock.querySelector("#zy-tools-toggle");
    items.append(...widgets);
    document.body.append(dock);

    function setOpen(open) {
      items.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
    }

    toggle.addEventListener("click", () => setOpen(items.hidden));
    items.addEventListener("click", event => {
      const clicked = event.target.closest("#zy-ts-toggle, #zy-ms-toggle, #zyv-toggle");
      if (!clicked) return;
      for (const widget of widgets) {
        if (widget.contains(clicked) || !widget.classList.contains("open")) continue;
        widget.querySelector("#zy-ts-toggle, #zy-ms-toggle, #zyv-toggle").click();
      }
    }, true);
    document.addEventListener("click", event => {
      if (!dock.contains(event.target)) setOpen(false);
    });
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape" || items.hidden) return;
      setOpen(false);
      toggle.focus();
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
  else build();
})();
