(() => {
  const root = document.documentElement;
  const themeButton = document.querySelector("[data-theme-toggle]");

  if (themeButton) {
    const scheme = window.matchMedia("(prefers-color-scheme: dark)");
    const isDark = () =>
      root.dataset.theme === "dark" ||
      (!root.dataset.theme && scheme.matches);

    const syncTheme = () => {
      themeButton.setAttribute("aria-pressed", String(isDark()));
    };

    themeButton.hidden = false;
    syncTheme();
    themeButton.addEventListener("click", () => {
      const next = isDark() ? "light" : "dark";
      root.dataset.theme = next;
      try {
        localStorage.setItem("pluginconverter-theme", next);
      } catch (_error) {
        // The toggle still works for this page when storage is unavailable.
      }
      syncTheme();
    });
    if (typeof scheme.addEventListener === "function") {
      scheme.addEventListener("change", syncTheme);
    }
  }

  const canvas = document.querySelector("[data-matrix]");
  if (!canvas) return;

  const toggle = canvas.parentElement.querySelector("[data-matrix-toggle]");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const glyphs = {
    " ": ["   ", "   ", "   ", "   ", "   ", "   ", "   "],
    "C": [" ####", "#    ", "#    ", "#    ", "#    ", "#    ", " ####"],
    "E": ["#####", "#    ", "#    ", "#### ", "#    ", "#    ", "#####"],
    "G": [" ####", "#    ", "#    ", "#  ##", "#   #", "#   #", " ####"],
    "I": ["#####", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", "#####"],
    "L": ["#    ", "#    ", "#    ", "#    ", "#    ", "#    ", "#####"],
    "N": ["#   #", "##  #", "# # #", "#  ##", "#   #", "#   #", "#   #"],
    "O": [" ### ", "#   #", "#   #", "#   #", "#   #", "#   #", " ### "],
    "P": ["#### ", "#   #", "#   #", "#### ", "#    ", "#    ", "#    "],
    "R": ["#### ", "#   #", "#   #", "#### ", "# #  ", "#  # ", "#   #"],
    "T": ["#####", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", "#####"],
    "U": ["#   #", "#   #", "#   #", "#   #", "#   #", "#   #", " ### "],
    "V": ["#   #", "#   #", "#   #", "#   #", "#   #", " # # ", "  #  "],
  };
  const message = "PLUGIN CONVERTER";
  const glyphRows = 7;
  const context = canvas.getContext("2d");
  if (!context) {
    canvas.classList.add("is-fallback");
    return;
  }

  let scale = 1;
  let gap = 1;
  let textColumns = 0;
  let textCells = [];
  let cell = 4;
  let columns = 0;
  let matrixRows = 0;
  let originX = 0;
  let originY = 0;
  let frameId = 0;
  let running = !reducedMotion.matches;
  let start = performance.now();
  let pausedAt = 0;
  let ink = "#171812";
  let accent = "#b53a21";

  const palette = () => {
    const styles = getComputedStyle(root);
    ink = styles.getPropertyValue("--ink").trim() || ink;
    accent = styles.getPropertyValue("--accent").trim() || accent;
  };

  const noise = (x, y) => {
    const value = Math.abs(Math.sin((x + 1) * 12.9898 + (y + 1) * 78.233) * 43758.5453);
    return value - Math.floor(value);
  };

  const setText = (nextScale, nextGap) => {
    scale = nextScale;
    gap = nextGap;
    textCells = [];
    let x = 0;
    for (const character of message) {
      const rows = glyphs[character];
      const width = rows[0].length;
      rows.forEach((values, row) => {
        [...values].forEach((value, column) => {
          if (value !== "#") return;
          for (let dy = 0; dy < scale; dy += 1) {
            for (let dx = 0; dx < scale; dx += 1) {
              textCells.push([x + column * scale + dx, row * scale + dy]);
            }
          }
        });
      });
      x += width * scale + gap;
    }
    textColumns = x - gap;
  };

  const resize = () => {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    context.setTransform(ratio, 0, 0, ratio, 0, 0);

    const nextScale = width >= 760 ? 2 : 1;
    setText(nextScale, nextScale === 2 ? 2 : 1);
    const textHeight = glyphRows * scale;
    cell = Math.max(
      scale === 1 ? 3 : 2,
      Math.min(
        10,
        Math.floor(Math.min((width - 28) / (textColumns + 8), (height - 24) / textHeight)),
      ),
    );
    columns = Math.ceil(width / cell);
    matrixRows = Math.ceil(height / cell);
    originX = (width - textColumns * cell) / 2;
    originY = (height - textHeight * cell) / 2;
    palette();
  };

  const draw = (now) => {
    const elapsed = running ? (now - start) / 1000 : pausedAt / 1000;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    context.clearRect(0, 0, width, height);
    const scan = (elapsed * 20) % (columns + 12) - 6;
    const secondScan = (elapsed * 11 + columns * 0.55) % (columns + 12) - 6;

    for (let row = 0; row < matrixRows; row += 1) {
      for (let column = 0; column < columns; column += 1) {
        const random = noise(column, row);
        const wave = Math.exp(-Math.pow((column - scan) / 3.4, 2));
        const secondWave = Math.exp(-Math.pow((column - secondScan) / 6.5, 2));
        if (random < 0.17 + wave * 0.18 + secondWave * 0.08) {
          context.globalAlpha = 0.045 + random * 0.12 + wave * 0.2 + secondWave * 0.09;
          context.fillStyle = ink;
          context.fillRect(column * cell, row * cell, cell - 1, cell - 1);
        }
      }
    }

    const textX = originX / cell;
    textCells.forEach(([column, row]) => {
      const distance = Math.abs(column + textX - scan);
      const wave = Math.exp(-Math.pow(distance / 4.6, 2));
      context.globalAlpha = 0.7 + wave * 0.3;
      context.fillStyle = accent;
      context.fillRect(
        Math.round(originX + column * cell),
        Math.round(originY + row * cell),
        cell - 1,
        cell - 1,
      );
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
    if (reducedMotion.matches) {
      running = false;
      pausedAt = 0;
      if (toggle) toggle.hidden = true;
      if (frameId) window.cancelAnimationFrame(frameId);
      frameId = 0;
      draw(performance.now());
      return;
    }
    if (toggle) {
      toggle.hidden = false;
      toggle.textContent = running ? toggle.dataset.pauseLabel : toggle.dataset.playLabel;
      toggle.setAttribute("aria-pressed", String(!running));
    }
    if (running && !frameId) {
      frameId = window.requestAnimationFrame(tick);
    }
  };

  if (toggle) {
    toggle.addEventListener("click", () => {
      running = !running;
      if (running) {
        start = performance.now() - pausedAt;
        frameId = window.requestAnimationFrame(tick);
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
    }).observe(canvas);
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
