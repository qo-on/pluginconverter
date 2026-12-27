// Rain pixel effect adapted from Dubias (github.com/Ikaleio/dubias) - Copyright (c) 2026 xqy2006 - MIT License.
// Full notice: assets/THIRD-PARTY-DUBIAS.txt. The hero background is a 2D port of the Dubias rain shader,
// drawn once at four brightness levels (0.25, 0.5, 0.75, 1) as a stable hero texture.
(() => {
  "use strict";

  const root = document.documentElement;
  root.classList.add("js");

  // rain-core:start
  // Pure port of the Dubias rain shader. row 0 is the top row of the canvas.
  // quantized=true keeps the shader's steps(20) time step for the reference vectors.
  const fract = (value) => value - Math.floor(value);
  const mod = (value, divisor) => value - divisor * Math.floor(value / divisor);
  const step = (edge, value) => (value < edge ? 0 : 1);
  function hash(px, py, seed) {
    let a = fract((px + seed) * 0.1031);
    let b = fract((py + seed) * 0.1031);
    let c = a;
    const d = a * (b + 33.33) + b * (c + 33.33) + c * (a + 33.33);
    a += d;
    b += d;
    c += d;
    return fract((a + b) * c);
  }
  function rainValue(col, row, cols, rows, time, seed, quantized = true) {
    const t = quantized ? Math.floor(time * 20) / 20 : Math.max(0, time);
    const h = hash(col, 7, seed);
    const len = 3 + Math.floor(hash(col, 11, seed) * 8);
    const span = rows + len * 2;
    const travel = t * (5 + h * 9) + h * 50;
    const d = mod(travel, span) - len - row;
    const active = step(0.45, hash(col, Math.floor(travel / span), seed));
    const trail = step(0, d) * step(d, len) * (1 - d / (len + 1));
    const k = Math.floor(t * 9);
    const glyph = step(0.3, hash(col + k * 3, (rows - 1 - row) + k, seed));
    const lead = step(0, d) * (1 - step(1, d));
    return Math.min(Math.max(active * Math.max(trail * trail * glyph * 0.8, lead), 0), 1);
  }
  // rain-core:end

  // Four lit brightness states plus off. Each cell snaps to the nearest level so the
  // matrix reads as a stepped LED grid while the trails still move continuously.
  const LEVELS = [0, 0.25, 0.5, 0.75, 1];
  const clamp01 = (value) => Math.min(1, Math.max(0, value));
  function quantizeLevel(value) {
    return LEVELS[Math.round(clamp01(value) * 4)];
  }

  const parseColor = (value, fallback) => {
    const text = String(value || "").trim();
    let match = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(text);
    if (match) {
      let digits = match[1];
      if (digits.length === 3) digits = digits.split("").map((part) => part + part).join("");
      return [parseInt(digits.slice(0, 2), 16), parseInt(digits.slice(2, 4), 16), parseInt(digits.slice(4, 6), 16)];
    }
    match = /^rgba?\(([^)]+)\)$/i.exec(text);
    if (match) {
      const parts = match[1].split(",").map((part) => parseFloat(part));
      if (parts.length >= 3) return [parts[0], parts[1], parts[2]];
    }
    return fallback;
  };

  function initTheme() {
    const button = document.querySelector("[data-theme-toggle]");
    if (!button) return;
    const meta = document.querySelector('meta[name="theme-color"]');
    const sync = () => {
      const dark = root.dataset.theme === "dark";
      button.hidden = false;
      button.setAttribute("aria-pressed", String(dark));
      if (meta) meta.setAttribute("content", dark ? "#14130F" : "#F2EFE6");
    };
    sync();
    button.addEventListener("click", () => {
      const next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try {
        localStorage.setItem("pluginconverter-theme", next);
      } catch (error) {
        // The toggle still works for this page when storage is unavailable.
      }
      sync();
    });
  }

  function initMenu() {
    const menu = document.querySelector("details.menu");
    if (!menu) return;
    menu.addEventListener("click", (event) => {
      if (event.target.closest("a")) menu.open = false;
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && menu.open) {
        menu.open = false;
        const summary = menu.querySelector("summary");
        if (summary) summary.focus();
      }
    });
  }

  function initMatrix() {
    const canvas = document.querySelector("[data-matrix-canvas]");
    const host = canvas ? canvas.closest(".hero") : null;
    if (!canvas || !host) return;
    const context = canvas.getContext("2d");
    if (!context) return;

    const STILL_TIME = 3.7;
    const RATE = 0.9;
    const BASE_ALPHA = 0.55;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const seed = 31;

    let cols = 0;
    let rows = 0;
    let pixel = 4;
    let levels = null;
    let fill = [];
    let ink = [23, 21, 15];
    let frame = 0;
    let lastTime = 0;
    let elapsed = 0;

    const readInk = () => {
      ink = parseColor(getComputedStyle(root).getPropertyValue("--ink"), ink);
      fill = LEVELS.map((level) => `rgba(${ink[0]}, ${ink[1]}, ${ink[2]}, ${level * BASE_ALPHA})`);
    };

    const draw = (time) => {
      if (!levels) return;
      let index = 0;
      for (let row = 0; row < rows; row += 1) {
        for (let col = 0; col < cols; col += 1, index += 1) {
          levels[index] = Math.round(quantizeLevel(rainValue(col, row, cols, rows, time, seed, false)) * 4);
        }
      }
      context.clearRect(0, 0, canvas.width, canvas.height);
      for (let brightness = 1; brightness <= 4; brightness += 1) {
        let cursor = 0;
        let open = false;
        context.fillStyle = fill[brightness];
        for (let row = 0; row < rows; row += 1) {
          for (let col = 0; col < cols; col += 1, cursor += 1) {
            if (levels[cursor] !== brightness) continue;
            if (!open) {
              context.beginPath();
              open = true;
            }
            context.rect(col * pixel, row * pixel, pixel, pixel);
          }
        }
        if (open) context.fill();
      }
    };

    const build = () => {
      const width = host.clientWidth;
      const height = host.clientHeight;
      if (!width || !height) return;
      const cell = width >= 620 ? 4 : 3;
      const ratio = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
      pixel = Math.max(2, Math.round(cell * ratio));
      cols = Math.max(24, Math.ceil(width / cell));
      rows = Math.max(8, Math.ceil(height / cell));
      canvas.width = cols * pixel;
      canvas.height = rows * pixel;
      canvas.style.width = `${cols * cell}px`;
      canvas.style.height = `${rows * cell}px`;
      levels = new Uint8Array(cols * rows);
      readInk();
      draw(reducedMotion.matches ? STILL_TIME : elapsed);
    };

    build();
    const tick = (now) => {
      frame = 0;
      if (reducedMotion.matches || document.hidden) return;
      if (!lastTime) lastTime = now;
      elapsed += Math.min(0.1, (now - lastTime) / 1000) * RATE;
      lastTime = now;
      draw(elapsed);
      frame = requestAnimationFrame(tick);
    };

    const start = () => {
      if (reducedMotion.matches || document.hidden || frame) return;
      lastTime = 0;
      frame = requestAnimationFrame(tick);
    };

    const stop = () => {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      lastTime = 0;
    };

    new ResizeObserver(build).observe(host);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stop(); else start();
    });
    const onMotionChange = () => {
      if (reducedMotion.matches) {
        stop();
        draw(STILL_TIME);
      } else {
        start();
      }
    };
    if (typeof reducedMotion.addEventListener === "function") {
      reducedMotion.addEventListener("change", onMotionChange);
    }
    if (reducedMotion.matches) draw(STILL_TIME); else start();

    new MutationObserver(() => {
      readInk();
      draw(reducedMotion.matches ? STILL_TIME : elapsed);
    }).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
  }

  function initHandoff() {
    const stage = document.querySelector("[data-handoff-stage]");
    if (!stage) return;
    const scene = stage.querySelector("[data-handoff-scene]");
    const source = stage.querySelector("[data-handoff-source-file]");
    const target = stage.querySelector("[data-handoff-target-file]");
    const drop = stage.querySelector("[data-handoff-drop]");
    const ghost = stage.querySelector("[data-handoff-ghost]");
    const replay = stage.querySelector("[data-handoff-replay]");
    if (!scene || !source || !target || !drop || !ghost) return;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

    const position = (element) => {
      const sceneRect = scene.getBoundingClientRect();
      const rect = element.getBoundingClientRect();
      return {
        x: Math.round(rect.left + rect.width / 2 - sceneRect.left - ghost.offsetWidth / 2),
        y: Math.round(rect.top + rect.height / 2 - sceneRect.top - ghost.offsetHeight / 2),
      };
    };

    const layout = () => {
      const sourcePoint = position(source);
      const targetPoint = position(target);
      const dropPoint = position(drop);
      const sceneRect = scene.getBoundingClientRect();
      const arcX = Math.round((sourcePoint.x + targetPoint.x) / 2);
      const arcY = Math.round(Math.min(sourcePoint.y, targetPoint.y) - Math.max(12, sceneRect.height * 0.07));
      const targetLift = {
        x: Math.round(targetPoint.x + sceneRect.width * 0.01),
        y: Math.round(targetPoint.y - sceneRect.height * 0.015),
      };
      const midDropX = Math.round((targetPoint.x + dropPoint.x) / 2);
      const midDropY = Math.round((targetPoint.y + dropPoint.y) / 2 - Math.max(8, sceneRect.height * 0.03));
      const values = {
        "--hx0": `${sourcePoint.x}px`,
        "--hy0": `${sourcePoint.y}px`,
        "--hx1": `${arcX}px`,
        "--hy1": `${arcY}px`,
        "--hx2": `${targetPoint.x}px`,
        "--hy2": `${targetPoint.y}px`,
        "--hx3": `${targetLift.x}px`,
        "--hy3": `${targetLift.y}px`,
        "--hx4": `${midDropX}px`,
        "--hy4": `${midDropY}px`,
        "--hx5": `${dropPoint.x}px`,
        "--hy5": `${dropPoint.y}px`,
      };
      for (const [name, value] of Object.entries(values)) stage.style.setProperty(name, value);
    };

    let finishTimer = 0;
    let started = false;

    const play = () => {
      if (reducedMotion.matches) {
        stage.classList.remove("is-running");
        stage.classList.remove("is-armed");
        return;
      }
      layout();
      window.clearTimeout(finishTimer);
      stage.classList.remove("is-running");
      stage.classList.add("is-armed");
      // Force a reflow so the replay restarts the CSS animation reliably.
      void stage.offsetWidth;
      stage.classList.add("is-running");
      if (replay) {
        replay.hidden = false;
        replay.disabled = true;
      }
      finishTimer = window.setTimeout(() => {
        stage.classList.remove("is-running");
        stage.classList.remove("is-armed");
        if (replay) replay.disabled = false;
      }, 7400);
    };

    layout();
    if (!reducedMotion.matches) stage.classList.add("is-armed");
    if (replay) {
      replay.hidden = true;
      replay.addEventListener("click", play);
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(layout).catch(() => {});
    }
    window.addEventListener("resize", layout);
    if (typeof ResizeObserver === "function") {
      new ResizeObserver(() => {
        layout();
        if (stage.classList.contains("is-running")) play();
      }).observe(scene);
    }
    if (typeof reducedMotion.addEventListener === "function") {
      reducedMotion.addEventListener("change", () => {
        if (reducedMotion.matches) {
          stage.classList.remove("is-running");
          stage.classList.remove("is-armed");
          if (replay) replay.hidden = true;
        } else {
          play();
        }
      });
    }
    if (typeof IntersectionObserver === "function") {
      const observer = new IntersectionObserver((entries) => {
        const entry = entries[0];
        if (entry && entry.isIntersecting && !started && !reducedMotion.matches) {
          started = true;
          play();
          observer.disconnect();
        }
      }, { threshold: 0.3 });
      observer.observe(stage);
    } else if (!reducedMotion.matches) {
      play();
    }
  }

  initTheme();
  initMenu();
  initMatrix();
  initHandoff();
})();
