(function () {
  const chart = document.getElementById("gantt-master-container");
  const link = document.querySelector("[data-gantt-time-event]");
  const pill = document.getElementById("gantt-time-preview");
  if (!chart || !link || !pill || chart.dataset.ganttTimeReady) return;
  chart.dataset.ganttTimeReady = "true";

  const startOfAxis = 240;
  const endOfAxis = 1440;
  const lastEnd = 1679;
  const step = 5;
  let drag = null;
  let clickTimer;

  function clock(minutes) {
    const hour = String(Math.floor(minutes / 60) % 24).padStart(2, "0");
    const minute = String(minutes % 60).padStart(2, "0");
    return hour + ":" + minute;
  }

  function percent(minutes) {
    return 100 * (Math.min(minutes, endOfAxis) - startOfAxis) / (endOfAxis - startOfAxis);
  }

  function pointerDown(event) {
    if (drag || !event.isPrimary || event.button !== 0
        || event.target.closest("button, .gantt-transfer-roster, .gantt-transfer-worker")) return;
    const bar = event.target.closest("[data-gantt-time]");
    if (!bar) return;
    clearTimeout(clickTimer);
    window.gIsDragging = false;
    const rect = bar.getBoundingClientRect();
    const mode = event.clientX >= rect.right - Math.min(9, rect.width / 3) ? "resize" : "move";
    const original = JSON.parse(bar.dataset.ganttTime);
    bar.setPointerCapture(event.pointerId);
    drag = {
      bar, mode, original, pointer: event.pointerId, x: event.clientX + chart.scrollLeft,
      width: bar.parentElement.getBoundingClientRect().width, delta: 0, moved: false,
      leftStyle: bar.style.left, widthStyle: bar.style.width,
    };
  }

  function pointerMove(event) {
    if (!drag || drag.pointer !== event.pointerId || !drag.width) return;
    const original = drag.original;
    const move = drag.mode === "move";
    const rect = chart.getBoundingClientRect();
    const x = event.clientX + chart.scrollLeft - drag.x;
    if (!drag.moved && Math.abs(x) < 5) return;
    drag.moved = true;
    window.gIsDragging = true;
    chart.dataset.ganttTimeDragging = "true";
    drag.bar.classList.add("gantt-time-dragging");

    if (event.clientX > rect.right - 28) chart.scrollLeft += 14;
    if (event.clientX < rect.left + 28) chart.scrollLeft -= 14;
    const pixels = event.clientX + chart.scrollLeft - drag.x;
    let min = move ? startOfAxis - original.start : original.start + 1 - original.end;
    let max = (move ? lastEnd : Math.min(lastEnd, original.start + endOfAxis - 1)) - original.end;
    if (move) {
      max = Math.min(max, endOfAxis - 1 - original.start);
      if (original.arrival !== null) {
        min = Math.max(min, -original.arrival);
        max = Math.min(max, endOfAxis - 1 - original.arrival);
      }
    }
    const candidate = Math.round(pixels * (endOfAxis - startOfAxis) / (drag.width * step));
    drag.delta = Math.max(Math.ceil(min / step), Math.min(Math.floor(max / step), candidate)) * step;
    const start = original.start + (move ? drag.delta : 0);
    const end = original.end + drag.delta;
    drag.bar.style.left = percent(start) + "%";
    drag.bar.style.width = (percent(end) - percent(start)) + "%";
    pill.textContent = clock(start) + "–" + clock(end);
    pill.style.left = Math.max(0, Math.min(event.clientX + 12, window.innerWidth - 122)) + "px";
    pill.style.top = Math.max(0, Math.min(event.clientY + 13, window.innerHeight - 36)) + "px";
    pill.hidden = false;
  }

  function finish(event, submit) {
    if (!drag || (event && event.pointerId !== drag.pointer)) return;
    const current = drag;
    drag = null;
    const bar = current.bar;
    if (bar.hasPointerCapture(current.pointer)) bar.releasePointerCapture(current.pointer);
    if (!current.moved) return;
    bar.style.left = current.leftStyle;
    bar.style.width = current.widthStyle;
    bar.classList.remove("gantt-time-dragging");
    delete chart.dataset.ganttTimeDragging;
    pill.hidden = true;
    clickTimer = setTimeout(() => { window.gIsDragging = false; }, 250);

    if (submit && current.delta) {
      link.id = "gantt_time_drop:" + encodeURIComponent(JSON.stringify({
        token: link.dataset.ganttTimeEvent,
        bar: bar.id,
        mode: current.mode,
        delta: current.delta,
        revision: current.original.revision,
        nonce: Date.now().toString(36) + Math.random().toString(36).slice(2),
      }));
      link.click();
    }
  }

  chart.addEventListener("pointerdown", pointerDown);
  chart.addEventListener("pointermove", pointerMove);
  chart.addEventListener("pointerup", event => finish(event, true));
  chart.addEventListener("pointercancel", event => finish(event, false));
  chart.addEventListener("lostpointercapture", event => finish(event, false));
})();
