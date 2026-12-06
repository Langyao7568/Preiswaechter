"use strict";

const inhalt = document.querySelector("#inhalt");
const meldung = document.querySelector("#meldung");
const geld = new Intl.NumberFormat("de-DE", {style: "currency", currency: "EUR"});
const datum = new Intl.DateTimeFormat("de-DE", {dateStyle: "short", timeStyle: "short"});
const esc = wert => String(wert ?? "").replace(/[&<>"']/g, zeichen => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[zeichen]);
const euro = wert => wert == null || !Number.isFinite(Number(wert)) ? "—" : geld.format(Number(wert));
const jaNein = wert => wert === true ? "Ja" : wert === false ? "Nein" : "Unbekannt";
const knapp = (wert, standard = "—") => wert == null || wert === "" ? standard : esc(wert);
const produktPfad = id => `/api/produkte/${encodeURIComponent(id)}`;
const produktLink = id => `#produkt/${encodeURIComponent(id)}`;
const leer = satz => `<p class="karte leer">${esc(satz)}</p>`;
let token;
let ansicht = 0;
let meldungszeit;
let whatsappStatus;
let dashboardDaten;
let dashboardAbruf;
let pruefanforderung = false;
let eigenerPrueflauf = false;
let dashboardPreisstand = new Map();
const dashboardFragmente = new WeakMap();

const symbole = {
    check: '<path d="m5 10 3 3 7-7"/>',
    price: '<path d="M5 7h10m-4-4 4 4-4 4M15 13H5m4-4-4 4 4 4"/>',
    error: '<path d="M10 6v4m0 3h.01"/><circle cx="10" cy="10" r="7"/>',
    blocked: '<circle cx="10" cy="10" r="7"/><path d="m5 5 10 10"/>',
    package: '<path d="M3 6.5 10 3l7 3.5v7L10 17l-7-3.5zm0 0 7 3.5 7-3.5M10 10v7m-3.5-12.25 7 3.5"/>',
    clock: '<circle cx="10" cy="10" r="7"/><path d="M10 6v4l2.5 1.5"/>',
    chart: '<path d="M3 3v14h14M6 12l3-4 4 2 4-5"/>',
    tag: '<path d="M3 4v5l7.5 7.5L17 10l-7-7H4a1 1 0 0 0-1 1Zm3.5 2.5h.01"/>',
    arrow: '<path d="M16 10H4m5 5-5-5 5-5"/>',
    settings: '<path d="M4 5h12M4 10h12M4 15h12m-8-12v4m4 1v4m-5 1v4"/>',
    plus: '<path d="M10 4v12M4 10h12"/>',
    external: '<path d="M11 4h5v5m0-5-7 7m7 1v4H4V4h4"/>',
    activity: '<path d="M2 10h4l2-5 4 10 2-5h4"/>',
    pause: '<path d="M8 6v8m4-8v8"/><circle cx="10" cy="10" r="7"/>',
    edit: '<path d="m4 12-1 5 5-1 9-9-4-4zm7-7 4 4"/>',
    filter: '<path d="M3 5h14l-5 6v4l-4 2v-6z"/>',
    chevron: '<path d="m8 5 5 5-5 5"/>',
};

function ikon(name) {
    return symbole[name] ? `<svg class="ikon" width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor"
        stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${symbole[name]}</svg>` : "";
}

const marke = (text, art = "", icon = "") => `<span class="markierung ${art}">${ikon(icon)}${esc(text)}</span>`;
const kennzahl = (titel, wert) => `<div><dt>${esc(titel)}</dt><dd>${esc(wert)}</dd></div>`;

function zeit(wert, standard = "—") {
    if (wert == null) return standard;
    const tag = new Date(typeof wert === "number" ? wert * 1000 : wert);
    return Number.isNaN(tag.getTime()) ? standard : datum.format(tag);
}

function quellenLink(quelle) {
    const name = esc(quelle.name);
    try {
        const url = new URL(quelle.url);
        if (["https:", "http:"].includes(url.protocol)) {
            return `<a href="${esc(url.href)}" target="_blank" rel="noopener noreferrer" translate="no">${name}<span class="sr-only"> (neuer Tab)</span></a>`;
        }
    } catch { /* Alte Einträge ohne gültigen Link behalten ihren Namen. */ }
    return `<span translate="no">${name}</span>`;
}

function benachrichtigen(text, fehler = false) {
    clearTimeout(meldungszeit);
    meldung.textContent = text;
    meldung.classList.toggle("fehler", fehler);
    if (!fehler && text) meldungszeit = setTimeout(() => { meldung.textContent = ""; }, 7000);
}

async function api(pfad, methode = "GET", daten = {}) {
    const optionen = {method: methode, cache: "no-store"};
    if (methode !== "GET") {
        optionen.headers = {"Content-Type": "application/json", "X-CSRF-Token": token};
        optionen.body = JSON.stringify(daten);
    }
    const antwort = await fetch(pfad, optionen).catch(() => {
        throw new Error("Der Preiswächter ist nicht erreichbar. Prüfe, ob der lokale Dienst läuft.");
    });
    const ergebnis = await antwort.json().catch(() => {
        throw new Error("Der Preiswächter hat keine lesbare Antwort geliefert. Versuche es erneut.");
    });
    if (!antwort.ok) throw new Error(ergebnis.fehler || "Die Anfrage konnte nicht verarbeitet werden. Versuche es erneut.");
    return ergebnis;
}

function leiste(titel, aktionen = "", rueckweg = "", produktname = false) {
    return `<header class="seitenkopf">${rueckweg}
        <div class="zeile"><h1 id="seitentitel"${produktname ? ' translate="no"' : ""}>${esc(titel)}</h1>${aktionen ? `<div class="aktionen">${aktionen}</div>` : ""}</div>
    </header>`;
}

function versandkostenOffenImLimit(produkt) {
    return produkt.bester_preis_zzgl_versand && produkt.bester_preis != null && Number(produkt.bester_preis) <= Number(produkt.preis_max);
}

function besterBestaetigterPreis(produkt) {
    let preis = Infinity;
    for (const ergebnis of Object.values(produkt.ergebnisse ?? {})) {
        if (ergebnis.fehler || ergebnis.blockiert) continue;
        for (const angebot of ergebnis.angebote ?? []) {
            if (bestaetigterTreffer(angebot, produkt.preis_max)) preis = Math.min(preis, Number(angebot.gesamtpreis));
        }
    }
    return Number.isFinite(preis) ? preis : null;
}

function angebotStatus(produkt) {
    if (produkt.bester_preis == null) {
        return produkt.letzte_pruefung
            ? {art: "", icon: "package", titel: "Kein lieferbarer Preis"}
            : {art: "", icon: "clock", titel: "Prüfung ausstehend"};
    }
    if (Number(produkt.bester_preis) <= Number(produkt.preis_max)) {
        if (produkt.bester_preis_zzgl_versand && produkt.bester_bestaetigter_preis == null) {
            return {art: "warnung", icon: "tag", titel: "Im Limit, Versand offen"};
        }
        return {art: "positiv", icon: "check", titel: "Treffer im Preislimit"};
    }
    return {art: "warnung", icon: "price", titel: "Über dem Preislimit"};
}

function preisZusatz(produkt) {
    if (produkt.bester_preis == null) {
        return produkt.letzte_pruefung ? "Kein Preis für eine Lieferung nach Deutschland erfasst." : "Die erste Prüfung steht noch aus.";
    }
    if (produkt.bester_bestaetigter_preis != null) return "Günstigster bestätigter Gesamtpreis";
    return produkt.bester_preis_zzgl_versand ? "Bester lieferbarer Preis, zzgl. Versand" : "Bester lieferbarer Preis, inkl. Versand";
}

function statusHighlight(produkt) {
    if (versandkostenOffenImLimit(produkt)) produkt = {...produkt, bester_bestaetigter_preis: besterBestaetigterPreis(produkt)};
    const status = angebotStatus(produkt);
    return `<div class="karte angebotsfokus${status.art === "positiv" ? " hat-treffer" : ""}">
        <div class="zeile">${marke(status.titel, status.art, status.icon)}${produkt.aktiv ? "" : marke("Pausiert", "", "pause")}</div>
        <div><p class="preis">${euro(produkt.bester_bestaetigter_preis ?? produkt.bester_preis)}</p><p class="preiszusatz">${preisZusatz(produkt)}</p></div>
        <dl class="daten">${kennzahl("Preisgrenze", euro(produkt.preis_max))}${kennzahl("Letzte Prüfung", zeit(produkt.letzte_pruefung, "Ausstehend"))}</dl>
    </div>`;
}

function botText(bot) {
    if (bot.prueft) return ["Prüfung läuft", "", "activity"];
    if (bot.angefordert) return ["Prüfung vorgemerkt", "", "clock"];
    if (bot.fehler) return ["Prüfung mit Fehler beendet", "fehler", "error"];
    if (bot.pausiert || bot.isolated) return ["Prüfung pausiert", "warnung", "pause"];
    return ["Wächter läuft", "positiv", "activity"];
}

function produktKarte(produkt) {
    const status = angebotStatus(produkt);
    return `<article class="karte produkt${status.art === "positiv" ? " hat-treffer" : ""}">
        <div class="produkt-kopf">
            <h3 translate="no"><a class="produkt-link" href="${produktLink(produkt.id)}" aria-describedby="status-${esc(produkt.id)}">${esc(produkt.name)}</a></h3>
            <span class="produkt-pfeil">${ikon("chevron")}</span>
        </div>
        <div class="produkt-status" id="status-${esc(produkt.id)}">${marke(status.titel, status.art, status.icon)}${produkt.aktiv ? "" : marke("Pausiert", "", "pause")}</div>
        <div><p class="preis">${euro(produkt.bester_bestaetigter_preis ?? produkt.bester_preis)}</p>
            <p class="preiszusatz">${preisZusatz(produkt)}</p></div>
        <dl class="daten">${kennzahl("Preisgrenze", euro(produkt.preis_max))}${kennzahl("Letzte Prüfung", zeit(produkt.letzte_pruefung, "Ausstehend"))}</dl>
    </article>`;
}

function sortierteProdukte(produkte) {
    const rang = produkt => ({positiv: 0, warnung: 1, "": 2})[angebotStatus(produkt).art];
    return [...produkte].sort((a, b) => rang(a) - rang(b));
}

function dashboardTreffer(produkte) {
    const treffer = produkte.filter(produkt => angebotStatus(produkt).art === "positiv").length;
    const mitOffenemVersand = produkte.filter(produkt =>
        versandkostenOffenImLimit(produkt) && produkt.bester_bestaetigter_preis == null).length;
    const geprueft = produkte.some(produkt => produkt.letzte_pruefung);
    const einige = treffer === 1 ? "Produkt im Preislimit" : "Produkte im Preislimit";
    const titel = treffer ? einige : geprueft ? "Kein bestätigter Treffer im Preislimit" : produkte.length ? "Erste Prüfung ausstehend" : "Noch keine Produkte";
    const zusatz = treffer ? "Lieferbar nach Deutschland laut letzter Prüfung." : geprueft ? "Stand der jeweils letzten Prüfung." : "";
    return `<div class="treffer-signal${treffer ? " hat-treffer" : ""}">${ikon(treffer ? "check" : "tag")}</div>
        <div><h2>${treffer ? `${treffer} ` : ""}${titel}</h2>${zusatz ? `<p>${zusatz}</p>` : ""}
        ${mitOffenemVersand ? `<p>${mitOffenemVersand} ${mitOffenemVersand === 1 ? "Produkt im Limit mit offenem Versand" : "Produkte im Limit mit offenem Versand"}.</p>` : ""}</div>`;
}

function dashboardBot(bot) {
    const [status, art, icon] = botText(bot);
    return `<div class="bot-kopf"><h2>Bot-Status</h2>${marke(status, art, icon)}</div>
        <dl class="daten">
            ${kennzahl("Letzte Prüfung", zeit(bot.letzte_pruefung, "Ausstehend"))}
            ${kennzahl("Nächste Prüfung", zeit(bot.naechste_pruefung, bot.prueft ? "Nach diesem Lauf" : bot.pausiert ? "Pausiert" : "Ausstehend"))}
        </dl>${bot.fehler ? `<p class="bot-fehler">${esc(bot.fehler)}</p>` : ""}`;
}

function dashboardProdukte(produkte) {
    return produkte.length ? `<div class="liste">${sortierteProdukte(produkte).map(produktKarte).join("")}</div>`
        : leer("Lege ein Produkt mit einer Preisgrenze an, um die Überwachung zu starten.");
}

function dashboard({bot, produkte}) {
    return `${leiste("Preisübersicht", `<button type="button" class="knopf haupt pruefknopf" data-aktion="pruefen">${ikon("activity")}<span>Jetzt prüfen</span></button>`)}
    <p id="dashboard-fehler" class="dashboard-fehler" role="status"></p>
    <p id="dashboard-bot-ansage" class="sr-only" role="status"></p>
    <div class="preislage">
        <section id="dashboard-treffer" class="trefferlage" aria-label="Angebote im Preislimit">${dashboardTreffer(produkte)}</section>
        <section id="dashboard-bot" class="bot-panel" aria-label="Bot-Status">${dashboardBot(bot)}</section>
    </div>
    <section class="bereich produktbereich" aria-labelledby="produktliste-titel">
        <div class="zeile"><h2 id="produktliste-titel">Produkte <span id="produktzahl" class="anzahl">${produkte.length}</span></h2>
            <a class="knopf" href="#produkt/anlegen">${ikon("plus")}Produkt anlegen</a></div>
        <div id="dashboard-produkte">${dashboardProdukte(produkte)}</div>
    </section>`;
}

function tabelle(titel, spalten, zeilen, art = "") {
    return `<div class="tabellenrahmen ${art}${zeilen.length > 50 ? " lange-tabelle" : ""}">
        <table role="table">
            <caption class="sr-only">${esc(titel)}</caption>
            <thead role="rowgroup"><tr role="row">${spalten.map(({titel, klasse = ""}) =>
                `<th class="${klasse}" role="columnheader" scope="col">${esc(titel)}</th>`).join("")}</tr></thead>
            <tbody role="rowgroup">${zeilen.join("")}</tbody>
        </table>
    </div>`;
}

function tabellenZeile(spalten, zellen, art = "") {
    return `<tr role="row" class="${art}">${spalten.map(({titel, klasse = ""}, index) => {
        const label = index ? `<span class="tabellenlabel" aria-hidden="true">${esc(titel)}</span>` : "";
        const zelleninhalt = `<div class="tabellenwert">${zellen[index]}</div>`;
        return index ? `<td role="cell" class="${klasse}">${label}${zelleninhalt}</td>`
            : `<th role="rowheader" class="${klasse}" scope="row">${zelleninhalt}</th>`;
    }).join("")}</tr>`;
}

function preiswert(wert) {
    const preis = wert == null || wert === "" ? NaN : Number(wert);
    return Number.isFinite(preis) && preis >= 0 ? preis : null;
}

function sortierpreis(angebot) {
    if (angebot?.preis_netto) return Infinity;
    return preiswert(angebot?.gesamtpreis) ?? preiswert(angebot?.preis) ?? Infinity;
}

function trefferfaehig(angebot) {
    return angebot?.lieferbar === true && !angebot.b_ware && !angebot.preis_netto;
}

function bestaetigterTreffer(angebot, preisgrenze) {
    const gesamtpreis = preiswert(angebot.gesamtpreis);
    return trefferfaehig(angebot) && angebot.versand_nach_de === true && gesamtpreis != null && gesamtpreis <= preisgrenze;
}

function bestesAngebot(ergebnis, preisgrenze) {
    return [...(ergebnis?.angebote ?? [])].sort((a, b) => (
        Number(bestaetigterTreffer(b, preisgrenze)) - Number(bestaetigterTreffer(a, preisgrenze))
        || Number(trefferfaehig(b) && b.versand_nach_de === true) - Number(trefferfaehig(a) && a.versand_nach_de === true)
        || Number(trefferfaehig(b)) - Number(trefferfaehig(a))
        || Number(b.lieferbar === true) - Number(a.lieferbar === true)
        || sortierpreis(a) - sortierpreis(b)
    ))[0];
}

function angebotsHinweise(angebot) {
    const hinweise = [];
    if (angebot?.lieferbar === "vorbestellung") {
        hinweise.push(angebot.lieferdatum ? `Vorbestellung ab ${angebot.lieferdatum}` : "Vorbestellung");
    }
    if (angebot?.b_ware) hinweise.push("B-Ware");
    if (angebot?.preis_netto) hinweise.push("Preis netto - bitte prüfen");
    return hinweise;
}

function versandText(angebot) {
    const einzelpreis = preiswert(angebot?.preis);
    const gesamtpreis = preiswert(angebot?.gesamtpreis);
    if (einzelpreis == null) return "—";
    if (gesamtpreis == null) return "Kosten offen";
    const versand = (Math.round(gesamtpreis * 100) - Math.round(einzelpreis * 100)) / 100;
    if (versand < 0) return "—";
    return versand === 0 ? "Kostenlos" : euro(versand);
}

const quellenSpalten = [
    {titel: "Händler", klasse: "spalte-haendler"}, {titel: "Status", klasse: "spalte-status"},
    {titel: "Preis", klasse: "zahl spalte-preis"}, {titel: "Versand", klasse: "zahl spalte-versand"},
    {titel: "Letzte Prüfung", klasse: "zahl spalte-zeit"},
];
const quellenFilter = [
    ["alle", "Alle Quellen"], ["treffer", "Nur Treffer"], ["lieferbar", "Nach DE lieferbar"], ["fehler", "Nur Fehler"],
];
const quellenSortierung = [
    ["treffer", "Treffer zuerst"], ["guenstig", "Preis aufsteigend"], ["teuer", "Preis absteigend"],
    ["haendler", "Händler A–Z"], ["neu", "Zuletzt geprüft"],
];
const haendlerSortierung = new Intl.Collator("de-DE", {numeric: true, sensitivity: "base"});
const quellenRang = {treffer: 0, versandOffen: 1, zuTeuer: 2, nichtLieferbar: 3, ohneDaten: 4};
const quellenHervorhebung = {
    [quellenRang.treffer]: "quellen-treffer",
    [quellenRang.versandOffen]: "quellen-versand-offen",
};

function datumWert(wert) {
    return wert == null ? NaN : new Date(typeof wert === "number" ? wert * 1000 : wert).getTime();
}

function quellenStatus(ergebnis, angebot, preisgrenze, hinweis) {
    const {treffer, versandOffen, zuTeuer, nichtLieferbar, ohneDaten} = quellenRang;
    if (!ergebnis) return [ohneDaten, "Ausstehend", "", "clock"];
    if (ergebnis.blockiert) return [ohneDaten, "Blockiert", "fehler", "blocked"];
    if (ergebnis.fehler) return [ohneDaten, "Abruffehler", "fehler", "error"];
    if (!angebot) return [ohneDaten, "Kein Angebot erkannt", "", "package"];
    if (hinweis) return [nichtLieferbar, hinweis, "warnung", angebot.lieferbar === "vorbestellung" ? "clock" : "tag"];
    if (angebot.lieferbar === false) return [nichtLieferbar, "Nicht lieferbar", "", "package"];
    if (angebot.lieferbar !== true) return [ohneDaten, "Lieferstatus offen", "", "clock"];
    if (angebot.versand_nach_de === false) return [nichtLieferbar, "Kein Versand nach DE", "warnung", "package"];
    if (angebot.versand_nach_de !== true) return [ohneDaten, "Versand nach DE offen", "warnung", "clock"];
    const preis = sortierpreis(angebot);
    if (!Number.isFinite(preis)) return [ohneDaten, "Preis fehlt", "warnung", "tag"];
    if (bestaetigterTreffer(angebot, preisgrenze)) return [treffer, "Treffer", "positiv", "check"];
    if (preis <= preisgrenze) return [versandOffen, "Im Limit, Versand offen", "warnung", "price"];
    return [zuTeuer, "Zu teuer", "warnung", "price"];
}

function quellenAuswahl(produkt) {
    return produkt.quellen.map(quelle => {
        const ergebnis = produkt.ergebnisse[quelle.id];
        const angebot = bestesAngebot(ergebnis, produkt.preis_max);
        const [hinweis, ...weitereHinweise] = angebotsHinweise(angebot);
        const [rang, ...status] = quellenStatus(ergebnis, angebot, produkt.preis_max, hinweis);
        const fehler = Boolean(ergebnis?.fehler || ergebnis?.blockiert);
        const lieferbar = !fehler && trefferfaehig(angebot) && angebot.versand_nach_de === true;
        return {quelle, ergebnis, angebot, status, weitereHinweise, rang, fehler, lieferbar, treffer: rang === quellenRang.treffer};
    });
}

function quellenZeile({quelle, ergebnis, angebot, status, weitereHinweise, rang}) {
    const anzahl = ergebnis?.angebote?.length ?? 0;
    const land = angebot?.land ?? quelle.land;
    const haendler = angebot?.haendler;
    const anbieter = haendler && haendlerSortierung.compare(haendler, quelle.name) !== 0 ? haendler : null;
    const de = angebot ? angebot.versand_nach_de : quelle.versand_nach_de;
    const versandDE = de === true ? "Nach DE" : de === false ? "Nicht nach DE" : "Nach DE ungeklärt";
    const basispreis = preiswert(angebot?.preis);
    const gesamtpreis = preiswert(angebot?.gesamtpreis);
    const preisnotiz = angebot?.preis_netto ? "" : gesamtpreis == null ? (basispreis == null ? "" : "zzgl. Versand")
        : (basispreis != null && basispreis !== gesamtpreis ? `${euro(basispreis)} Artikelpreis` : "Gesamtpreis");
    const preis = euro(gesamtpreis ?? basispreis);
    const notiz = text => text ? `<span class="tabellennotiz">${esc(text)}</span>` : "";
    return tabellenZeile(quellenSpalten, [
        `<span class="haendlername" title="${esc(quelle.name)}" translate="no">${quellenLink(quelle)}</span>
            ${anbieter ? `<span class="tabellennotiz haendlername" title="${esc(anbieter)}" translate="no">${esc(anbieter)}</span>` : ""}
            ${land || anzahl > 1 ? `<span class="tabellennotiz quellen-meta">${land ? `<span>${esc(land)}</span>` : ""}
                ${anzahl > 1 ? `<span>${anzahl} Angebote</span>` : ""}</span>` : ""}`,
        `${marke(...status)}${weitereHinweise.map(notiz).join("")}${notiz(ergebnis?.fehler)}`,
        `<span class="tabellenpreis">${preis}</span>${notiz(preisnotiz)}`,
        `${basispreis != null ? `<span>${esc(versandText(angebot))}</span>` : ""}${notiz(versandDE)}`,
        esc(zeit(ergebnis?.zeit, "Ausstehend")),
    ], quellenHervorhebung[rang]);
}

function quellenErgebnisse(auswahl, filter, sortierung) {
    const sichtbar = filter === "alle" ? [...auswahl] : auswahl.filter(zeile => zeile[filter]);
    const haendler = (a, b) => haendlerSortierung.compare(a.quelle.name, b.quelle.name);
    const preis = (a, b, richtung = 1) => {
        const links = sortierpreis(a.angebot), rechts = sortierpreis(b.angebot);
        if (links === rechts) return 0;
        if (!Number.isFinite(links)) return 1;
        if (!Number.isFinite(rechts)) return -1;
        return (links - rechts) * richtung;
    };
    const sortieren = {
        treffer: (a, b) => a.rang - b.rang || preis(a, b) || haendler(a, b),
        guenstig: (a, b) => preis(a, b) || haendler(a, b),
        teuer: (a, b) => preis(a, b, -1) || haendler(a, b),
        haendler,
        neu: (a, b) => (datumWert(b.ergebnis?.zeit) || 0) - (datumWert(a.ergebnis?.zeit) || 0) || haendler(a, b),
    };
    sichtbar.sort(sortieren[sortierung]);
    return {
        tabelle: sichtbar.length ? tabelle("Quellen", quellenSpalten, sichtbar.map(quellenZeile), "quellentabelle")
            : leer("Keine Quellen passen zu diesem Filter. Wähle einen anderen Filter."),
        anzahl: filter === "alle" ? `${auswahl.length} ${auswahl.length === 1 ? "Quelle" : "Quellen"}`
            : `${sichtbar.length} von ${auswahl.length} Quellen`,
    };
}

function quellenTabelle(produkt, parameter) {
    if (!produkt.quellen.length) return leer("Füge eine Quelle hinzu, damit der Preiswächter Angebote prüfen kann.");
    const option = (auswahl, wert) => (
        auswahl.some(([name]) => name === wert) ? wert : auswahl[0][0]
    );
    const filter = option(quellenFilter, parameter.get("filter"));
    const sortierung = option(quellenSortierung, parameter.get("sortierung"));
    const {tabelle, anzahl} = quellenErgebnisse(quellenAuswahl(produkt), filter, sortierung);
    const select = (name, label, auswahl, aktuell) => `<label class="quellen-auswahlfeld">
        ${label}<select name="${name}">${auswahl.map(([wert, text]) =>
            `<option value="${wert}"${wert === aktuell ? " selected" : ""}>${text}</option>`).join("")}</select>
    </label>`;
    return `<div id="quellen-werkzeug" class="quellen-werkzeug">
        <p id="quellen-anzahl" role="status" aria-live="polite">${anzahl}</p>
        <div class="quellen-auswahl">
            ${select("filter", "Anzeigen", quellenFilter, filter)}
            ${select("sortierung", "Sortieren", quellenSortierung, sortierung)}
        </div>
    </div><div id="quellen-ergebnisse">${tabelle}</div>`;
}

function quellenSteuerung(produkt) {
    const werkzeug = inhalt.querySelector("#quellen-werkzeug");
    if (!werkzeug) return;
    const auswahl = quellenAuswahl(produkt);
    const filter = werkzeug.querySelector('[name="filter"]');
    const sortierung = werkzeug.querySelector('[name="sortierung"]');
    werkzeug.addEventListener("change", () => {
        const {tabelle, anzahl} = quellenErgebnisse(auswahl, filter.value, sortierung.value);
        inhalt.querySelector("#quellen-ergebnisse").innerHTML = tabelle;
        const zaehler = werkzeug.querySelector("#quellen-anzahl");
        if (zaehler.textContent !== anzahl) zaehler.textContent = anzahl;
        const [pfad, alt] = location.hash.split("?");
        const parameter = new URLSearchParams(alt);
        for (const [feld, standard] of [[filter, "alle"], [sortierung, "treffer"]]) {
            if (feld.value === standard) parameter.delete(feld.name);
            else parameter.set(feld.name, feld.value);
        }
        const query = parameter.toString();
        history.replaceState(history.state, "", pfad + (query ? `?${query}` : ""));
    });
}

function haendlerSchluessel(name) {
    return name.trim().replace(/\s+/g, " ").toLocaleLowerCase("de-DE");
}

function historischeTreffer(produkt) {
    if (!produkt.trefferhistorie.length) return leer("Sobald ein passendes Angebot erfasst wird, erscheint es hier.");
    const spalten = [
        {titel: "Händler", klasse: "spalte-haendler"}, {titel: "Zeitpunkt", klasse: "zahl spalte-zeit"},
        {titel: "Angebotspreis", klasse: "zahl spalte-preis"}, {titel: "Status", klasse: "spalte-status"},
    ];
    const status = new Map([
        ["migriert", ["Aus altem Verlauf übernommen", "", "clock"]],
        ["gemeldet", ["Gemeldet", "positiv", "check"]],
        ["offen", ["Versand ausstehend", "", "clock"]],
        ["gesendet", ["Gesendet", "positiv", "check"]],
        ["fehlgeschlagen", ["Versand fehlgeschlagen", "fehler", "error"]],
        ["gefunden", ["Angebot erfasst", "", "tag"]],
    ]);
    const namen = new Map(produkt.quellen.map(quelle => [haendlerSchluessel(quelle.name), quelle.name]));
    for (const abruf of Object.values(produkt.ergebnisse)) {
        for (const angebot of abruf.angebote ?? []) {
            if (angebot.haendler?.trim()) namen.set(haendlerSchluessel(angebot.haendler), angebot.haendler);
        }
    }
    const markennamen = new Map([["amazon", "Amazon"], ["bauhaus", "BAUHAUS"], ["mediamarkt", "MediaMarkt"],
        ["obi", "OBI"], ["otto", "OTTO"], ["saturn", "Saturn"], ["toom", "toom"]]);
    const zeilen = produkt.trefferhistorie.map(treffer => {
        const rohname = treffer.haendler?.trim() || "Unbekannter Händler";
        const schluessel = haendlerSchluessel(rohname);
        const name = treffer.status === "migriert" ? markennamen.get(schluessel) ?? namen.get(schluessel) ?? rohname : rohname;
        const preis = `<span class="tabellenpreis">${euro(treffer.gesamtpreis ?? treffer.preis)}</span>`;
        const versand = treffer.status !== "migriert" && treffer.gesamtpreis == null && treffer.preis != null
            ? '<span class="tabellennotiz">zzgl. Versand</span>' : "";
        return tabellenZeile(spalten, [
            `<span class="haendlername" title="${esc(name)}" translate="no">${quellenLink({name, url: treffer.url})}</span>`,
            esc(zeit(treffer.zeit, "Nicht erfasst")), `${preis}${versand}`,
            marke(...(status.get(treffer.status) ?? status.get("gefunden"))),
        ]);
    });
    return tabelle("Trefferhistorie", spalten, zeilen, "historientabelle");
}

function produktDetail(produkt, parameter = new URLSearchParams()) {
    const link = produktLink(produkt.id);
    const bearbeiten = `<a class="knopf" href="${link}/bearbeiten">${ikon("edit")}Produkt bearbeiten</a>`;
    const rueckweg = '<a class="ruecklink" href="#produkte"><span aria-hidden="true">←</span> Übersicht</a>';
    return `${leiste(produkt.name, bearbeiten, rueckweg, true)}
        <div class="detail-uebersicht">
            ${statusHighlight(produkt)}
            <section class="karte verlauf-karte" aria-labelledby="verlauf-titel">
                <h2 id="verlauf-titel">Preisverlauf</h2>
                ${preisverlauf(produkt.preisverlauf, produkt.preis_max)}
            </section>
        </div>
        <section class="bereich" aria-labelledby="quellen-titel">
            <div class="zeile"><h2 id="quellen-titel">Quellen</h2><a class="knopf" href="${link}/bearbeiten/quelle">${ikon("plus")}Quelle hinzufügen</a></div>
            ${quellenTabelle(produkt, parameter)}
        </section>
        <section class="bereich" aria-labelledby="treffer-titel"><h2 id="treffer-titel">Trefferhistorie</h2>${historischeTreffer(produkt)}</section>`;
}

const diagrammDatum = new Intl.DateTimeFormat("de-DE", {day: "numeric", month: "short", year: "numeric"});
const diagrammGeld = new Intl.NumberFormat("de-DE", {style: "currency", currency: "EUR", maximumFractionDigits: 2, minimumFractionDigits: 0});
const diagrammGeldKompakt = new Intl.NumberFormat("de-DE", {style: "currency", currency: "EUR", notation: "compact"});

function preisverlauf(verlauf, preisgrenze) {
    const punkte = verlauf.map(punkt => ({zeit: datumWert(punkt.zeit), preis: preiswert(punkt.bester_preis),
        versandOffen: punkt.bester_preis_zzgl_versand})).filter(punkt => Number.isFinite(punkt.zeit))
        .sort((a, b) => a.zeit - b.zeit);
    const preise = punkte.filter(punkt => punkt.preis != null);
    if (!preise.length) return '<p class="hinweis verlauf-leer">Sobald ein lieferbares Angebot mit Preis erfasst wird, erscheint hier der Verlauf.</p>';

    const randwerte = [...preise.map(punkt => punkt.preis), Number(preisgrenze)];
    const niedrig = Math.min(...randwerte), hoch = Math.max(...randwerte);
    const spanne = Math.max(hoch - niedrig, hoch * .06, .04);
    const schrittBasis = 10 ** Math.floor(Math.log10(spanne / 2));
    const schritt = [1, 2, 5, 10].find(faktor => faktor * schrittBasis >= spanne / 2) * schrittBasis;
    const untergrenze = Math.max(0, Math.floor((niedrig - spanne * .05) / schritt) * schritt);
    const stufen = Math.ceil((hoch + spanne * .05 - untergrenze) / schritt);
    const obergrenze = untergrenze + stufen * schritt;
    const achse = Array.from({length: stufen + 1}, (_, index) => obergrenze - index * schritt);
    const start = punkte[0].zeit, ende = punkte.at(-1).zeit;
    const x = zeitwert => 10 + 980 * (start === ende ? .5 : (zeitwert - start) / (ende - start));
    const y = preis => 7 + 108 * (obergrenze - preis) / (obergrenze - untergrenze);
    const ort = punkt => `${x(punkt.zeit).toFixed(2)} ${y(punkt.preis).toFixed(2)}`;

    const linien = [];
    let vorher = false;
    for (const punkt of punkte) {
        if (punkt.preis != null) linien.push(`${vorher ? "L" : "M"}${ort(punkt)}`);
        vorher = punkt.preis != null;
    }
    const marker = punkte => punkte.map(punkt => `M${ort(punkt)}l0 0`).join(" ");
    const offen = preise.filter(punkt => punkt.versandOffen);
    const letzter = preise.at(-1);
    const startText = diagrammDatum.format(start), endeText = diagrammDatum.format(ende);
    const preiswerte = preise.map(punkt => punkt.preis);
    const zeitraum = startText === endeText ? `am ${startText}` : `von ${startText} bis ${endeText}`;
    const beschreibung = `${preise.length} ${preise.length === 1 ? "Messpunkt" : "Messpunkte"} ${zeitraum}. `
        + (preise.length > 1 ? `Preisspanne ${euro(Math.min(...preiswerte))} bis ${euro(Math.max(...preiswerte))}. ` : "")
        + `Letzter erfasster Preis ${euro(letzter.preis)}${letzter.versandOffen ? " zzgl. Versand" : ""} am ${zeit(letzter.zeit / 1000)}. Preisgrenze ${euro(preisgrenze)}.`;
    return `<figure class="verlauf-figur" aria-describedby="diagramm-beschreibung">
        <p id="diagramm-beschreibung" class="sr-only">${esc(beschreibung)}</p>
        <div class="diagramm-raster" aria-hidden="true">
            <div class="diagramm-achse">${achse.map(preis => `<span>${esc((obergrenze >= 100000 ? diagrammGeldKompakt : diagrammGeld).format(Math.max(0, preis)))}</span>`).join("")}</div>
            <svg class="diagramm" viewBox="0 0 1000 122" preserveAspectRatio="none" aria-hidden="true">
                ${achse.map(preis => `<line class="diagramm-hilfslinie" x1="0" x2="1000" y1="${y(preis)}" y2="${y(preis)}"/>`).join("")}
                <line class="diagramm-grenze" x1="0" x2="1000" y1="${y(preisgrenze)}" y2="${y(preisgrenze)}"/>
                <path class="diagramm-kurve" d="${linien.join(" ")}"/>
                <path class="diagramm-punkt" d="${marker(preise)}"/>
                ${offen.length ? `<path class="diagramm-punktloch" d="${marker(offen)}"/>` : ""}
            </svg>
            <div class="diagramm-zeitachse"><span>${esc(startText)}</span>${startText !== endeText ? `<span>${esc(endeText)}</span>` : ""}</div>
        </div>
        <figcaption class="diagramm-legende">
            <span class="legende-preis">Bester lieferbarer Preis</span>
            <span class="legende-grenze">Preisgrenze ${euro(preisgrenze)}</span>
            ${offen.length ? '<span class="legende-offen">Versandkosten offen</span>' : ""}
        </figcaption>
    </figure>`;
}

let quellenEditorZaehler = 0;
let formularAusgang = null;
let formularWarntBeimSchliessen = false;

function formularFeld(titel, id, bedienung, hilfe = "") {
    return `<div class="feld"><label for="${id}">${titel}</label>${bedienung}
        ${hilfe ? `<small id="${id}-hinweis">${hilfe}</small>` : ""}
        <small class="feld-fehler" id="${id}-fehler" aria-live="polite"></small></div>`;
}

function feldBeschreibung(id, hilfe) {
    return `aria-describedby="${hilfe ? `${id}-hinweis ` : ""}${id}-fehler"`;
}

function eingabe(titel, name, wert = "", attribute = "", {id = name, hilfe = ""} = {}) {
    return formularFeld(titel, id, `<input id="${id}" name="${name}" value="${esc(wert)}" ${attribute} ${feldBeschreibung(id, hilfe)}>`, hilfe);
}

function empfaengerFeld(empfaenger, global = false) {
    const leertext = global ? "Keine Standardempfänger gespeichert." : "Dieses Produkt verwendet die Standardempfänger.";
    const hilfe = `Trenne internationale Rufnummern mit einem Komma. Ein leeres Feld entfernt alle Einträge ${global ? "der Standardliste" : "für dieses Produkt"}.`;
    return `<div class="empfaenger breit" data-empfaenger>
        ${empfaenger.length ? `<ul class="nummern" aria-label="Gespeicherte Nummern">${empfaenger.map(nummer => `<li>${marke(nummer)}</li>`).join("")}</ul>` : `<p class="hinweis">${leertext}</p>`}
        <label class="schalter"><input type="checkbox" name="empfaenger_ersetzen" aria-controls="empfaenger-neu"> Empfängerliste ändern</label>
        <div id="empfaenger-neu" data-nummerneingabe hidden>
            ${eingabe("Neue Empfängerliste", "empfaenger", "", 'type="password" inputmode="tel" autocomplete="off" spellcheck="false" maxlength="850" disabled', {hilfe})}
        </div></div>`;
}

function quellenEditor(quelle = {}, offen = false) {
    const editor = document.createElement("details");
    editor.className = "quellen-editor";
    editor.open = offen;
    editor.source = quelle;
    const id = `quelle-${++quellenEditorZaehler}`;
    const versand = String(quelle.versand_nach_de ?? "unbekannt");
    const versandId = `${id}-versand`;
    editor.innerHTML = `<summary><span translate="no">${esc(quelle.name || "Neue Quelle")}</span></summary>
        <div class="felder">
            ${eingabe("Quellenname (optional)", "quellenname", quelle.name, 'maxlength="160"', {id: `${id}-name`, hilfe: "Ohne Namen wird die Shop-Domain verwendet."})}
            ${eingabe("Produkt-URL", "url", quelle.url, 'type="url" required maxlength="4096" spellcheck="false" placeholder="https://shop.example/produkt/…"', {id: `${id}-url`})}
            ${eingabe("Ländercode", "land", quelle.land ?? "DE", 'required pattern="[A-Za-z]{2}" maxlength="2" autocapitalize="characters" spellcheck="false"', {id: `${id}-land`, hilfe: "Zum Beispiel DE oder AT."})}
            ${formularFeld("Versand nach Deutschland", versandId, `<select id="${versandId}" name="versand_nach_de" ${feldBeschreibung(versandId)}>
                <option value="unbekannt"${versand === "unbekannt" ? " selected" : ""}>Unbekannt</option>
                <option value="true"${versand === "true" ? " selected" : ""}>Ja</option>
                <option value="false"${versand === "false" ? " selected" : ""}>Nein</option>
            </select>`)}
            ${eingabe("Versandfrei ab (€) (optional)", "versandfrei_ab_de", quelle.versandfrei_ab_de, 'inputmode="decimal"', {id: `${id}-freigrenze`})}
        </div><div class="aktionen">
            <button type="button" class="knopf" data-aktion="quelle-testen">Quelle testen</button>
            <button type="button" class="knopf gefahr" data-aktion="quelle-entfernen">Quelle entfernen</button>
        </div><div class="quellen-test"><p data-quellen-status role="status" aria-live="polite"></p>
            <div class="quellen-test-ergebnis"></div></div>`;
    return editor;
}

function produktForm(produkt) {
    const alt = Boolean(produkt.id);
    const link = alt ? produktLink(produkt.id) : "#produkte";
    const suchhilfe = "Trage einen Suchbegriff pro Zeile ein.";
    return `${leiste(alt ? "Produkt bearbeiten" : "Produkt anlegen", "", `<a class="ruecklink" href="${link}"><span aria-hidden="true">←</span> ${alt ? "Produktdetails" : "Produkte"}</a>`)}
        <form class="formular" id="produkt-formular" method="post" data-id="${esc(produkt.id)}" autocomplete="off" novalidate>
            <section class="karte"><h2>Produktdaten</h2><div class="felder">
                ${eingabe("Produktname", "name", produkt.name, 'required maxlength="160"')}
                ${eingabe("Preisgrenze (€)", "preis_max", produkt.preis_max, 'required inputmode="decimal" placeholder="499,99…"')}
                ${eingabe("EAN (optional)", "ean", produkt.ean, 'inputmode="numeric" pattern="(?:[0-9]{8}|[0-9]{12,14})" maxlength="14" spellcheck="false"')}
                ${formularFeld("Suchbegriffe (optional)", "suchbegriffe", `<textarea id="suchbegriffe" name="suchbegriffe" rows="2" ${feldBeschreibung("suchbegriffe", suchhilfe)}>${esc((produkt.suchbegriffe ?? []).join("\n"))}</textarea>`, suchhilfe)}
                <label class="schalter breit"><input name="aktiv" type="checkbox"${produkt.aktiv !== false ? " checked" : ""}> Produkt überwachen</label>
            </div></section>
            <section class="karte"><h2><span translate="no">WhatsApp</span>-Empfänger</h2>${empfaengerFeld(produkt.empfaenger ?? [])}</section>
            <section class="karte"><div class="zeile formular-quellenkopf"><h2>Quellen</h2>
                <button class="knopf" type="button" data-aktion="quelle-hinzufuegen">${ikon("plus")} Quelle hinzufügen</button></div>
                <p class="hinweis quellen-leer">Füge einen Shop hinzu, um dort nach dem Produkt zu suchen.</p>
                <div class="quellen-liste"></div>
            </section>
            <p class="formularmeldung" role="status" aria-live="polite"></p>
            <div class="zeile formular-fuss"><div class="aktionen"><button class="knopf haupt" type="submit">${alt ? "Änderungen speichern" : "Produkt speichern"}</button><a class="knopf" href="${link}">Abbrechen</a></div>
            ${alt ? '<button class="knopf gefahr" type="button" data-aktion="produkt-loeschen">Produkt löschen</button>' : ""}</div>
        </form>`;
}

function einstellungenForm(einstellungen) {
    const optionen = [["lokal", "Lokal"], ["callmebot", "CallMeBot"], ["aus", "Aus"]];
    const modus = formularFeld("WhatsApp-Modus", "whatsapp_modus", `<select id="whatsapp_modus" name="whatsapp_modus" translate="no" ${feldBeschreibung("whatsapp_modus")}>${optionen.map(([wert, label]) =>
        `<option value="${wert}"${einstellungen.whatsapp_modus === wert ? " selected" : ""}>${label}</option>`).join("")}</select>`);
    return `${leiste("Einstellungen")}
        <form class="formular" id="einstellungen-formular" method="post" autocomplete="off" novalidate>
            <section class="karte"><h2>Automatische Prüfung</h2><div class="felder">
                ${eingabe("Intervall in Minuten", "intervall_minuten", einstellungen.intervall_minuten, 'type="number" min="1" max="10080" step="any" required')}
            </div></section>
            <section class="karte whatsapp"><h2 translate="no">WhatsApp</h2><div class="felder">
                ${modus}
                <div><p class="hinweis">Kopplung</p><p id="whatsapp-status" role="status" aria-live="polite">${esc(whatsappStatus ?? "Status ausstehend")}</p></div>
                ${empfaengerFeld(einstellungen.empfaenger, true)}
            </div><div class="aktionen">
                <button class="knopf" type="button" data-aktion="whatsapp-status">Kopplung prüfen</button>
                <button class="knopf" type="button" data-aktion="whatsapp-test">Testnachricht senden</button>
            </div><p class="hinweis">Die Testnachricht geht an den ersten gespeicherten Standardempfänger.</p></section>
            <p class="formularmeldung" role="status" aria-live="polite"></p>
            <div class="formular-fuss"><button class="knopf haupt" type="submit">Einstellungen speichern</button></div>
        </form>`;
}

function listeAus(text) { return text.split(",").map(teil => teil.trim()).filter(Boolean); }

function produktSuchdaten(form) {
    return {name: form.elements.name.value, ean: form.elements.ean.value,
        suchbegriffe: form.elements.suchbegriffe.value.split("\n").map(teil => teil.trim()).filter(Boolean)};
}

function quellenDaten(editor) {
    const feld = name => editor.querySelector(`[name="${name}"]`).value.trim();
    const daten = {url: feld("url"), land: feld("land").toUpperCase()};
    if (feld("quellenname")) daten.name = feld("quellenname");
    const de = feld("versand_nach_de");
    daten.versand_nach_de = de === "unbekannt" ? de : de === "true";
    if (editor.source.id) daten.id = editor.source.id;
    if (feld("versandfrei_ab_de")) daten.versandfrei_ab_de = feld("versandfrei_ab_de");
    return daten;
}

function quellenTestAusgabe(angebote) {
    const spalten = [{titel: "Händler"}, {titel: "Preis", klasse: "zahl"}, {titel: "Versand", klasse: "zahl"},
        {titel: "Lieferbar"}, {titel: "Land"}, {titel: "Versand nach DE"}];
    const zeilen = angebote.map(angebot => {
        const name = angebot.haendler || "Angebot";
        const status = angebotsHinweise(angebot);
        if (angebot.lieferbar !== "vorbestellung") status.unshift(jaNein(angebot.lieferbar));
        return tabellenZeile(spalten, [
            `<span class="haendlername" translate="no" title="${esc(name)}">${quellenLink({name, url: angebot.url})}</span>`,
            euro(angebot.preis), versandText(angebot), status.map(esc).join("<br>"), knapp(angebot.land), jaNein(angebot.versand_nach_de),
        ]);
    });
    return tabelle("Erkannte Angebote", spalten, zeilen, "prueftabelle");
}

function quellenLeerstandAktualisieren(form) {
    form.querySelector(".quellen-leer").hidden = Boolean(form.querySelector(".quellen-editor"));
}

function quelleAnhaengen(quelle = {}, offen = true) {
    const editor = quellenEditor(quelle, offen);
    const liste = inhalt.querySelector(".quellen-liste");
    liste.append(editor);
    quellenLeerstandAktualisieren(liste.closest("form"));
    if (offen) editor.querySelector(matchMedia("(pointer: coarse)").matches ? "summary" : '[name="url"]').focus();
}

function formularStand() {
    const form = inhalt.querySelector(".formular");
    if (!form) return null;
    return JSON.stringify(Array.from(form.elements).filter(feld => feld.name).map(feld =>
        feld.type === "checkbox" ? feld.checked : feld.disabled ? null : feld.value));
}

function formularIstGeaendert() {
    return formularAusgang !== null && formularStand() !== formularAusgang;
}

function formularVorSchliessen(ereignis) {
    if (!formularIstGeaendert()) return;
    ereignis.preventDefault();
    ereignis.returnValue = true;
}

function formularWarnungAktualisieren() {
    const geaendert = formularIstGeaendert();
    if (geaendert === formularWarntBeimSchliessen) return;
    formularWarntBeimSchliessen = geaendert;
    if (geaendert) window.addEventListener("beforeunload", formularVorSchliessen);
    else window.removeEventListener("beforeunload", formularVorSchliessen);
}

function formularAusgangMerken() {
    formularAusgang = formularStand();
    formularWarnungAktualisieren();
}

function formularVerlassenErlaubt() {
    return !formularIstGeaendert() || confirm("Ungespeicherte Änderungen verwerfen?");
}

function formularAbschliessen() {
    formularAusgang = null;
    formularWarnungAktualisieren();
}

function feldFehlerAnzeigen(feld, text = "") {
    feld.toggleAttribute("aria-invalid", Boolean(text));
    if (text) feld.setAttribute("aria-invalid", "true");
    document.getElementById(`${feld.id}-fehler`).textContent = text;
}

function feldFokussieren(feld) {
    const editor = feld.closest("details");
    if (editor) editor.open = true;
    feld.focus();
}

function geldFeldFehler(wert, minimum) {
    const normal = wert.replace(/^(\d{1,3}(?:\.\d{3})+)(,\d+)$/, (_, ganz, dezimal) => ganz.replaceAll(".", "") + dezimal);
    const format = /^\d+(?:[.,](\d+))?$/.exec(normal);
    const zahl = Number(normal.replace(",", "."));
    if (!format) return "Gib einen Betrag in Euro ein, etwa 499,99.";
    if (zahl < minimum || zahl > 100000000) return `Gib einen Betrag zwischen ${euro(minimum)} und ${euro(100000000)} ein.`;
    if (format[1]?.replace(/0+$/, "").length > 2) return "Gib den Betrag mit höchstens 2 Nachkommastellen ein.";
    return "";
}

function feldRegel(feld) {
    const wert = feld.value.trim();
    switch (feld.name) {
        case "name": return wert ? "" : "Gib einen Produktnamen ein.";
        case "preis_max": return geldFeldFehler(wert, 0.01);
        case "ean": return !wert || /^(?:[0-9]{8}|[0-9]{12,14})$/.test(wert) ? "" : "Gib 8, 12, 13 oder 14 Ziffern ein.";
        case "suchbegriffe": {
            const begriffe = wert.split("\n").map(begriff => begriff.trim()).filter(Boolean);
            if (begriffe.length > 50) return "Verwende höchstens 50 Suchbegriffe.";
            if (begriffe.some(begriff => [...begriff].length > 160)) return "Kürze jeden Suchbegriff auf höchstens 160 Zeichen.";
            return "";
        }
        case "empfaenger": {
            const nummern = listeAus(wert);
            if (nummern.length > 50) return "Verwende höchstens 50 Telefonnummern.";
            return nummern.every(nummer => /^\+?[1-9][0-9]{6,14}$/.test(nummer)) ? "" : "Gib pro Nummer 7 bis 15 Ziffern mit Landesvorwahl ein. Ein führendes + ist möglich.";
        }
        case "url": {
            if (!wert) return "Gib die URL der Produktseite ein.";
            try {
                const url = new URL(wert);
                if (["https:", "http:"].includes(url.protocol) && /^https?:\/\//i.test(wert) && url.hostname && !url.username && !url.password && url.port !== "0" && !/[\s\\]/.test(wert)) return "";
            } catch { /* Die Meldung gilt auch für nicht lesbare URLs. */ }
            return "Gib eine gültige HTTP- oder HTTPS-URL ohne Zugangsdaten ein.";
        }
        case "land": return /^[a-z]{2}$/i.test(wert) ? "" : "Gib einen zweistelligen Ländercode ein, etwa DE.";
        case "versandfrei_ab_de": {
            if (!wert) return "";
            if (feld.closest("details").querySelector('[name="versand_nach_de"]').value !== "true") return "Stelle Versand nach Deutschland auf „Ja“ oder lass die Versandfreigrenze frei.";
            return geldFeldFehler(wert, 0);
        }
        case "intervall_minuten": return feld.validity.valid ? "" : "Gib ein Prüfintervall zwischen 1 und 10.080 Minuten ein.";
        default: return feld.validity.valid ? "" : feld.validationMessage;
    }
}

function felderPruefen(felder) {
    let erstes;
    for (const feld of felder) {
        if (!feld.id || feld.disabled) continue;
        const text = feldRegel(feld);
        feldFehlerAnzeigen(feld, text);
        if (text && !erstes) erstes = feld;
    }
    if (erstes) feldFokussieren(erstes);
    return !erstes;
}

function formularFehler(form, text) {
    const meldung = form.querySelector(".formularmeldung");
    meldung.textContent = text;
}

function serverFormularFehler(form, text) {
    const felder = [
        [/^(Preisgrenze)/, "preis_max"], [/^(Produktname)/, "name"], [/EAN/, "ean"],
        [/^Es sind bis zu 50 Suchbegriffe|^Suchbegriff/, "suchbegriffe"], [/^Empfänger|^Telefonnummern/, "empfaenger"],
        [/^Prüfintervall/, "intervall_minuten"], [/^Der WhatsApp-Modus/, "whatsapp_modus"],
    ];
    const feldname = felder.find(([muster]) => muster.test(text))?.[1];
    const feld = form.elements[feldname];
    if (feld) {
        feldFehlerAnzeigen(feld, text);
        feldFokussieren(feld);
    } else {
        formularFehler(form, text);
    }
}

function quellenRueckmeldung(editor, zustand, text = "", angebote = []) {
    const ausgabe = editor.querySelector(".quellen-test");
    ausgabe.dataset.zustand = zustand;
    ausgabe.querySelector("[data-quellen-status]").textContent = text;
    ausgabe.querySelector(".quellen-test-ergebnis").innerHTML = angebote.length ? quellenTestAusgabe(angebote) : "";
}

inhalt.addEventListener("input", ereignis => {
    const feld = ereignis.target;
    const form = feld.closest(".formular");
    if (!form) return;
    formularWarnungAktualisieren();
    if (feld.hasAttribute("aria-invalid")) feldFehlerAnzeigen(feld, feldRegel(feld));
    if (feld.name === "versand_nach_de") {
        const grenze = feld.closest("details").querySelector('[name="versandfrei_ab_de"]');
        if (grenze.hasAttribute("aria-invalid")) feldFehlerAnzeigen(grenze, feldRegel(grenze));
    }
    const editor = feld.closest(".quellen-editor");
    if (!editor) return;
    editor.testStand = null;
    quellenRueckmeldung(editor, "");
});

inhalt.addEventListener("change", ereignis => {
    const feld = ereignis.target;
    if (feld.name === "quellenname") {
        feld.closest("details").querySelector("summary span").textContent = feld.value.trim() || "Neue Quelle";
    }
    if (feld.name !== "empfaenger_ersetzen") return;
    const eingabe = feld.closest("[data-empfaenger]").querySelector("[data-nummerneingabe]");
    const nummern = eingabe.querySelector("input");
    eingabe.hidden = !feld.checked;
    nummern.disabled = eingabe.hidden;
    if (!eingabe.hidden && !matchMedia("(pointer: coarse)").matches) nummern.focus();
    formularWarnungAktualisieren();
});

inhalt.addEventListener("submit", async ereignis => {
    const form = ereignis.target;
    if (!form.matches(".formular")) return;
    ereignis.preventDefault();
    formularFehler(form, "");
    if (!felderPruefen(form.elements)) return;
    const knopf = ereignis.submitter ?? form.querySelector('[type="submit"]');
    const empfaenger = form.elements.empfaenger_ersetzen.checked ? {empfaenger: listeAus(form.elements.empfaenger.value)} : {};
    await ausfuehren(knopf, async () => {
        try {
            if (form.id === "produkt-formular") {
                const id = form.dataset.id;
                const daten = {...produktSuchdaten(form), ...empfaenger,
                    preis_max: form.elements.preis_max.value, aktiv: form.elements.aktiv.checked,
                    quellen: Array.from(form.querySelectorAll(".quellen-editor"), quellenDaten)};
                const produkt = await api(id ? produktPfad(id) : "/api/produkte", id ? "PUT" : "POST", daten);
                if (!form.isConnected) return;
                formularAbschliessen();
                location.hash = produktLink(produkt.id);
                benachrichtigen("Produkt gespeichert.");
            } else {
                const gespeichert = await api("/api/einstellungen", "PUT", {...empfaenger,
                    intervall_minuten: Number(form.elements.intervall_minuten.value), whatsapp_modus: form.elements.whatsapp_modus.value});
                if (!form.isConnected) return;
                form.querySelector("[data-empfaenger]").outerHTML = empfaengerFeld(gespeichert.empfaenger, true);
                whatsappStatus = undefined;
                form.querySelector("#whatsapp-status").textContent = "Status ausstehend";
                formularAusgangMerken();
                benachrichtigen("Einstellungen gespeichert.");
            }
        } catch (fehler) {
            if (form.isConnected) serverFormularFehler(form, fehler.message);
        }
    }, "Wird gespeichert…");
});

async function quelleTesten(knopf) {
    const editor = knopf.closest("details");
    const form = knopf.form;
    const produkt = produktSuchdaten(form);
    if (!felderPruefen(editor.querySelectorAll("input, select"))) return;
    if (produkt.name.trim() && !felderPruefen([form.elements.name, form.elements.ean, form.elements.suchbegriffe])) return;

    const stand = {};
    editor.testStand = stand;
    await ausfuehren(knopf, async () => {
        quellenRueckmeldung(editor, "laeuft", "Quelle wird geprüft…");
        try {
            const test = await api("/api/quellen/testen", "POST", {quelle: quellenDaten(editor),
                produkt: produkt.name.trim() ? produkt : null, produkt_id: form.dataset.id || null});
            if (editor.testStand !== stand) return;
            const angebote = test.angebote ?? [];
            if (angebote.length) {
                quellenRueckmeldung(editor, "erfolg", angebote.length === 1 ? "1 Angebot erkannt." : `${angebote.length} Angebote erkannt.`, angebote);
            } else if (test.blockiert || test.fehler) {
                quellenRueckmeldung(editor, "fehler", test.fehler || "Der Shop blockiert den Abruf. Versuche es später erneut.");
            } else {
                quellenRueckmeldung(editor, "leer", "Kein Angebot erkannt. Prüfe, ob die URL zur Produktseite führt.");
            }
        } catch (fehler) {
            if (editor.testStand === stand) quellenRueckmeldung(editor, "fehler", fehler.message);
        }
    }, "Wird getestet…");
}

async function formularAktion(knopf) {
    const aktion = knopf.dataset.aktion;
    const form = knopf.form;
    if (aktion === "quelle-hinzufuegen") {
        quelleAnhaengen();
        formularWarnungAktualisieren();
    } else if (aktion === "quelle-entfernen") {
        const editor = knopf.closest("details");
        if ((editor.source.id || editor.querySelector('[name="url"]').value.trim() || editor.querySelector('[name="quellenname"]').value.trim())
                && !confirm("Diese Quelle aus dem Produkt entfernen? Die Änderung wird beim Speichern übernommen.")) return;
        editor.testStand = null;
        const naechstes = (editor.nextElementSibling ?? editor.previousElementSibling)?.querySelector("summary");
        editor.remove();
        quellenLeerstandAktualisieren(form);
        formularWarnungAktualisieren();
        (naechstes ?? form.querySelector('[data-aktion="quelle-hinzufuegen"]')).focus();
    } else if (aktion === "quelle-testen") {
        await quelleTesten(knopf);
    } else if (aktion === "produkt-loeschen") {
        if (!confirm("Produkt mit allen Quellen und seinem Verlauf löschen?")) return;
        await ausfuehren(knopf, async () => {
            await api(produktPfad(form.dataset.id), "DELETE");
            if (!form.isConnected) return;
            formularAbschliessen();
            location.hash = "produkte";
            benachrichtigen("Produkt gelöscht.");
        }, "Wird gelöscht…");
    } else if (aktion === "whatsapp-status") {
        await ausfuehren(knopf, async () => {
            const feld = form.querySelector("#whatsapp-status");
            feld.textContent = "Kopplung wird geprüft…";
            try {
                const status = await api("/api/whatsapp/status", "POST");
                const kopplung = status.gekoppelt === true ? "Gekoppelt" : status.gekoppelt === false ? "Nicht gekoppelt" : "Unbekannt";
                whatsappStatus = status.meldung || kopplung;
                feld.textContent = whatsappStatus;
            } catch (fehler) {
                feld.textContent = fehler.message;
            }
        }, "Wird geprüft…");
    } else if (aktion === "whatsapp-test") {
        await ausfuehren(knopf, async () => {
            const ergebnis = await api("/api/whatsapp/testnachricht", "POST");
            benachrichtigen(ergebnis.meldung ?? (ergebnis.gesendet ? "Testnachricht gesendet." : "Die Testnachricht konnte nicht gesendet werden."), !ergebnis.gesendet);
        }, "Wird gesendet…");
    }
}

function routeLesen() {
    const [pfad, parameter] = (location.hash.slice(1) || "produkte").split("?", 2);
    return {pfad, parameter: new URLSearchParams(parameter)};
}

function dashboardKnopf(bot) {
    const knopf = inhalt.querySelector('[data-aktion="pruefen"]');
    const wartend = pruefanforderung || bot.prueft || bot.angefordert;
    knopf.setAttribute("aria-disabled", String(Boolean(wartend || bot.pausiert || bot.isolated)));
    if (wartend) knopf.setAttribute("aria-busy", "true");
    else knopf.removeAttribute("aria-busy");
    const text = bot.prueft ? "Prüfung läuft…" : pruefanforderung ? "Wird angefordert…" :
        bot.angefordert ? "Prüfung vorgemerkt…" : "Jetzt prüfen";
    if (knopf.lastElementChild.textContent !== text) knopf.lastElementChild.textContent = text;
}

function aktualisieren(feld, html) {
    if (dashboardFragmente.get(feld) === html) return;
    feld.innerHTML = html;
    dashboardFragmente.set(feld, html);
}

function dashboardAktualisieren(daten) {
    const {bot, produkte} = daten;
    const fehler = inhalt.querySelector("#dashboard-fehler");
    if (fehler.textContent) fehler.textContent = "";
    const ansage = inhalt.querySelector("#dashboard-bot-ansage");
    const [status] = botText(bot);
    if (ansage.textContent !== status) ansage.textContent = status;
    dashboardDaten = daten;
    dashboardKnopf(bot);
    aktualisieren(inhalt.querySelector("#dashboard-bot"), dashboardBot(bot));
    aktualisieren(inhalt.querySelector("#dashboard-treffer"), dashboardTreffer(produkte));
    inhalt.querySelector("#produktzahl").textContent = produkte.length;
    const liste = inhalt.querySelector("#dashboard-produkte");
    if (!liste.contains(document.activeElement)) aktualisieren(liste, dashboardProdukte(produkte));
    if (eigenerPrueflauf && !pruefanforderung && !bot.prueft && !bot.angefordert) {
        eigenerPrueflauf = false;
        benachrichtigen(bot.fehler ? "Die angeforderte Prüfung wurde mit einem Fehler beendet." : "Prüfung abgeschlossen.", Boolean(bot.fehler));
    }
}

async function dashboardMitPreisstand() {
    const daten = await api("/api/dashboard");
    const preisstand = new Map();
    const produkte = await Promise.all(daten.produkte.map(async produkt => {
        if (!versandkostenOffenImLimit(produkt)) return produkt;
        // Das Dashboard liefert nur den kleinsten Vergleichspreis. Bei offenem
        // Versand kann ein weiteres Angebot die Preisgrenze inklusive Versand erfüllen.
        const stand = [produkt.revision, produkt.letzte_pruefung, produkt.bester_preis, produkt.preis_max].join("/");
        try {
            const alt = dashboardPreisstand.get(produkt.id);
            if (alt?.stand === stand) {
                preisstand.set(produkt.id, alt);
                return {...produkt, bester_bestaetigter_preis: alt.preis};
            }
            const detail = await api(produktPfad(produkt.id));
            if (detail.revision !== produkt.revision || detail.letzte_pruefung !== produkt.letzte_pruefung
                    || detail.bester_preis !== produkt.bester_preis) return produkt;
            const preis = besterBestaetigterPreis(detail);
            preisstand.set(produkt.id, {stand, preis});
            return {...produkt, bester_bestaetigter_preis: preis};
        } catch {
            // Bei einem nicht erreichbaren Detail bleibt der Versand als offen gekennzeichnet.
            return produkt;
        }
    }));
    dashboardPreisstand = preisstand;
    return {...daten, produkte};
}

function dashboardLaden() {
    if (!dashboardAbruf) {
        dashboardAbruf = dashboardMitPreisstand().finally(() => { dashboardAbruf = undefined; });
    }
    return dashboardAbruf;
}

async function dashboardErneuern() {
    const aufruf = ansicht;
    if (routeLesen().pfad !== "produkte" || !inhalt.querySelector("#dashboard-bot")) return;
    try {
        const daten = await dashboardLaden();
        if (aufruf === ansicht && routeLesen().pfad === "produkte") dashboardAktualisieren(daten);
    } catch (fehler) {
        if (aufruf !== ansicht) return;
        const feld = inhalt.querySelector("#dashboard-fehler");
        if (!feld.textContent) {
            feld.textContent = `${fehler.message} Die Übersicht zeigt den letzten geladenen Stand.`;
        }
    }
}

async function anzeigen({fokus = true} = {}) {
    const {pfad, parameter} = routeLesen();
    const aufruf = ++ansicht;
    const widerrufen = () => aufruf !== ansicht;
    const einstellungsseite = pfad === "einstellungen";
    for (const [id, aktiv] of [["#nav-einstellungen", einstellungsseite], ["#nav-produkte", !einstellungsseite]]) {
        const link = document.querySelector(id);
        if (aktiv) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    }
    delete inhalt.dataset.sprung;
    inhalt.setAttribute("aria-busy", "true");
    inhalt.innerHTML = `<section class="seitenzustand" role="status"><h1 id="seitentitel">Preiswächter</h1>
        <p><span class="ladekreis" aria-hidden="true"></span>Ansicht wird geladen…</p></section>`;
    try {
        if (!token) token = (await api("/api/session")).csrf_token;
        if (widerrufen()) return;
        if (pfad === "produkte") {
            const daten = await dashboardLaden();
            if (widerrufen()) return;
            inhalt.innerHTML = dashboard(daten);
            dashboardAktualisieren(daten);
        } else if (einstellungsseite) {
            const einstellungen = await api("/api/einstellungen");
            if (widerrufen()) return;
            inhalt.innerHTML = einstellungenForm(einstellungen);
        } else if (pfad === "produkt/anlegen") {
            inhalt.innerHTML = produktForm({});
        } else {
            const route = /^produkt\/([A-Za-z0-9_-]+)(\/bearbeiten(\/quelle)?)?$/.exec(pfad);
            if (!route) throw new Error("Die Seite wurde nicht gefunden.");
            const produkt = await api(produktPfad(route[1]));
            if (widerrufen()) return;
            if (route[2]) {
                inhalt.innerHTML = produktForm(produkt);
                for (const quelle of produkt.quellen) quelleAnhaengen(quelle, false);
                if (route[3]) quelleAnhaengen();
            } else {
                inhalt.innerHTML = produktDetail(produkt, parameter);
                quellenSteuerung(produkt);
            }
        }
    } catch (fehler) {
        if (widerrufen()) return;
        inhalt.innerHTML = `<section class="seitenzustand" aria-labelledby="seitentitel">
            <h1 id="seitentitel">Ansicht nicht verfügbar</h1><p role="status">${esc(fehler.message)}</p>
            <div class="aktionen"><button type="button" class="knopf haupt" data-aktion="erneut-laden">Erneut laden</button>
                <a class="knopf" href="#produkte">Zur Übersicht</a></div>
        </section>`;
    } finally {
        if (!widerrufen()) {
            inhalt.removeAttribute("aria-busy");
            document.title = `${inhalt.querySelector("h1").textContent} · Preiswächter`;
            formularAusgangMerken();
            const aktivesElement = document.activeElement;
            if (fokus && (aktivesElement === inhalt || !inhalt.contains(aktivesElement))) {
                inhalt.focus({preventScroll: true});
                window.scrollTo(0, 0);
            }
        }
    }
}

async function ausfuehren(knopf, aufgabe, wartend = "Bitte warten…") {
    if (knopf?.getAttribute("aria-busy") === "true") return;
    const original = knopf ? [...knopf.childNodes] : [];
    if (knopf) {
        knopf.setAttribute("aria-busy", "true");
        knopf.setAttribute("aria-disabled", "true");
        knopf.innerHTML = `<span class="ladekreis" aria-hidden="true"></span>${esc(wartend)}`;
    }
    try {
        await aufgabe();
    } catch (fehler) {
        benachrichtigen(fehler.message, true);
    } finally {
        if (knopf) {
            knopf.removeAttribute("aria-busy");
            knopf.removeAttribute("aria-disabled");
            knopf.replaceChildren(...original);
        }
    }
}

async function jetztPruefen() {
    pruefanforderung = true;
    dashboardKnopf(dashboardDaten.bot);
    benachrichtigen("");
    try {
        await api("/api/pruefen", "POST");
        eigenerPrueflauf = true;
        benachrichtigen("Prüfung angefordert.");
    } catch (fehler) {
        benachrichtigen(fehler.message, true);
    } finally {
        // Ein parallel gestarteter GET kann noch den Stand vor der Anforderung enthalten.
        await dashboardAbruf?.catch(() => {});
        pruefanforderung = false;
        if (routeLesen().pfad === "produkte" && inhalt.querySelector("#dashboard-bot")) {
            if (eigenerPrueflauf) dashboardDaten.bot.angefordert = true;
            dashboardKnopf(dashboardDaten.bot);
            await dashboardErneuern();
        }
    }
}

inhalt.addEventListener("click", async ereignis => {
    const knopf = ereignis.target.closest("button[data-aktion]");
    if (!knopf || knopf.getAttribute("aria-disabled") === "true") return;
    if (knopf.dataset.aktion === "pruefen") await jetztPruefen();
    else if (knopf.dataset.aktion === "erneut-laden") await anzeigen();
    else await formularAktion(knopf);
});

document.querySelector(".sprunglink").addEventListener("click", ereignis => {
    ereignis.preventDefault();
    inhalt.dataset.sprung = "";
    inhalt.addEventListener("blur", () => { delete inhalt.dataset.sprung; }, {once: true});
    inhalt.focus();
    inhalt.scrollIntoView();
});

window.addEventListener("hashchange", ereignis => {
    const vorher = new URL(ereignis.oldURL).hash;
    const vorherigerPfad = vorher.slice(1).split("?", 1)[0] || "produkte";
    if (vorherigerPfad === routeLesen().pfad && inhalt.querySelector(".formular")) return;
    if (!formularVerlassenErlaubt()) {
        history.replaceState(null, "", vorher || location.pathname + location.search);
        return;
    }
    anzeigen();
});

anzeigen({fokus: Boolean(location.hash)});
setInterval(() => { if (!document.hidden) dashboardErneuern(); }, 5000);
