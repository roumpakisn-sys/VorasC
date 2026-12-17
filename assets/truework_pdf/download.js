(() => {
    const {PDFDocument, PDFName, fontkit} = TrueworkPdf;
    const button = document.querySelector("#fillable-pdf-button");
    const status = document.querySelector("#fillable-pdf-status");
    const sheet = document.querySelector(".truework-sheet");
    const artwork = sheet.querySelector(".truework-background");

    async function createPdf() {
        const pdf = await PDFDocument.create();
        pdf.setTitle("Βεβαίωση Παράδοσης Έργου TRUEWORK");
        pdf.registerFontkit(fontkit);
        // Keep glyphs for later edits, including Greek letters absent from the initial values.
        const fontData = Uint8Array.from(atob("{{font}}"), character => character.charCodeAt(0));
        const font = await pdf.embedFont(fontData, {subset: false});
        const [width, height] = [595.28, 841.89];
        const page = pdf.addPage([width, height]);

        await artwork.decode();
        const canvas = document.createElement("canvas");
        canvas.width = artwork.naturalWidth;
        canvas.height = artwork.naturalHeight;
        canvas.getContext("2d").drawImage(artwork, 0, 0);
        const background = await pdf.embedJpg(canvas.toDataURL("image/jpeg", 0.96));
        page.drawImage(background, {x: 0, y: 0, width, height});

        const form = pdf.getForm();
        // Viewers resolve the fields' default font through the AcroForm resources.
        form.acroForm.dict.set(PDFName.of("DR"), pdf.context.obj({Font: {[font.name]: font.ref}}));
        const bounds = sheet.getBoundingClientRect();
        const scaleX = width / bounds.width;
        const scaleY = height / bounds.height;
        for (const input of sheet.querySelectorAll(".entry :is(input, textarea)")) {
            const field = form.createTextField(input.getAttribute("aria-label"));
            if (input.matches("textarea")) field.enableMultiline();
            field.setText(input.value);
            const box = input.parentElement.getBoundingClientRect();
            field.addToPage(page, {
                x: (box.left - bounds.left) * scaleX,
                y: (bounds.bottom - box.bottom) * scaleY,
                width: box.width * scaleX,
                height: box.height * scaleY,
                borderWidth: 0,
                backgroundColor: undefined,
                font,
            });
            field.setFontSize(input.dataset.bind === "date" ? 7 : 8);
        }
        form.updateFieldAppearances(font);
        return pdf.save();
    }

    button.addEventListener("click", async () => {
        button.disabled = true;
        status.textContent = "Δημιουργία PDF…";
        try {
            const data = await createPdf();
            const link = document.createElement("a");
            link.href = URL.createObjectURL(new Blob([data], {type: "application/pdf"}));
            link.download = "Βεβαίωση_Παράδοσης_Έργου_TRUEWORK.pdf";
            document.body.append(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(link.href), 60000);
            status.textContent = "Το PDF δημιουργήθηκε με επεξεργάσιμα πεδία.";
        } catch (error) {
            console.error("Could not create the TRUEWORK form PDF", error);
            status.textContent = "Η δημιουργία του PDF απέτυχε. Δοκίμασε ξανά.";
        } finally {
            button.disabled = false;
        }
    });
})();
