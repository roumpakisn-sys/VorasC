const staffSuggestions = document.querySelector("#staff-suggestions");
const staffField = "[data-worker-name], [data-bind=crew]";
const nameKey = (name) => name.toLocaleLowerCase("el").normalize("NFD").replace(/\p{M}/gu, "").replaceAll("ς", "σ");
const activeStaff = preset.activeNames.map(name => ({name, key: nameKey(name)}));
let staffInput = null;
let highlighted = -1;

function nameRange(input) {
    const separateLines = input.hasAttribute("data-staff-lines");
    if (!separateLines && input.dataset.bind !== "crew") return [0, input.value.length];
    const caret = input.selectionStart;
    const start = input.value.slice(0, caret).search(separateLines ? /[^\n]*$/ : /[^,\n]*$/);
    const nextSeparator = input.value.slice(caret).search(separateLines ? /\n/ : /[,\n]/);
    return [start, nextSeparator < 0 ? input.value.length : caret + nextSeparator];
}

function hideStaffSuggestions() {
    if (staffInput) {
        staffInput.removeAttribute("aria-activedescendant");
    }
    staffSuggestions.hidden = true;
    staffInput = null;
}

function showStaffSuggestions(input) {
    hideStaffSuggestions();
    const [start, end] = nameRange(input);
    const query = nameKey(input.value.slice(start, end).trim());
    const words = query.split(/\s+/);
    const matches = activeStaff.filter(({key}) => words.every(word => key.includes(word))).slice(0, 8);
    if (!matches.length) return;

    staffInput = input;
    highlighted = -1;
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", staffSuggestions.id);
    staffSuggestions.replaceChildren(...matches.map(({name}, index) => {
        const option = document.createElement("div");
        option.id = staffSuggestions.id + "-" + index;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");
        option.textContent = name;
        return option;
    }));
    staffSuggestions.hidden = false;
    positionStaffSuggestions();
}

function positionStaffSuggestions() {
    if (!staffInput) return;
    const rect = staffInput.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= innerHeight) {
        hideStaffSuggestions();
        return;
    }
    const height = staffSuggestions.offsetHeight;
    staffSuggestions.style.left = Math.max(4, Math.min(rect.left, innerWidth - staffSuggestions.offsetWidth - 4)) + "px";
    staffSuggestions.style.top = (rect.bottom + height + 4 <= innerHeight
        ? rect.bottom + 3 : Math.max(4, rect.top - height - 3)) + "px";
}

function chooseStaff(option) {
    const input = staffInput;
    const [start, end] = nameRange(input);
    const lead = input.dataset.bind === "crew" && start && input.value[start - 1] === "," ? " " : "";
    const nextLine = input.hasAttribute("data-staff-lines") && end === input.value.length ? "\n" : "";
    input.setRangeText(lead + option.textContent + nextLine, start, end, "end");
    input.dispatchEvent(new Event("input", {bubbles: true}));
    hideStaffSuggestions();
}

document.addEventListener("focusin", event => {
    if (event.target.matches(staffField)) showStaffSuggestions(event.target);
});
document.addEventListener("click", event => {
    const option = event.target.closest("#staff-suggestions [role=option]");
    if (option && staffInput) chooseStaff(option);
    else if (event.target.matches(staffField)) showStaffSuggestions(event.target);
    else hideStaffSuggestions();
});
document.addEventListener("input", event => {
    if (event.target.matches(staffField)) showStaffSuggestions(event.target);
});
document.addEventListener("focusout", hideStaffSuggestions);
window.addEventListener("scroll", event => {
    if (event.target !== staffSuggestions) positionStaffSuggestions();
}, true);
window.addEventListener("resize", positionStaffSuggestions);
staffSuggestions.addEventListener("pointerdown", event => event.preventDefault());

document.addEventListener("keydown", event => {
    if (event.target !== staffInput) return;
    if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        hideStaffSuggestions();
    } else if (event.key === "Enter" && highlighted >= 0) {
        event.preventDefault();
        chooseStaff(staffSuggestions.children[highlighted]);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const options = [...staffSuggestions.children];
        const move = event.key === "ArrowDown" ? 1 : -1;
        highlighted = highlighted < 0 ? (move > 0 ? 0 : options.length - 1)
            : (highlighted + move + options.length) % options.length;
        options.forEach((option, index) => option.setAttribute("aria-selected", String(index === highlighted)));
        staffInput.setAttribute("aria-activedescendant", options[highlighted].id);
        options[highlighted].scrollIntoView({block: "nearest"});
    }
});
