/* WebParts | Browser helpers with no external dependencies. */
window.WebParts = (() => {
  "use strict";

  // Share the pointer lifecycle across tap, joystick, and swipe.
  function trackPointers(element, { accept, start, move, end }) {
    const pointers = new Map();

    function finish(event, cancelled) {
      const start = pointers.get(event.pointerId);
      if (!start) return;
      pointers.delete(event.pointerId);
      end(event, start, cancelled);
    }

    function clear() {
      for (const start of pointers.values()) {
        pointers.delete(start.pointerId);
        if (element.hasPointerCapture(start.pointerId)) {
          element.releasePointerCapture(start.pointerId);
        }
        end(start, start, true);
      }
    }

    function onDown(event) {
      if (event.button !== 0 || pointers.has(event.pointerId)) return;
      if (accept && !accept(event)) return;
      pointers.set(event.pointerId, event);
      try {
        element.setPointerCapture(event.pointerId);
      } catch (error) {
        // Synthetic or already-ended pointers may not be capturable.
        if (error.name !== "NotFoundError") throw error;
      }
      if (start) start(event);
    }

    const handlers = {
      pointerdown: onDown,
      pointermove(event) {
        const start = pointers.get(event.pointerId);
        if (start && move) move(event, start);
      },
      pointerup: event => finish(event, false),
      pointercancel: event => finish(event, true),
      lostpointercapture: event => finish(event, true)
    };

    function onVisibility() {
      if (document.hidden) clear();
    }

    for (const [type, handler] of Object.entries(handlers)) {
      element.addEventListener(type, handler);
    }
    window.addEventListener("blur", clear);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      for (const [type, handler] of Object.entries(handlers)) {
        element.removeEventListener(type, handler);
      }
      window.removeEventListener("blur", clear);
      document.removeEventListener("visibilitychange", onVisibility);
      clear();
    };
  }

  function onTap(element, callback, { distance = 12, duration = 350 } = {}) {
    const moved = new Set();
    return trackPointers(element, {
      move(event, start) {
        if (Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) > distance) {
          moved.add(event.pointerId);
        }
      },
      end(event, start, cancelled) {
        if (moved.delete(event.pointerId) || cancelled) return;
        if (event.timeStamp - start.timeStamp > duration) return;
        if (Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) > distance) return;
        callback(event);
      }
    });
  }

  function createJoystick(element, { radius = 40, deadZone = 0.15, onChange } = {}) {
    if (!Number.isFinite(radius) || radius <= 0 || !(deadZone >= 0 && deadZone < 1)) {
      throw new RangeError("Joystick requires radius > 0 and 0 <= deadZone < 1");
    }

    let state = { x: 0, y: 0, pointerId: null };
    let centerX;
    let centerY;

    function update(event) {
      const dx = event.clientX - centerX;
      const dy = event.clientY - centerY;
      const distance = Math.hypot(dx, dy);
      const strength = Math.max(0, (Math.min(distance / radius, 1) - deadZone) / (1 - deadZone));
      state = {
        x: strength ? dx / distance * strength : 0,
        y: strength ? dy / distance * strength : 0,
        pointerId: event.pointerId
      };
      if (onChange) onChange({ ...state });
    }

    const destroy = trackPointers(element, {
      accept: () => state.pointerId === null,
      start(event) {
        const rect = element.getBoundingClientRect();
        centerX = rect.left + rect.width / 2;
        centerY = rect.top + rect.height / 2;
        update(event);
      },
      move: update,
      end() {
        state = { x: 0, y: 0, pointerId: null };
        if (onChange) onChange({ ...state });
      }
    });

    return {
      get state() { return { ...state }; },
      destroy
    };
  }

  function createKeyboard({ codes, target = window, preventDefault = false } = {}) {
    const allowed = codes && new Set(codes);
    const pressed = new Set();

    function onDown(event) {
      if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      const element = event.target;
      if (element && (element.isContentEditable ||
          (element.closest && element.closest("input, textarea, select, button, a[href]")))) return;
      if (allowed && !allowed.has(event.code)) return;
      if (allowed && preventDefault) event.preventDefault();
      pressed.add(event.code);
    }

    function onUp(event) {
      pressed.delete(event.code);
    }

    function clear() {
      pressed.clear();
    }

    function onVisibility() {
      if (document.hidden) clear();
    }

    target.addEventListener("keydown", onDown);
    window.addEventListener("keyup", onUp, true);
    window.addEventListener("blur", clear);
    document.addEventListener("visibilitychange", onVisibility);
    return {
      isDown: code => pressed.has(code),
      destroy() {
        target.removeEventListener("keydown", onDown);
        window.removeEventListener("keyup", onUp, true);
        window.removeEventListener("blur", clear);
        document.removeEventListener("visibilitychange", onVisibility);
        clear();
      }
    };
  }

  function createStore(key, defaults, { delay = 250, validate = () => true, onError } = {}) {
    if (typeof key !== "string" || !key) throw new TypeError("A storage key is required");

    function report(error) {
      if (onError) onError(error);
    }

    function serialize(value) {
      const json = JSON.stringify(value);
      if (json === undefined || !validate(JSON.parse(json))) {
        throw new TypeError("Invalid storage value");
      }
      return json;
    }

    const initial = serialize(defaults);
    let current = initial;
    let dirty = false;
    let timer;
    let destroyed = false;

    try {
      const saved = window.localStorage.getItem(key);
      if (saved !== null) current = serialize(JSON.parse(saved));
    } catch (error) {
      report(error);
    }

    function get() {
      return JSON.parse(current);
    }

    function flush() {
      clearTimeout(timer);
      if (!dirty) return true;
      try {
        window.localStorage.setItem(key, current);
        dirty = false;
        return true;
      } catch (error) {
        report(error);
        return false;
      }
    }

    function onVisibility() {
      if (document.hidden) flush();
    }

    function set(value) {
      if (destroyed) throw new Error("Store has been destroyed");
      current = serialize(value);
      dirty = true;
      clearTimeout(timer);
      if (delay !== null) timer = setTimeout(flush, delay);
      return get();
    }

    if (delay !== null) {
      window.addEventListener("pagehide", flush);
      document.addEventListener("visibilitychange", onVisibility);
    }
    return {
      get,
      set,
      update: change => set(change(get())),
      reset: () => set(JSON.parse(initial)),
      flush,
      destroy() {
        destroyed = true;
        window.removeEventListener("pagehide", flush);
        document.removeEventListener("visibilitychange", onVisibility);
        return flush();
      }
    };
  }

  function createCanvas(canvas, { maxDpr = 3, maxDelta = 0.05 } = {}) {
    if (!Number.isFinite(maxDpr) || maxDpr <= 0 || !Number.isFinite(maxDelta) || maxDelta < 0) {
      throw new RangeError("Canvas requires maxDpr > 0 and maxDelta >= 0");
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas 2D context is unavailable");
    let request = null;
    let previous;
    let draw;

    function resize() {
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      const dpr = Math.min(window.devicePixelRatio || 1, maxDpr);
      const pixelWidth = Math.max(1, Math.round(width * dpr));
      const pixelHeight = Math.max(1, Math.round(height * dpr));
      if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
      if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
      ctx.setTransform(width ? pixelWidth / width : dpr, 0, 0, height ? pixelHeight / height : dpr, 0, 0);
      return { width, height };
    }

    function frame(now) {
      request = requestAnimationFrame(frame);
      const dt = previous === undefined ? 0 : Math.min((now - previous) / 1000, maxDelta);
      previous = now;
      const size = resize();
      if (size.width && size.height) {
        try {
          draw({ ctx, ...size, dt, now });
        } catch (error) {
          stop();
          throw error;
        }
      }
    }

    function stop() {
      if (request !== null) cancelAnimationFrame(request);
      request = null;
      previous = undefined;
    }

    resize();
    return {
      ctx,
      resize,
      start(callback) {
        draw = callback;
        if (request === null) request = requestAnimationFrame(frame);
      },
      stop
    };
  }

  function onSwipe(element, callback, { distance = 45, duration = 600 } = {}) {
    return trackPointers(element, {
      end(event, start, cancelled) {
        if (cancelled || event.timeStamp - start.timeStamp > duration) return;
        const dx = event.clientX - start.clientX;
        const dy = event.clientY - start.clientY;
        if (Math.max(Math.abs(dx), Math.abs(dy)) < distance) return;
        const direction = Math.abs(dx) >= Math.abs(dy)
          ? (dx < 0 ? "left" : "right")
          : (dy < 0 ? "up" : "down");
        callback({ direction, dx, dy, event });
      }
    });
  }

  function createTabs(tablist, { initial, onChange } = {}) {
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const panels = tabs.map(tab => tablist.ownerDocument.getElementById(tab.getAttribute("aria-controls")));
    if (!tabs.length || panels.some((panel, index) => !panel || !tabs[index].id) ||
        new Set(panels).size !== tabs.length) {
      throw new Error("Each tab needs an id and a distinct panel referenced by aria-controls");
    }

    let active = -1;
    function select(index, focus = false) {
      if (!Number.isInteger(index) || index < 0 || index >= tabs.length) return false;
      tabs.forEach((tab, i) => {
        tab.tabIndex = i === index ? 0 : -1;
        tab.setAttribute("aria-selected", String(i === index));
        panels[i].hidden = i !== index;
      });
      const changed = active !== index;
      active = index;
      if (focus) tabs[index].focus();
      if (changed && onChange) onChange(index);
      return true;
    }

    function onClick(event) {
      select(tabs.indexOf(event.target.closest('[role="tab"]')));
    }

    function onKey(event) {
      const index = tabs.indexOf(event.target);
      if (index === -1) return;
      const vertical = tablist.getAttribute("aria-orientation") === "vertical";
      let next;
      switch (event.key) {
        case vertical ? "ArrowDown" : "ArrowRight": next = (index + 1) % tabs.length; break;
        case vertical ? "ArrowUp" : "ArrowLeft": next = (index + tabs.length - 1) % tabs.length; break;
        case "Home": next = 0; break;
        case "End": next = tabs.length - 1; break;
        default: return;
      }
      event.preventDefault();
      select(next, true);
    }

    tablist.setAttribute("role", "tablist");
    panels.forEach((panel, index) => {
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tabs[index].id);
    });
    const marked = tabs.findIndex(tab => tab.getAttribute("aria-selected") === "true");
    if (!select(initial === undefined ? marked : initial)) select(0);
    tablist.addEventListener("click", onClick);
    tablist.addEventListener("keydown", onKey);
    return {
      select,
      get active() { return active; },
      destroy() {
        tablist.removeEventListener("click", onClick);
        tablist.removeEventListener("keydown", onKey);
      }
    };
  }

  function createModal(dialog, { opener } = {}) {
    if (typeof dialog.showModal !== "function") {
      throw new Error("Native dialog requires iOS Safari 15.4 or later");
    }
    function open() {
      if (!dialog.open) dialog.showModal();
    }
    function close(value) {
      if (dialog.open) dialog.close(value);
    }
    function onClick(event) {
      if (event.target.closest("[data-modal-close]")) close();
    }
    dialog.addEventListener("click", onClick);
    if (opener) opener.addEventListener("click", open);
    return {
      open,
      close,
      destroy() {
        dialog.removeEventListener("click", onClick);
        if (opener) opener.removeEventListener("click", open);
        close();
      }
    };
  }

  return { onTap, createJoystick, createKeyboard, createStore, createCanvas, onSwipe, createTabs, createModal };
})();
