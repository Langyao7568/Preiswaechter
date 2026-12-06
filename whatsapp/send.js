import { Console } from 'node:console';
import { writeSync } from 'node:fs';
import { access } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { Writable } from 'node:stream';
import { fileURLToPath } from 'node:url';

const AUTH = fileURLToPath(new URL('./auth', import.meta.url));
const TIMEOUT = 60_000;
const VERSION_TIMEOUT = 4_500;
const VERSUCH_TIMEOUT = 25_000;
const KOPPEL_TIMEOUT = 180_000;
const ABGEMELDET = 'WhatsApp abgemeldet - koppeln.bat erneut ausführen';
const NICHT_GEKOPPELT = 'WhatsApp ist nicht gekoppelt. Bitte koppeln.bat ausführen.';
const SITZUNGSFEHLER = 'WhatsApp-Sitzungsdateien konnten nicht gelesen werden.';
const ALLGEMEINER_FEHLER = 'WhatsApp-Vorgang fehlgeschlagen. Bitte Verbindung und Kopplung prüfen.';
const KOPPEL_ZEITFEHLER = 'Zeitlimit beim Koppeln erreicht. Bitte koppeln.bat erneut ausführen.';
const CLOSE_GRUENDE = {
    403: 'Zugriff verweigert',
    405: 'WhatsApp-Web-Client abgelehnt',
    408: 'Verbindung verloren oder Zeitlimit erreicht',
    411: 'Mehrgeräte-Sitzung inkompatibel',
    428: 'Verbindung geschlossen',
    440: 'Verbindung ersetzt',
    500: 'Sitzungs- oder Verbindungsfehler',
    503: 'Dienst nicht verfügbar',
    515: 'Neuverbindung erforderlich',
};

class Bedienfehler extends Error {
    constructor(meldung, code = 1, status) {
        super(meldung);
        this.code = code;
        this.status = status;
    }
}

function beenden(code, meldung) {
    try {
        writeSync(code === 0 ? 1 : 2, meldung + '\n');
    } finally {
        process.exit(code);
    }
}

async function nachricht_lesen() {
    process.stdin.setEncoding('utf8');
    let nachricht = '';
    for await (const teil of process.stdin) {
        nachricht += teil;
    }
    if (!nachricht.trim()) {
        throw new Bedienfehler('Bitte den Nachrichtentext über stdin übergeben.');
    }
    return nachricht;
}

export function schluessel_im_speicher(dateischluessel) {
    const speicher = new Map();
    return {
        async get(typ, ids) {
            const geaendert = speicher.get(typ) ?? new Map();
            speicher.set(typ, geaendert);
            const datei_ids = ids.filter(id => !geaendert.has(id));
            const daten = datei_ids.length ? await dateischluessel.get(typ, datei_ids) : {};
            for (const id of ids) {
                if (geaendert.has(id)) {
                    daten[id] = geaendert.get(id);
                }
            }
            return daten;
        },
        async set(daten) {
            for (const [typ, eintraege] of Object.entries(daten)) {
                const geaendert = speicher.get(typ) ?? new Map();
                for (const [id, wert] of Object.entries(eintraege)) {
                    geaendert.set(id, wert);
                }
                speicher.set(typ, geaendert);
            }
        },
    };
}

function fehlerstatus(fehler) {
    const status = fehler?.output?.statusCode;
    return Number.isInteger(status) && status >= 100 && status <= 599 ? status : undefined;
}

function verbindungsfehler(fehler) {
    const status = fehlerstatus(fehler);
    if (status === 401) {
        return new Bedienfehler(ABGEMELDET, 2, status);
    }
    if (status === undefined) {
        return new Bedienfehler('WhatsApp-Verbindung ohne Statuscode geschlossen.');
    }
    const grund = CLOSE_GRUENDE[status] ?? 'unbekannter Grund';
    return new Bedienfehler(`WhatsApp-Verbindung geschlossen (Code ${status}: ${grund}).`,
        status === 408 ? 3 : 1, status);
}

function sendefehler(fehler) {
    const status = fehlerstatus(fehler);
    if (status in CLOSE_GRUENDE || status === 401) {
        return verbindungsfehler(fehler);
    }
    const grund = status === undefined ? '' : ` (Code ${status})`;
    return new Bedienfehler(`WhatsApp-Fehler beim Senden${grund}.`);
}

