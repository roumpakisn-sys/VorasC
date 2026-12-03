(() => {
  const host = window.parent;
  const doc = host.document;
  const container = window.frameElement?.closest('[data-testid="stElementContainer"]');
  if (container) container.style.display = "none";
  if (host.staffAppProgress) {
    host.staffAppProgress.refresh();
    return;
  }

  const style = doc.createElement("style");
  style.textContent = `
    #staff-app-progress {
      position:fixed; top:3.65rem; right:max(.75rem, env(safe-area-inset-right));
      z-index:999991; width:min(16rem, calc(100vw - 1.5rem)); box-sizing:border-box;
      pointer-events:none; padding:.65rem .85rem; border:1px solid var(--staff-line, #e2e8f0);
      border-radius:.8rem; background:var(--staff-surface, #fff); color:var(--staff-heading, #1e293b);
      box-shadow:0 8px 26px rgb(15 23 42 / 14%); font-size:.86rem; font-weight:700;
    }
    #staff-app-progress[hidden] { display:none; }
    #staff-app-progress .staff-app-progress-track {
      display:block; width:100%; height:.45rem; margin-top:.4rem;
      border-radius:1rem; overflow:hidden;
      background:var(--staff-line, #e2e8f0);
      position:relative;
    }
    #staff-app-progress .staff-app-progress-track::after {
      content:""; position:absolute; inset:0 auto 0 0; width:38%; border-radius:1rem;
      background:#2563eb; animation:staff-app-progress-move 1.1s ease-in-out infinite alternate;
    }
    @keyframes staff-app-progress-move { to { transform:translateX(163%); } }
    @media (prefers-reduced-motion: reduce) {
      #staff-app-progress .staff-app-progress-track::after { animation:none; }
    }
    body:has(#staff-app-progress:not([hidden])) .st-key-background_save_panel {
      top:7.15rem !important;
    }
  `;
  doc.head.appendChild(style);

  const panel = doc.createElement("section");
  panel.id = "staff-app-progress";
  panel.hidden = true;
  const label = doc.createElement("div");
  label.setAttribute("role", "status");
  const bar = doc.createElement("div");
  bar.className = "staff-app-progress-track";
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", "Εξέλιξη ενέργειας");
  panel.append(label, bar);
  doc.body.appendChild(panel);

  const labels = {
    page: "Φόρτωση σελίδας…",
    save: "Αποθήκευση…",
    generic: "Επεξεργασία…",
  };
  const displayTime = 240;
  const incidentalDelay = 180;
  const app = () => doc.querySelector('[data-testid="stApp"]');
  const appState = () => app()?.getAttribute("data-test-script-state");
  const disconnected = () => {
    const state = app()?.getAttribute("data-test-connection-state");
    return Boolean(state && state !== "CONNECTED" && state !== "STATIC_CONNECTED");
  };
  const busy = () => !disconnected() && ["initial", "running", "rerunRequested", "stopRequested"].includes(appState());

  let path = host.location.pathname;
  let shownAt = 0;
  let waiting = false;
  let showTimer;
  let hideTimer;
  let requestTimer;

  function show(kind) {
    if (panel.hidden) shownAt = host.performance.now();
    panel.hidden = false;
    if (label.textContent !== labels[kind]) label.textContent = labels[kind];
  }

  function refresh() {
    host.clearTimeout(showTimer);
    host.clearTimeout(hideTimer);
    if (path !== host.location.pathname) {
      path = host.location.pathname;
      show("page");
    }

    if (busy()) {
      waiting = false;
      host.clearTimeout(requestTimer);
      if (panel.hidden) {
        // Ignore quick background fragment updates and other incidental reruns.
        showTimer = host.setTimeout(() => { if (busy()) show("generic"); }, incidentalDelay);
      }
    } else if (disconnected() || !waiting) {
      waiting = false;
      host.clearTimeout(requestTimer);
      const remaining = Math.max(0, shownAt + displayTime - host.performance.now());
      hideTimer = host.setTimeout(() => { panel.hidden = true; }, remaining);
    }
  }

  function start(kind) {
    if (disconnected()) return;
    host.clearTimeout(requestTimer);
    waiting = true;
    show(kind);
    // A native control can decline to submit a form. Allow the status to clear if no run starts.
    requestTimer = host.setTimeout(() => { waiting = false; refresh(); }, 5000);
    refresh();
  }

  function buttonKind(button) {
    if (!button || button.disabled || button.getAttribute("aria-disabled") === "true") return null;
    const caption = button.textContent.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
    if (/εισοδος|αποσυνδεση|προγραμματισε|ανοιγμα εργασιας/.test(caption)) return "page";
    if (/αποθηκευ|καταχωρ|δημιουργ|προσθηκη|εφαρμογη|επιβεβαιωση|εγκριση|εισαγωγ|διαγραφ|αφαιρεση|αναθεση|μετακινηση|μεταφορα|διακοπη επαναληψεων|undo|redo/.test(caption)) return "save";
    return null;
  }

  doc.addEventListener("click", event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
        event.shiftKey || event.altKey || !event.target.closest) return;
    const link = event.target.closest('[data-testid="stSidebarNav"] a, [data-testid="stPageLink"] a');
    if (link && link.origin === host.location.origin && (!link.target || link.target === "_self")) {
      start("page");
      return;
    }
    const kind = buttonKind(event.target.closest("button"));
    if (kind) start(kind);
  }, true);

  doc.addEventListener("keydown", event => {
    if (event.key !== "Enter" || event.defaultPrevented || event.target.tagName !== "INPUT") return;
    const form = event.target.closest('[data-testid="stForm"]');
    const kind = buttonKind(form?.querySelector('[data-testid="stFormSubmitButton"] button:not([disabled])'));
    if (kind) start(kind);
  }, true);

  host.addEventListener("staff-app-save", () => start("save"));
  host.addEventListener("popstate", () => { if (path !== host.location.pathname) start("page"); });

  // Keep the controller and timers on the parent page when Streamlit replaces the iframe.
  host.staffAppProgress = {refresh};
  new host.MutationObserver(refresh).observe(doc.documentElement, {
    subtree: true, attributes: true,
    attributeFilter: ["data-test-script-state", "data-test-connection-state"],
  });
  show("page");
  refresh();
})();
