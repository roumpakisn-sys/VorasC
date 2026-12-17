(() => {
    const {PDFDocument, PDFName, fontkit} = TrueworkPdf;
    const button = document.querySelector("#fillable-pdf-button");
    const status = document.querySelector("#fillable-pdf-status");
    const sheet = document.querySelector(".truework-sheet");
    const artwork = sheet.querySelector(".truework-background");

    function textFits(text, multiline, font, size, width, height) {
        const textWidth = text => font.widthOfTextAtSize(text, size);
        if (!multiline) return textWidth(text) <= width;

        let lineCount = 0;
        for (const paragraph of text.split(/\r?\n/)) {
            let line = "";
            lineCount++;
            for (const word of paragraph.trim().split(/\s+/)) {
                if (textWidth(word) > width) return false;
                const combined = line ? line + " " + word : word;
                if (textWidth(combined) <= width) {
                    line = combined;
                } else {
                    lineCount++;
                    line = word;
                }
            }
        }
        // pdf-lib places multiline baselines 1.2 font heights apart.
        return lineCount * font.heightAtSize(size) * 1.2 <= height;
    }

    async function createPdf(inputs) {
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
        const timeLabel = sheet.querySelector(".truework-time-label");
        const labelBox = timeLabel.getBoundingClientRect();
        page.drawText(timeLabel.textContent, {
            x: (labelBox.left - bounds.left) * scaleX,
            y: (bounds.bottom - labelBox.bottom) * scaleY + 2,
            size: 11,
            font,
        });
        for (const input of inputs) {
            const box = input.parentElement.getBoundingClientRect();
            const fieldWidth = box.width * scaleX;
            const fieldHeight = box.height * scaleY;
            const ink = input.nextElementSibling;
            const text = ink.textContent;
            const multiline = input.matches("textarea");
            const preferred = parseFloat(getComputedStyle(ink).fontSize) * scaleY;
            let size = Math.round(preferred * 100) / 100;
            while (size > 7.25 && !textFits(text, multiline, font, size, fieldWidth - 2, fieldHeight - 2)) {
                size = Math.max(7.25, size - 0.25);
            }
            if (!textFits(text, multiline, font, size, fieldWidth - 2, fieldHeight - 2)) {
                reportFieldOverflow(input, status);
                return null;
            }

            const field = form.createTextField(input.getAttribute("aria-label"));
            if (multiline) field.enableMultiline();
            field.setText(text);
            field.addToPage(page, {
                x: (box.left - bounds.left) * scaleX,
                y: (bounds.bottom - box.bottom) * scaleY,
                width: fieldWidth,
                height: fieldHeight,
                borderWidth: 0,
                borderColor: undefined,
                backgroundColor: undefined,
                font,
            });
            field.setFontSize(size);
        }
        form.updateFieldAppearances(font);
        return pdf.save();
    }

    button.addEventListener("click", async () => {
        const inputs = entryFields(sheet);
        if (!checkPrintableFields(inputs, status)) return;
        button.disabled = true;
        status.textContent = "Δημιουργία PDF…";
        try {
            const data = await createPdf(inputs);
            if (!data) return;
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