async function mit_verbindung(socket, { koppeln, qr_anzeigen, timeout, offen }) {
    let zeitgeber;
    let aktualisieren;
    let verbunden = false;
    try {
        return await new Promise((erfolg, abbruch) => {
            zeitgeber = setTimeout(() => {
                const phase = verbunden ? 'beim Warten auf die Serverbestätigung' : 'beim Verbindungsaufbau';
                abbruch(new Bedienfehler(koppeln ? KOPPEL_ZEITFEHLER : `WhatsApp-Zeitlimit ${phase} erreicht.`, 3));
            }, timeout);
            aktualisieren = ({ connection, qr, lastDisconnect }) => {
                if (connection === 'close') {
                    abbruch(verbindungsfehler(lastDisconnect?.error));
                } else if (qr && !koppeln) {
                    abbruch(new Bedienfehler(NICHT_GEKOPPELT, 2));
                } else if (qr) {
                    qr_anzeigen(qr);
                } else if (connection === 'open' && !verbunden) {
                    verbunden = true;
                    Promise.resolve().then(offen).then(erfolg, abbruch);
                }
            };
            socket.ev.on('connection.update', aktualisieren);
        });
    } finally {
        clearTimeout(zeitgeber);
        socket.ev.off('connection.update', aktualisieren);
    }
}

async function mit_bestaetigung_senden(socket, jid, nachricht, messageId, timeout) {
    let ack, gesendet;
    try {
        // Vor dem Senden registrieren, damit die Serverbestätigung nicht verloren geht.
        [ack, gesendet] = await Promise.all([
            socket.waitForMessage(messageId, timeout),
            socket.sendMessage(jid, { text: nachricht, linkPreview: null }, { messageId }),
        ]);
    } catch (fehler) {
        throw sendefehler(fehler);
    }
    if (!ack) {
        throw new Bedienfehler('WhatsApp-Zeitlimit beim Warten auf die Serverbestätigung erreicht.', 3);
    }
    if (!gesendet || ack.tag !== 'ack' || ack.attrs?.class !== 'message' || ack.attrs.id !== messageId || ack.attrs.error) {
        const code = ack.attrs?.error;
        const grund = /^[1-5]\d{2}$/.test(code) ? ` (Code ${code})` : '';
        throw new Bedienfehler(`WhatsApp hat den Versand nicht bestätigt${grund}.`);
    }
    return 'WhatsApp-Nachricht vom Server bestätigt.';
}

export async function ausfuehren({ makeWASocket, socket_optionen, saveCreds, DisconnectReason, koppeln,
    pruefen, qr_anzeigen, jid, nachricht, messageId, timeout = VERSUCH_TIMEOUT }) {
    let erster_fehler;
    for (let versuch = 0; ; versuch++) {
        let socket;
        let speicherung = Promise.resolve();
        try {
            socket = makeWASocket(socket_optionen);
            if (!pruefen) {
                socket.ev.on('creds.update', () => {
                    speicherung = speicherung.then(saveCreds);
                    void speicherung.catch(() => {});
                });
            }
            return await mit_verbindung(socket, {
                koppeln, qr_anzeigen, timeout: koppeln ? KOPPEL_TIMEOUT : timeout,
                offen: async () => {
                    if (koppeln) {
                        try {
                            await speicherung;
                            await saveCreds();
                        } catch {
                            throw new Bedienfehler('WhatsApp-Sitzung konnte nicht gespeichert werden.');
                        }
                        return 'WhatsApp erfolgreich gekoppelt. Die Sitzung wurde lokal in whatsapp/auth gespeichert.';
                    }
                    if (pruefen) {
                        return 'WhatsApp verbunden. Gekoppelt: ja. Abgemeldet: nein.';
                    }
                    return mit_bestaetigung_senden(socket, jid, nachricht, messageId, timeout);
                },
            });
        } catch (fehler) {
            const grund = fehler instanceof Bedienfehler ? fehler : verbindungsfehler(fehler);
            if (koppeln && grund.status === DisconnectReason.restartRequired) {
                continue;
            }
            if (!koppeln && !pruefen && versuch === 0 && grund.code !== 2) {
                erster_fehler = grund.message;
                continue;
            }
            if (erster_fehler && erster_fehler !== grund.message) {
                grund.message = `${erster_fehler}\n${grund.message}`;
            }
            throw grund;
        } finally {
            if (socket) {
                await socket.end(undefined).catch(() => {});
                await speicherung.catch(() => {});
            }
        }
    }
}

