export default function ({parentElement, data, setStateValue}) {
    const content = parentElement.querySelector(".viber-content");
    const status = parentElement.querySelector('[role="status"]');
    const manual = parentElement.querySelector("textarea");
    const excluded = new Set(data.excluded);
    const {header, entries, footer, empty} = data;
    const layout = JSON.stringify([header, entries, footer, empty]);

    function paragraph(text) {
        const node = document.createElement("p");
        node.textContent = text;
        return node;
    }

    if (content.dataset.layout !== layout) {
        const rows = entries.map(({project, heading, details}) => {
            const row = document.createElement("article");
            const label = document.createElement("label");
            const checkbox = document.createElement("input");
            checkbox.type = "checkbox";
            checkbox.value = project;
            label.append(checkbox, heading);
            row.append(label, paragraph(details));
            return row;
        });
        content.replaceChildren(paragraph(header), ...rows);
        if (!entries.length) content.append(paragraph(empty));
        if (footer) content.append(paragraph(footer));
        content.dataset.layout = layout;
        status.textContent = "";
        manual.hidden = true;
    }

    const checkboxes = content.querySelectorAll("input");
    function refreshChecks() {
        for (const checkbox of checkboxes) {
            checkbox.checked = !excluded.has(checkbox.value);
            checkbox.closest("article").toggleAttribute("data-excluded", !checkbox.checked);
        }
    }
    refreshChecks();

    content.onchange = event => {
        const checkbox = event.target;
        if (checkbox.checked) excluded.delete(checkbox.value);
        else excluded.add(checkbox.value);
        refreshChecks();
        status.textContent = "";
        manual.hidden = true;
        setStateValue("excluded", [...excluded]);
    };

    parentElement.querySelector(".viber-copy button").onclick = async () => {
        const selected = entries.filter(entry => !excluded.has(entry.project));
        const blocks = selected.length ? selected.map(entry => entry.heading + "\n" + entry.details) : [empty];
        const text = [header, ...blocks, footer].filter(Boolean).join("\n\n")
            + (footer || !selected.length ? "\n" : "\n\n");
        try {
            await navigator.clipboard.writeText(text);
            status.textContent = "Αντιγράφηκε";
            manual.hidden = true;
        } catch {
            manual.value = text;
            manual.hidden = false;
            manual.select();
            status.textContent = "Χρησιμοποίησε Ctrl+C για αντιγραφή.";
        }
    };
}
