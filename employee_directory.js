const instances = new WeakMap();
const collator = new Intl.Collator("el", { sensitivity: "base" });
const fold = value => String(value ?? "").normalize("NFD").replace(/\p{M}/gu, "").toLocaleUpperCase("el");
const digits = value => value.replace(/\D/g, "");
const fields = ["first_name", "last_name", "position", "phone", "id_number", "status", "is_external_crew"];
const roleIcons = new Map([
  ["ΟΔΗΓΟΣ", "driver"],
  ["ΕΠΟΠΤΗΣ", "supervisor"],
  ["ΕΠΟΠΤΡΙΑ", "supervisor"],
  ["ΕΡΓΑΤΗΣ", "worker"],
  ["ΕΡΓΑΤΡΙΑ", "worker"],
]);

function element(tag, value, className = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = className;
  return node;
}

function avatar(employee, className = "avatar") {
  const names = employee.name.split(/\s+/);
  const initials = names.length > 1 ? [names[0], names.at(-1)] : names;
  const symbol = element("span", fold(initials.map(part => [...part][0]).join("")), className);
  symbol.setAttribute("aria-hidden", "true");

  const role = roleIcons.get(fold(employee.position).trim());
  if (role) symbol.append(element("span", "", `avatar-role avatar-role-${role}`));
  return symbol;
}