async function main() {
    const [aktion, nummer, ...weitere] = process.argv.slice(2);
    const koppeln = aktion === '--koppeln' && nummer === undefined;
    const pruefen = aktion === '--pruefen' && nummer === undefined;
    if (!koppeln && !pruefen && (aktion !== '--an' || !nummer || weitere.length)) {
        throw new Bedienfehler('Aufruf: node whatsapp/send.js --koppeln, --pruefen oder --an <nummer>');
    }
    let lokal_gekoppelt = false;
    const pruefstatus = status => '\nWhatsApp-Status: ' + status;
    const offen = 'Gekoppelt: ja (lokale Sitzung vorhanden). Abgemeldet: unbekannt.';
    const gesamtzeit = koppeln ? KOPPEL_ZEITFEHLER : 'WhatsApp-Zeitlimit für den Vorgang erreicht.';
    setTimeout(() => beenden(3, gesamtzeit + (pruefen ? pruefstatus(lokal_gekoppelt ? offen
        : 'Gekoppelt: unbekannt. Abgemeldet: unbekannt.') : '')), koppeln ? KOPPEL_TIMEOUT : TIMEOUT);

    if (!koppeln) {
        await access(join(AUTH, 'creds.json')).catch(fehler => {
            throw fehler.code === 'ENOENT' ? new Bedienfehler(NICHT_GEKOPPELT, 2) : new Bedienfehler(SITZUNGSFEHLER);
        });
    }
    if (!koppeln && !pruefen && !/^\+?[1-9][0-9]{6,14}$/.test(nummer.trim())) {
        throw new Bedienfehler('Bitte eine gültige Empfängernummer im internationalen Format angeben.');
    }

    // Signal kann unabhängig vom Baileys-Logger Sitzungsdaten auf der Konsole ausgeben.
    const still = new Writable({ write(_daten, _kodierung, fertig) { fertig(); } });
    globalThis.console = new Console(still, still);
    const { default: makeWASocket, DEFAULT_CONNECTION_CONFIG, DisconnectReason,
        fetchLatestWaWebVersion, generateMessageIDV2, useMultiFileAuthState } = await import('@whiskeysockets/baileys');
    const { state, saveCreds } = await useMultiFileAuthState(AUTH).catch(() => {
        throw new Bedienfehler(SITZUNGSFEHLER);
    });
    lokal_gekoppelt = !!state.creds.me?.id;
    if (!koppeln && !lokal_gekoppelt) {
        throw new Bedienfehler(NICHT_GEKOPPELT, 2);
    }
    const qr_terminal = koppeln ? (await import('qrcode-terminal')).default : null;
    const qr_anzeigen = qr => {
        qr_terminal.generate(qr, { small: true }, bild => {
            process.stdout.write('In WhatsApp unter „Verknüpfte Geräte“ diesen QR-Code scannen.\n' + bild + '\n');
        });
    };
    const senden = !koppeln && !pruefen;
    const { version } = await fetchLatestWaWebVersion({ signal: AbortSignal.timeout(VERSION_TIMEOUT) });
    const socket_optionen = {
        auth: pruefen ? { creds: state.creds, keys: schluessel_im_speicher(state.keys) } : state,
        version,
        logger: DEFAULT_CONNECTION_CONFIG.logger.child({}, { level: 'silent' }),
        markOnlineOnConnect: false,
        syncFullHistory: false,
        connectTimeoutMs: koppeln ? DEFAULT_CONNECTION_CONFIG.connectTimeoutMs : VERSUCH_TIMEOUT,
        ...(pruefen ? { fireInitQueries: false, shouldSyncHistoryMessage: () => false, shouldIgnoreJid: () => true } : {}),
    };
    try {
        return await ausfuehren({
            makeWASocket, socket_optionen, saveCreds, DisconnectReason, koppeln, pruefen, qr_anzeigen,
            jid: senden ? nummer.trim().replace(/^\+/, '') + '@s.whatsapp.net' : null,
            nachricht: senden ? await nachricht_lesen() : null,
            // Bei einem fehlenden ACK dieselbe Nachrichten-ID für die Neuverbindung verwenden.
            messageId: senden ? generateMessageIDV2(state.creds.me.id) : null,
        });
    } catch (fehler) {
        if (pruefen) {
            const status = fehler.status === DisconnectReason.loggedOut ? 'Gekoppelt: nein. Abgemeldet: ja.'
                : fehler.code === 2 ? 'Gekoppelt: nein. Abgemeldet: unbekannt.' : offen;
            fehler.message += pruefstatus(status);
        }
        throw fehler;
    }
}

if (import.meta.main ?? (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url))) {
    process.on('uncaughtException', () => beenden(1, ALLGEMEINER_FEHLER));
    process.on('unhandledRejection', () => beenden(1, ALLGEMEINER_FEHLER));
    try {
        beenden(0, await main());
    } catch (fehler) {
        if (fehler instanceof Bedienfehler) {
            const fehlt = fehler.message === NICHT_GEKOPPELT && process.argv[2] === '--pruefen';
            beenden(fehler.code, fehler.message + (fehlt ? '\nWhatsApp-Status: Gekoppelt: nein. Abgemeldet: unbekannt.' : ''));
        }
        if (fehler?.code === 'ERR_MODULE_NOT_FOUND') {
            beenden(1, 'WhatsApp-Abhängigkeiten fehlen. Bitte start.bat oder koppeln.bat ausführen.');
        }
        beenden(1, ALLGEMEINER_FEHLER);
    }
}
