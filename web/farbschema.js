(() => {
    const wurzel = document.documentElement;
    const speicherschluessel = "preiswaechter-farbschema";
    const browserSchema = document.querySelector('meta[name="color-scheme"]');
    const browserfarben = document.querySelectorAll("meta[data-farbschema]");

    function setzeFarbschema(auswahl) {
        wurzel.dataset.theme = auswahl;
        browserSchema.content = auswahl === "auto" ? "light dark" : auswahl;
        for (const meta of browserfarben) {
            const schema = meta.dataset.farbschema;
            meta.media = auswahl === "auto" ? `(prefers-color-scheme: ${schema})`
                : auswahl === schema ? "all" : "not all";
        }
    }

    try {
        const gespeichert = localStorage.getItem(speicherschluessel);
        if (gespeichert === "light" || gespeichert === "dark") setzeFarbschema(gespeichert);
    } catch {
        // Bei gesperrtem Speicher gilt beim Laden die Systemeinstellung.
    }

    document.addEventListener("DOMContentLoaded", () => {
        const schalter = document.querySelector(".farbschema");
        schalter.querySelector(`input[value="${wurzel.dataset.theme}"]`).checked = true;
        schalter.addEventListener("change", ({target}) => {
            setzeFarbschema(target.value);
            try {
                localStorage.setItem(speicherschluessel, target.value);
            } catch {
                // Das gewählte Schema bleibt für die aktuelle Seite aktiv.
            }
        });
    });
})();