function mount(root) {
  const query = root.querySelector("#employee-query");
  const count = root.querySelector("#employee-count");
  const results = root.querySelector("#employee-results");
  const profile = root.querySelector("#employee-profile");
  const form = root.querySelector("#employee-form");
  const notice = root.querySelector("#employee-notice");
  const addButton = root.querySelector("#employee-add");
  const cancel = root.querySelector("#employee-cancel");
  const submit = form.querySelector('button[type="submit"]');
  const fieldset = form.querySelector("fieldset");
  const heading = root.querySelector("#employee-form-title");
  const inputs = Object.fromEntries(fields.map(name => [name, form.elements.namedItem(name)]));
  let employees = [];
  let positions = [];
  let statuses = [];
  let setTriggerValue;
  let selectedId = null;
  let draftTarget = null;
  let pending = false;
  let seenResponse = null;

  function message(text = "", error = false) {
    notice.textContent = text;
    notice.hidden = !text;
    notice.classList.toggle("notice-error", error);
  }

  function showProfile() {
    profile.hidden = !form.hidden;
    if (profile.hidden) return;
    const selected = employees.find(employee => employee.id === selectedId);
    if (!selected) {
      profile.replaceChildren(element("p", "Επίλεξε υπάλληλο για να δεις τα στοιχεία του.", "hint"));
      return;
    }

    const identity = element("div", "", "profile-identity");
    identity.append(element("h2", selected.name));
    if (selected.position) {
      identity.append(element("p", selected.position, "profile-role"));
    }
    const header = element("div", "", "profile-head");
    const statusClass = fold(selected.status) === "ΕΝΕΡΓΟΣ" ? "status status-active" : "status";
    header.append(avatar(selected, "avatar avatar-large"), identity,
      element("span", selected.status, statusClass));

    const details = document.createElement("dl");
    for (const [label, value] of [
      ["Κινητό", selected.phone],
      ["Αρ. ταυτότητας", selected.id_number],
      ["Εξωτερικό συνεργείο", selected.is_external_crew ? "Ναι" : "Όχι"]
    ]) {
      const field = document.createElement("div");
      field.append(element("dt", label), element("dd", value || "—"));
      details.append(field);
    }
    const actions = element("div", "", "profile-actions");
    const edit = element("button", "Επεξεργασία στοιχείων", "action");
    edit.type = "button";
    edit.onclick = () => openEditor(selected);
    actions.append(edit);
    profile.replaceChildren(header, details, actions);
  }

  function setOptions(input, options, value) {
    const choices = options.includes(value) ? options : [...options, value];
    input.replaceChildren(...choices.map(choice => {
      const item = element("option", choice || "—");
      item.value = choice;
      return item;
    }));
    input.value = value;
  }

  function fillEditor(target, values) {
    draftTarget = target;
    heading.textContent = target.operation === "add" ? "Νέος υπάλληλος" : "Επεξεργασία υπαλλήλου";
    for (const name of ["first_name", "last_name", "phone", "id_number"]) {
      inputs[name].value = values[name] ?? "";
    }
    inputs.last_name.required = target.operation === "add";
    setOptions(inputs.position, positions, values.position ?? positions[0]);
    setOptions(inputs.status, statuses, values.status ?? statuses[0]);
    inputs.is_external_crew.checked = Boolean(values.is_external_crew);
    form.hidden = false;
    showProfile();
  }

  function openEditor(selected) {
    if (pending) return;
    message();
    if (selected) {
      const [first, ...last] = selected.name.split(/\s+/);
      fillEditor({ operation: "edit", employee_id: selected.id, version: selected.version },
        { ...selected, first_name: first, last_name: last.join(" ") });
    } else {
      fillEditor({ operation: "add", employee_id: crypto.randomUUID() }, {});
    }
    inputs.first_name.focus();
  }

  function closeEditor() {
    draftTarget = null;
    form.hidden = true;
    showProfile();
  }

  function matchesSearch(employee, search) {
    const words = fold(search).split(/\s+/).filter(Boolean);
    const phone = /^[+\d\s().-]+$/.test(search) ? digits(search) : "";
    return words.every(word => employee.searchable.includes(word))
      || Boolean(phone && employee.phoneDigits.includes(phone));
  }

  function renderResults() {
    const search = query.value.trim();
    const matches = employees.filter(employee => matchesSearch(employee, search));
    if (form.hidden && !matches.some(employee => employee.id === selectedId)) {
      selectedId = null;
    }
    const items = document.createDocumentFragment();
    for (const employee of matches) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.disabled = pending;
      button.setAttribute("aria-pressed", String(employee.id === selectedId));
      const caption = document.createElement("span");
      caption.append(element("strong", employee.name, "row-name"));
      if (employee.position) caption.append(element("span", employee.position, "row-role"));
      button.append(avatar(employee), caption);
      button.onclick = () => {
        if (pending) return;
        results.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
        button.setAttribute("aria-pressed", "true");
        selectedId = employee.id;
        message();
        closeEditor();
      };
      item.append(button);
      items.append(item);
    }
    results.replaceChildren(items);
    results.hidden = matches.length === 0;
    count.textContent = matches.length ? "Αποτελέσματα: " + matches.length : "Δεν βρέθηκαν υπάλληλοι.";
    showProfile();
  }

  function setPending(value) {
    pending = value;
    query.disabled = addButton.disabled = submit.disabled = cancel.disabled = fieldset.disabled = value;
    submit.textContent = value ? "Αποθήκευση…" : "Αποθήκευση";
  }

  query.oninput = () => {
    if (form.hidden) message();
    renderResults();
  };
  addButton.onclick = () => openEditor();
  cancel.onclick = () => {
    message();
    closeEditor();
    renderResults();
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (pending || !draftTarget) return;
    const values = Object.fromEntries(fields.map(name => [
      name, name === "is_external_crew" ? inputs[name].checked : inputs[name].value,
    ]));
    setPending(true);
    message("Αποθήκευση…");
    renderResults();
    window.dispatchEvent(new CustomEvent("staff-app-save"));
    setTriggerValue("save", {
      ...draftTarget, request_id: crypto.randomUUID(), query: query.value, fields: values,
    });
  };

  return component => {
    setTriggerValue = component.setTriggerValue;
    const data = component.data;
    positions = data.positions;
    statuses = data.statuses;
    employees = [...data.employees].sort((a, b) => collator.compare(a.name, b.name)).map(employee => ({
      ...employee,
      searchable: fold([employee.name, employee.position, employee.phone, employee.id_number].join(" ")),
      phoneDigits: digits(employee.phone),
    }));
    const response = data.response;
    if (response && response.request_id !== seenResponse) {
      seenResponse = response.request_id;
      setPending(false);
      query.value = response.query;
      if (response.error) {
        const { operation, employee_id, version, fields: draft } = response.draft;
        selectedId = operation === "edit" ? employee_id : null;
        fillEditor({ operation, employee_id, version }, draft);
        message(response.error, true);
      } else {
        selectedId = response.employee_id;
        const selected = employees.find(employee => employee.id === selectedId);
        if (selected && !matchesSearch(selected, query.value.trim())) query.value = "";
        closeEditor();
        message(response.message);
      }
    }
    renderResults();
  };
}

export default function render(component) {
  const root = component.parentElement.querySelector(".directory");
  if (!instances.has(root)) instances.set(root, mount(root));
  instances.get(root)(component);
}
