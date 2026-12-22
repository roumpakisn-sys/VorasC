const instances = new WeakMap();
const pad = n => String(n).padStart(2, "0");
const clock = n => pad(Math.floor(n / 60)) + ":" + pad(n % 60);
const minutes = s => Number(s.slice(0, 2)) * 60 + Number(s.slice(3));
const names = ["Κυριακή", "Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο"];
const dateAt = (iso, offset = 0) => {
  const d = new Date(iso + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + offset);
  return d;
};
function label(d, short = false) {
  const day = names[d.getUTCDay()];
  return (short ? day.slice(0, 3) : day) + " " + pad(d.getUTCDate()) + "/" + pad(d.getUTCMonth() + 1);
}
function el(tag, text = "", cls = "") {
  const e = document.createElement(tag);
  e.textContent = text;
  e.className = cls;
  return e;
}
function button(text, cls, action) {
  const b = el("button", text, cls);
  b.type = "button";
  b.onclick = action;
  return b;
}
const fold = s => s.normalize("NFD").replace(/\p{M}/gu, "").toLocaleUpperCase("el");

function mount(root) {
  const $ = sel => root.querySelector(sel);
  const form = $("form"), field = k => form.elements.namedItem(k);
  let data, send, result, pending, selectedDay, selectedStart, timer;
  let custom = false;
  let wholeDay = false;
  let together = true;
  const removed = new Set();
  let days = [], chosen = [], manual = false, dirty = false, initialized = false;
  const person = i => result.people[i];
  const currentDay = () => result?.days.find(d => d.date === selectedDay);
  const currentSlot = () => currentDay()?.slots.find(s => s.start === selectedStart);
  const available = s => new Set((s?.team || []).map(i => person(i).id));
  const when = s => clock(s.start) + "–" + clock(s.start + result.fields.duration);
  const level = s => !s ? "taken" : s.external >= result.fields.count ? "yes"
    : s.team.length >= result.fields.count ? "mix" : "no";

  function projectHint() {
    const name = field("custom_project").value.trim().toLocaleLowerCase("el");
    const match = data.projects.find(p => p.name.trim().toLocaleLowerCase("el") === name);
    $(".projectHint").textContent = match ? "Υπάρχον έργο · " + match.name + ". Θα ελεγχθούν και οι βάρδιές του."
      : "Το νέο έργο θα δημιουργηθεί μόνο με την τελική καταχώρηση στο Gantt.";
  }
  function projectMode(useName) {
    custom = useName || !data.projects.length;
    $(".existingMode").disabled = !data.projects.length;
    $(".existingMode").setAttribute("aria-pressed", !custom);
    $(".newMode").setAttribute("aria-pressed", custom);
    $(".existing").hidden = field("project").disabled = custom;
    $(".custom").hidden = $(".projectHint").hidden = field("custom_project").disabled = !custom;
    field("custom_project").required = custom;
    projectHint();
  }
  $(".existingMode").onclick = () => { if (custom) { projectMode(false); changed(); } };
  $(".newMode").onclick = () => {
    if (!custom) { projectMode(true); changed(); }
    field("custom_project").focus();
  };
  function placementDetails() {
    return Object.fromEntries(["address","contact_phone","contact_name","notes"].map(k => [k, field(k).value.trim()]));
  }
  function read() {
    return {project: custom ? null : data.projects[Number(field("project").value)]?.id,
      custom_project: custom ? field("custom_project").value.trim() : "", first: field("first").value,
      days: [...days], count: Number(field("count").value), duration: Math.round(Number(field("duration").value) * 60),
      from: field("from").value, until: field("until").value, gap: Number(field("gap").value),
      limit: Math.round(Number(field("limit").value) * 60)};
  }
  function status(text) {
    $(".status").textContent = text;
  }
  function dates() {
    const start = field("first").value;
    $(".dates").replaceChildren();
    if (!start) return;
    for (let i = 0; i < 7; i++) {
      const active = days.includes(i);
      const b = button(label(dateAt(start, i), true), active ? "active" : "", () => {
        days = active ? days.filter(x => x !== i) : [...days, i].sort();
        dates();
        changed();
      });
      b.setAttribute("aria-pressed", active);
      $(".dates").append(b);
    }
  }
  function refreshActions() {
    $(".earlier").disabled = dirty || !!pending || !offsetSlot(-15);
    $(".later").disabled = dirty || !!pending || !offsetSlot(15);
    $(".search").disabled = !!pending;
    $(".search").textContent = pending ? "Έλεγχος…" : result ? "Ανανέωση διαθεσιμότητας" : "Εύρεση διαθεσιμότητας";
    $(".replace").hidden = !data.replace;
    const valid = available(currentSlot());
    $(".transfer").disabled = !!pending || dirty || !result || chosen.length !== result.fields.count ||
      chosen.some(p => !valid.has(p.id)) || (data.replace && !$(".replace input").checked);
  }
  function changed() {
    dirty = true;
    status(result ? "Βλέπεις την προηγούμενη αναζήτηση. Πάτησε «Ανανέωση διαθεσιμότητας» για τις νέες ώρες και επιλογές." : "");
    refreshActions();
  }
  function request(action, payload) {
    if (pending) return;
    pending = crypto.randomUUID();
    refreshActions();
    status("Ελέγχονται οι βάρδιες και η διαθεσιμότητα…");
    send("request", {action, request_id: pending, ...payload});
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!pending) return;
      pending = null;
      dirty = true;
      status("Δεν υπήρξε απάντηση. Ανανέωσε τη διαθεσιμότητα.");
      refreshActions();
    }, 35000);
  }
  form.oninput = e => {
    if (e.target.closest(".contacts")) return;
    if (e.target === field("custom_project")) projectHint();
    changed();
  };
  field("first").onchange = dates;
  form.onsubmit = e => {
    e.preventDefault();
    const f = read();
    if (custom && !f.custom_project) return status("Συμπλήρωσε την ονομασία του έργου.");
    if (!f.days.length) return status("Επίλεξε τουλάχιστον μία ημέρα.");
    if (minutes(f.until) - minutes(f.from) < f.duration) return status("Η βάρδια δεν χωρά στο ωράριο. Άλλαξε το εύρος ή τη διάρκεια.");
    if (f.duration > f.limit) return status("Η διάρκεια ξεπερνά το ημερήσιο όριο.");
    request("search", {fields: f});
  };
  $(".replace input").onchange = refreshActions;
  $(".transfer").onclick = () => {
    if ($(".transfer").disabled) return;
    request("transfer", {token: result.token, day: selectedDay, start: selectedStart,
      chosen: chosen.map(p => p.id), details: placementDetails(), replace: $(".replace input").checked});
  };

  function suggest() {
    removed.clear();
    chosen = (currentSlot()?.team || []).map(person).filter(p => p.external).slice(0, result.fields.count);
    manual = false;
  }
  function pick(day, slot, increased = false) {
    selectedDay = day.date;
    selectedStart = slot?.start;
    if (!manual) suggest();
    else if (increased && slot) {
      // Fill newly requested places without replacing a user's picks or undoing exclusions.
      const keep = new Set(chosen.map(p => p.id));
      for (const i of slot.team) {
        if (chosen.length >= result.fields.count) break;
        const p = person(i);
        if (p.external && !keep.has(p.id) && !removed.has(p.id)) chosen.push(p);
      }
    }
    render();
  }
  function axis(a, b, intervals) {
    const row = el("div", "", "axis");
    for (let i = 0; i <= intervals; i++) row.append(el("span", clock(Math.round(a + (b-a)*i/intervals))));
    return row;
  }
  function week() {
    const f = result.fields, a = minutes(f.from), b = minutes(f.until) - f.duration;
    const title = (result.new_project ? "Νέο έργο · " : "") + result.title;
    const full = result.days.filter(d => d.slots.some(s => s.team.length >= f.count));
    const external = full.filter(d => d.slots.some(s => s.external >= f.count));
    $(".summary").replaceChildren(el("strong", title), el("span", f.count + " άτομα × " + f.duration/60 + " ώρες"),
      el("span", "Εφικτές ημέρες " + full.length + " / " + result.days.length),
      el("span", "Ημέρες μόνο με εξωτερικό συνεργείο · " + external.length));
    const container = $(".week"), scale = el("div", "", "scale");
    const steps = Math.floor((b-a)/15);
    scale.append(el("span", "Ημέρα"), axis(a, a+steps*15, steps ? (steps >= 8 ? 2 : 1) : 1), el("span", "Καλύτερη κάλυψη"));
    container.replaceChildren(scale);
    for (const day of result.days) {
      const row = el("div", "", "weekrow" + (day.date === selectedDay ? " selected" : ""));
      const best = day.slots[0], matches = day.slots.filter(s => s.team.length >= f.count).length;
      const title = button(label(dateAt(day.date), true), "day", () => pick(day, best));
      title.append(el("small", matches ? matches + " κοινά ωράρια" : "Χωρίς πλήρη ομάδα"));
      title.setAttribute("aria-pressed", day.date === selectedDay);
      const heat = el("div", "", "heat"), byStart = new Map(day.slots.map(s => [s.start, s]));
      for (let start = a; start <= b; start += 15) {
        const s = byStart.get(start);
        const desc = s ? when(s) + " · " + s.external + " εξωτερικοί / " + s.team.length + " διαθέσιμοι"
                       : clock(start) + " · Το έργο έχει ήδη βάρδια";
        const cell = button("", level(s) + (day.date === selectedDay && selectedStart === start ? " chosen" : ""),
                            () => pick(day, s));
        cell.title = desc;
        cell.setAttribute("aria-label", label(dateAt(day.date)) + " · " + desc);
        cell.disabled = !s;
        cell.tabIndex = -1;
        heat.append(cell);
      }
      const stat = el("div", "", "stat");
      stat.append(el("b", best ? when(best) : "Κλεισμένο έργο"),
        el("small", best ? best.external + " εξωτερικοί · " + best.team.length + " διαθέσιμοι" : "Δοκίμασε άλλες ώρες"));
      row.append(title, heat, stat);
      container.append(row);
    }
  }
  function details() {
    const day = currentDay(), slot = currentSlot(), f = result.fields;
    $(".dayTitle").textContent = label(dateAt(day.date));
    const choices = [...day.slots].sort((a,b) => a.start-b.start);
    const select = $(".slots");
    select.hidden = !slot;
    select.replaceChildren(...choices.map(s => new Option(when(s) + " · " + s.external + " εξωτ. / " + s.team.length + " συνολικά", s.start)));
    select.value = String(selectedStart);
    select.onchange = () => pick(day, choices.find(s => s.start === Number(select.value)));
    const windows = $(".windows");
    windows.replaceChildren();
    const blocks = [];
    for (const s of choices.filter(s => s.team.length >= f.count)) {
      const last = blocks.at(-1);
      if (last && last.end + 15 === s.start && level(last.first) === level(s)) last.end = s.start;
      else blocks.push({first:s, end:s.start});
    }
    if (blocks.length) windows.append(el("span", "Πιθανές ώρες έναρξης"));
    for (const block of blocks) {
      const text = clock(block.first.start) + (block.end > block.first.start ? "–" + clock(block.end) : "");
      windows.append(button(text + (level(block.first) === "yes" ? " · εξωτερικό" : " · μικτή ομάδα"),
                            "window", () => pick(day, block.first)));
    }
    $(".detailNote").textContent = !slot ? "Το έργο έχει ήδη βάρδια σε κάθε πιθανό ωράριο αυτής της ημέρας."
      : slot.team.length < f.count ? "Λείπουν " + (f.count-slot.team.length) + " άτομα ακόμη και με όλο το διαθέσιμο προσωπικό. Δοκίμασε άλλη ώρα ή ημέρα."
      : slot.external < f.count ? "Διαθέσιμοι από το εξωτερικό συνεργείο " + slot.external + " / " + f.count + ". Συμπλήρωσε εσύ την ομάδα από τους υπόλοιπους διαθέσιμους."
      : "";
    $(".editor").classList.toggle("no-slot", !slot);
  }
  function candidates() {
    const pane = $(".candidates"), slot = currentSlot();
    const scroll = pane.scrollTop;
    pane.replaceChildren();
    if (!slot) return;
    const filter = fold($(".filter").value.trim());
    for (const external of [true,false]) {
      const group = slot.team.map(person).filter(p => p.external === external && fold(p.name).includes(filter));
      if (!group.length) continue;
      pane.append(el("h4", (external ? "Εξωτερικό συνεργείο" : "Άλλοι διαθέσιμοι") + " · " + group.length));
      for (const p of group) {
        const line = el("label"), box = el("input");
        box.type = "checkbox";
        box.checked = chosen.some(x => x.id === p.id);
        box.onchange = () => toggle(p);
        const hours = currentDay().work[p.index].minutes/60;
        line.append(box, el("span",p.name), el("small",hours.toLocaleString("el-GR",{maximumFractionDigits:2})+" ώρ."));
        pane.append(line);
      }
    }
    if (!pane.children.length) pane.append(el("p","Δεν βρέθηκαν διαθέσιμοι εργαζόμενοι."));
    pane.scrollTop = scroll;
  }
  function toggle(p) {
    manual = true;
    if (chosen.some(x => x.id === p.id)) {
      removed.add(p.id);
      chosen = chosen.filter(x => x.id !== p.id);
    } else {
      removed.delete(p.id);
      chosen.push(p);
    }
    crew();
  }
  $(".filter").oninput = candidates;
  $(".reset").onclick = () => { suggest(); crew(); };

  function offsetSlot(delta) {
    return currentDay()?.slots.find(s => s.start === selectedStart + delta);
  }
  function movePreview(delta) {
    const next = offsetSlot(delta);
    if (next && !dirty && !pending) pick(currentDay(), next);
  }
  $(".earlier").onclick = () => movePreview(-15);
  $(".later").onclick = () => movePreview(15);
  $(".whole-day").onclick = () => {
    wholeDay = !wholeDay;
    crew();
  };
  $(".together").onclick = () => { together = true; crew(); };
  $(".individual").onclick = () => { together = false; crew(); };

  function member(p, stale = false) {
    const chip = button(p.name + (stale ? " · μη διαθέσιμος" : "") + " ×", stale ? "invalid" : "", () => toggle(p));
    chip.title = "Αφαίρεση από την ομάδα";
    chip.setAttribute("aria-label", "Αφαίρεση από την ομάδα · " + chip.textContent.slice(0, -2));
    return chip;
  }

  function teamBar(slot, selected, total, complete) {
    const lane = el("div", "", "team-lane" + (complete ? "" : " incomplete"));
    const bar = el("div", "", "team-bar");
    // Only the time stripe encodes duration. The names can spread out for short shifts.
    const stripe = el("div", "", "team-time");
    stripe.title = when(slot);
    const body = el("div", "", "team-body");
    const info = el("div", "", "line");
    info.append(el("strong", when(slot)), el("b", "Ομάδα " + total));
    const people = el("div", "", "members");
    people.append(...selected.map(p => member(p)));
    if (!selected.length) people.append(el("p", "Δεν έχει επιλεγεί διαθέσιμος εργαζόμενος."));
    body.append(info, el("strong", result.title, "team-project"), people);
    bar.append(stripe, body);
    lane.append(bar);
    return lane;
  }

  function dayPlan(shifts, left, percent, start, end, hasSlot) {
    const plan = el("div", "", "day-plan");
    const info = $(".shift-info");
    const overlaps = shifts.filter(s => s.start < end && s.end > start).length;
    const summary = !shifts.length ? "Δεν υπάρχουν άλλες βάρδιες για την ημέρα."
      : "Βάρδιες ημέρας: " + shifts.length + (hasSlot ? " · Στο προτεινόμενο ωράριο: " + overlaps : "")
        + " · Επίλεξε γκρι μπάρα για λεπτομέρειες.";
    info.textContent = summary;
    const lanes = [];
    for (const shift of shifts) {
      // Reuse a line only when its previous shift has finished.
      let lane = lanes.find(l => l.end <= shift.start);
      if (!lane) {
        lane = {row: el("div", "", "day-track")};
        lanes.push(lane);
        plan.append(lane.row);
      }
      lane.end = shift.end;
      const hours = clock(shift.start) + "–" + clock(shift.end);
      const details = [hours, shift.title, shift.names.join(", "),
        shift.vacant ? "Κενές θέσεις: " + shift.vacant : ""].filter(Boolean).join(" · ");
      const mark = button(shift.title + " · " + hours, "day-shift", () => {
        const active = mark.getAttribute("aria-pressed") !== "true";
        plan.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
        mark.setAttribute("aria-pressed", active);
        info.textContent = active ? details : summary;
      });
      mark.title = details;
      mark.setAttribute("aria-label", details);
      mark.setAttribute("aria-pressed", "false");
      mark.style.left = percent(shift.start-left);
      mark.style.width = percent(shift.end-shift.start);
      lane.row.append(mark);
    }
    return plan;
  }

  function chart(selected) {
    const box = $(".chart"), day = currentDay(), slot = currentSlot();
    box.replaceChildren();
    const grouped = together || !slot;
    const shifts = day.schedule || [];
    const start = slot?.start ?? 0, end = slot ? start + result.fields.duration : 1440;
    const date = label(dateAt(day.date));
    const total = selected.length + "/" + result.fields.count;
    const complete = selected.length === result.fields.count && selected.length === chosen.length;
    $(".gantt-date").textContent = "Gantt · " + date;
    $(".gantt-time").textContent = slot ? when(slot) : "";
    $(".whole-day").setAttribute("aria-pressed", wholeDay);
    $(".together").setAttribute("aria-pressed", together);
    $(".individual").setAttribute("aria-pressed", !together);
    $(".schedule").classList.toggle("grouped", grouped);
    $(".earlier").disabled = dirty || !!pending || !offsetSlot(-15);
    $(".later").disabled = dirty || !!pending || !offsetSlot(15);
    // Include all scheduled projects in the group view and only selected staff in detail.
    let low = Math.max(0, (together ? start : minutes(result.fields.from)) - 60);
    let high = Math.min(1440, (together ? end : minutes(result.fields.until)) + 60);
    if (grouped) {
      for (const shift of shifts) {
        low = Math.min(low, shift.start);
        high = Math.max(high, shift.end);
      }
    } else {
      for (const p of selected) {
        for (const [a,b] of day.work[p.index].busy) {
          low = Math.min(a, low);
          high = Math.max(b, high);
        }
      }
    }
    const span = Math.ceil(high / 60) - Math.floor(low / 60);
    const step = wholeDay || span > 16 ? 240 : span > 7 ? 120 : 60;
    const left = wholeDay ? 0 : Math.floor(low/step)*step;
    const right = wholeDay ? 1440 : Math.ceil(high/step)*step;
    const percent = minutes => minutes*100/(right-left) + "%";
    box.style.setProperty("--start", percent(start-left));
    box.style.setProperty("--length", percent(end-start));
    box.style.setProperty("--step", percent(step));
    const head = el("div", "", "row gantt-head"), ticks = el("div","","ticks");
    for (let t = left; t <= right; t += step) {
      const tick = el("span",clock(t));
      tick.style.left = percent(t-left);
      ticks.append(tick);
    }
    if (grouped) {
      head.append(ticks);
      box.append(head);
      if (slot) box.append(teamBar(slot, selected, total, complete));
      box.append(dayPlan(shifts, left, percent, start, end, !!slot));
      if (!day.schedule) $(".shift-info").textContent = "Πάτησε «Ανανέωση διαθεσιμότητας» για να φορτώσεις τις υπόλοιπες βάρδιες.";
      box.scrollLeft = 0;
      box.scrollTop = 0;
      return;
    }
    head.append(el("div","Έργο / Προσωπικό","row-label"), ticks);
    box.append(head);

    function lane(name, suffix, cls, external = false) {
      const row = el("div","","row " + cls), caption = el("div","","row-label");
      const track = el("div","","track");
      caption.title = name + " · " + suffix + (external ? " · Εξωτερικό συνεργείο" : "");
      if (external) caption.append(el("i","","external-dot"));
      caption.append(el("span",name,"caption"), el("small",suffix));
      row.append(caption,track);
      box.append(row);
      return track;
    }
    function bar(track, a, b, cls, description, text = "") {
      const node = el("span", text, cls);
      node.title = description + " · " + clock(a) + "–" + clock(b);
      node.setAttribute("role","img");
      node.setAttribute("aria-label",node.title);
      if (cls === "busy") {
        node.style.left = percent(a-left);
        node.style.width = percent(b-a);
      }
      track.append(node);
    }

    const project = lane(result.title, total, "project-row" + (complete ? "" : " incomplete"));
    const ratio = (end-start)/(right-left);
    const text = ratio >= .42 ? when(slot) + " · " + result.title : ratio >= .21 ? when(slot) : "";
    bar(project,start,end,"project-bar",result.title + " · " + date + " · Ομάδα " + total,text);
    for (const p of selected) {
      const work = day.work[p.index];
      const hours = ((work.minutes+result.fields.duration)/60).toLocaleString("el-GR",{maximumFractionDigits:2});
      const track = lane(p.name,hours + " ώρ.","worker-row",p.external);
      for (const [a,b] of work.busy) {
        const label = (b-a)/(right-left) >= .2 ? clock(a) + "–" + clock(b) : "";
        bar(track,a,b,"busy",p.name + " · Υπάρχουσα βάρδια",label);
      }
      bar(track,start,end,"new",p.name + " · " + result.title);
    }
    // Keep the proposed interval in view when the name column is sticky on mobile.
    const width = project.offsetWidth, fixed = head.firstElementChild.offsetWidth;
    const visible = box.clientWidth - fixed;
    if (visible > 0) box.scrollLeft = width * ((start+end)/2-left)/(right-left) - visible/2;
  }
  function crew() {
    const slot = currentSlot(), valid = available(slot);
    const ok = chosen.filter(p => valid.has(p.id)), need = result.fields.count-ok.length;
    $(".teamTitle").textContent = (slot ? when(slot) + " · " : "") + "Ομάδα " + ok.length + " / " + result.fields.count;
    $(".picked").replaceChildren(...chosen.filter(p => !together || !valid.has(p.id))
      .map(p => member(p, !valid.has(p.id))));
    $(".advice").textContent = ok.length !== chosen.length ? "Η επιλογή σου διατηρήθηκε. Αφαίρεσε όσους δεν είναι διαθέσιμοι ή άλλαξε ωράριο."
      : need > 0 ? "Πρόσθεσε " + need + " ακόμη για να συμπληρωθεί η ομάδα."
      : need < 0 ? "Αφαίρεσε " + (-need) + " για να τηρηθεί ο αριθμός ατόμων."
      : together ? "Έτοιμη ομάδα. Πάτησε × σε ένα όνομα για να το αφαιρέσεις."
      : "Έτοιμη ομάδα. Μπορείς να αντικαταστήσεις οποιοδήποτε άτομο. Οι ώρες στο διάγραμμα περιλαμβάνουν την πρόταση.";
    candidates();
    chart(ok);
    refreshActions();
  }
  function render() {
    $(".results").hidden = false;
    week();
    details();
    crew();
  }
  return component => {
    data = component.data;
    send = component.setTriggerValue;
    if (!initialized) {
      const saved = data.result?.fields;
      custom = Boolean(saved?.custom_project);
      field("custom_project").value = saved?.custom_project || "";
      field("first").value = saved?.first || data.today;
      if (saved) {
        for (const k of ["from","until","gap","count"]) field(k).value = saved[k];
        for (const k of ["duration","limit"]) field(k).value = saved[k]/60;
      }
      days = saved?.days || [0,1,2,3,4,5,6].filter(i => ![0,6].includes(dateAt(data.today,i).getUTCDay()));
      dates();
      initialized = true;
    }
    const selected = field("project").selectedOptions[0]?.dataset.key ?? String(data.result?.fields.project ?? "");
    const projects = data.projects.map((p,i) => {
      const opt = new Option(p.name,i);
      opt.dataset.key = String(p.id);
      opt.selected = String(p.id) === selected;
      return opt;
    });
    field("project").replaceChildren(...projects);
    projectMode(custom);
    if (!data.result && result) {
      result = null;
      chosen = [];
      removed.clear();
      manual = false;
      $(".results").hidden = true;
      status("Το έργο ή το πρόγραμμα άλλαξε. Κάνε νέα αναζήτηση.");
    }
    if (data.response && data.response === pending) {
      clearTimeout(timer);
      pending = null;
      status(data.error || "");
      if (data.error) dirty = true;
    }
    if (data.result && data.result.token !== result?.token) {
      const increased = result && data.result.fields.count > result.fields.count;
      result = data.result;
      const fields = read();
      dirty = Object.keys(fields).some(k => JSON.stringify(fields[k]) !== JSON.stringify(result.fields[k]));
      if (dirty) changed();
      const byId = new Map(result.people.map(p => [p.id,p]));
      chosen = chosen.map(p => byId.get(p.id) || p);
      const day = currentDay() || result.days.find(d => d.date === result.best) || result.days[0];
      pick(day, day.slots.find(s => s.start === selectedStart) || day.slots[0], increased);
    }
    refreshActions();
  };
}

export default function render(component) {
  const root = component.parentElement.querySelector(".finder");
  if (!instances.has(root)) instances.set(root, mount(root));
  instances.get(root)(component);
}
