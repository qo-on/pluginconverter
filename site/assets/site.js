(() => {
  const root = document.documentElement;
  const button = document.querySelector("[data-theme-toggle]");
  if (!button) return;

  const scheme = window.matchMedia("(prefers-color-scheme: dark)");
  const isDark = () =>
    root.dataset.theme === "dark" ||
    (!root.dataset.theme && scheme.matches);

  const sync = () => {
    button.setAttribute("aria-pressed", String(isDark()));
  };

  button.hidden = false;
  sync();

  button.addEventListener("click", () => {
    const next = isDark() ? "light" : "dark";
    root.dataset.theme = next;
    try {
      localStorage.setItem("pluginconverter-theme", next);
    } catch (_error) {
      // The toggle still works for this page if storage is unavailable.
    }
    sync();
  });

  if (typeof scheme.addEventListener === "function") {
    scheme.addEventListener("change", sync);
  }
})();
