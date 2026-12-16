(() => {
  const root = document.documentElement;
  const button = document.querySelector("[data-theme-toggle]");
  if (button) {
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
  }

  const matrix = document.querySelector("[data-matrix]");
  if (!matrix) return;

  const toggle = matrix.parentElement.querySelector("[data-matrix-toggle]");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const glyphs = {
    " ": ["   ", "   ", "   ", "   ", "   ", "   ", "   "],
    "C": ["####", "#   ", "#   ", "#   ", "#   ", "#   ", "####"],
    "L": ["#   ", "#   ", "#   ", "#   ", "#   ", "#   ", "####"],
    "A": [" ### ", "#   #", "#   #", "#####", "#   #", "#   #", "#   #"],
    "P": ["#### ", "#   #", "#   #", "#### ", "#    ", "#    ", "#    "],
    "V": ["#   #", "#   #", "#   #", "#   #", "#   #", " # # ", "  #  "],
    "S": [" ####", "#    ", "#    ", " ### ", "    #", "    #", "#### "],
    "T": ["#####", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", "  #  "],
    "3": ["#### ", "    #", "    #", " ### ", "    #", "    #", "#### "],
    "→": ["   # ", "  ## ", "#####", "  ## ", "   # ", "     ", "     "],
  };
  const message = "CLAP → VST3";
  const text = [...message];
  const rows = 7;
  const textColumns = text.reduce((total, character) => total + glyphs[character][0].length + 1, 0) - 1;
  const context = matrix.getContext("2d");
  if (!context) {
    matrix.classList.add("is-fallback");
    return;
  }

  let cell = 4;
  let originX = 0;
  let originY = 0;
  let columns = 0;
  let matrixRows = 0;
  let running = !reducedMotion.matches;
  let frameId = 0;
  let start = performance.now();
  let pausedAt = 0;
  let ink = "#171812";
  let accent = "#b53a21";

  const palette = () => {
    const styles = getComputedStyle(root);
    ink = styles.getPropertyValue("--ink").trim() || ink;
    accent = styles.getPropertyValue("--accent").trim() || accent;
  };

  const squash = (x, y) => {
    if (x < 0 || x >= columns || y < 0 || y >= matrixRows) return "";
    const value = Math.abs(Math.sin((x + 1) * 12.9898 + (y + 1) * 78.233) * 43758.5453);
    return value - Math.floor(value);
  };

  const resize = () => {
    const width = matrix.clientWidth;
    const height = matrix.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    matrix.width = Math.max(1, Math.round(width * ratio));
    matrix.height = Math.max(1, Math.round(height * ratio));
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    cell = Math.max(3, Math.min(10, Math.floor(Math.min((width - 32) / (textColumns + 8), (height - 18) / rows))));
    columns = Math.ceil(width / cell);
    matrixRows = Math.ceil(height / cell);
    originX = (width - textColumns * cell) / 2;
    originY = (height - rows * cell) / 2;
    palette();
  };

  const textCells = new Set();
  text.forEach((character, index) => {
    const rowsForCharacter = glyphs[character];
    const offset = text.slice(0, index).reduce(
      (total, previous) => total + glyphs[previous][0].length + 1, 0);
    rowsForCharacter.forEach((values, row) => {
      [...values].forEach((value, column) => {
        if (value === "#") textCells.add(`${offset + column},${row}`);
      });
    });
  });

  const draw = (now) => {
    const elapsed = running ? (now - start) / 1000 : pausedAt / 1000;
    const width = matrix.clientWidth;
    const height = matrix.clientHeight;
    context.clearRect(0, 0, width, height);
    const scan = (elapsed * 20) % (columns + 12) - 6;

    for (let row = 0; row < matrixRows; row += 1) {
      for (let column = 0; column < columns; column += 1) {
        const noise = squash(column, row);
        const wave = Math.exp(-Math.pow((column - scan) / 3.2, 2));
        if (noise < 0.15 + wave * 0.18) {
          context.globalAlpha = 0.05 + noise * 0.13 + wave * 0.18;
          context.fillStyle = ink;
          context.fillRect(column * cell, row * cell, cell - 1, cell - 1);
        }
      }
    }

    const textX = originX / cell;
    textCells.forEach((key) => {
      const [column, row] = key.split(",").map(Number);
      const distance = Math.abs(column + textX - scan);
      const wave = Math.exp(-Math.pow(distance / 4.2, 2));
      const x = originX + column * cell;
      const y = originY + row * cell;
      context.globalAlpha = 0.72 + wave * 0.28;
      context.fillStyle = accent;
      context.fillRect(Math.round(x), Math.round(y), cell - 1, cell - 1);
    });
    context.globalAlpha = 1;
  };

  const tick = (now) => {
    if (!running) {
      draw(now);
      return;
    }
    draw(now);
    frameId = window.requestAnimationFrame(tick);
  };

  const syncMotion = () => {
    const canMove = !reducedMotion.matches;
    if (!canMove) {
      running = false;
      pausedAt = 0;
      if (toggle) toggle.hidden = true;
      if (frameId) window.cancelAnimationFrame(frameId);
      draw(performance.now());
      return;
    }
    if (toggle) {
      toggle.hidden = false;
      toggle.textContent = running ? toggle.dataset.pauseLabel : toggle.dataset.playLabel;
      toggle.setAttribute("aria-pressed", String(!running));
    }
    if (running) {
      start = performance.now() - pausedAt;
      if (!frameId) frameId = window.requestAnimationFrame(tick);
    }
  };

  if (toggle) {
    toggle.addEventListener("click", () => {
      running = !running;
      if (running) {
        start = performance.now() - pausedAt;
        if (!frameId) frameId = window.requestAnimationFrame(tick);
      } else {
        pausedAt = performance.now() - start;
        window.cancelAnimationFrame(frameId);
        frameId = 0;
        draw(performance.now());
      }
      toggle.textContent = running ? toggle.dataset.pauseLabel : toggle.dataset.playLabel;
      toggle.setAttribute("aria-pressed", String(!running));
    });
  }

  resize();
  syncMotion();
  if (typeof MutationObserver === "function") {
    new MutationObserver(() => {
      palette();
      draw(performance.now());
    }).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
  }
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(() => {
      resize();
      draw(performance.now());
    }).observe(matrix);
  } else {
    window.addEventListener("resize", () => {
      resize();
      draw(performance.now());
    });
  }
  if (typeof reducedMotion.addEventListener === "function") {
    reducedMotion.addEventListener("change", syncMotion);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (frameId) window.cancelAnimationFrame(frameId);
      frameId = 0;
    } else if (running) {
      start = performance.now() - pausedAt;
      frameId = window.requestAnimationFrame(tick);
    }
  });
})();
