import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { test } from 'node:test';
import { ausfuehren, schluessel_im_speicher } from './send.js';

const MESSAGE_ID = 'test-nachricht';
const JID = 'empfaenger@s.whatsapp.net';
const NACHRICHT = 'Testtext';

function schliessen(ev, statusCode) {
    ev.emit('connection.update', { connection: 'close', lastDisconnect: { error: { output: { statusCode } } } });
}

function testverbindung(t, { sendefehler, verbindungsfehler } = {}) {
    const ev = new EventEmitter();
    return {
        ev,
        verbinden() {
            ev.emit('creds.update', {});
            if (verbindungsfehler) {
                schliessen(ev, verbindungsfehler);
            } else {
                ev.emit('connection.update', { connection: 'open' });
            }
        },
        waitForMessage: t.mock.fn(async id => {
            if (sendefehler) {
                return new Promise(() => {});
            }
            return { tag: 'ack', attrs: { class: 'message', id } };
        }),
        sendMessage: t.mock.fn(async () => {
            if (sendefehler) {
                schliessen(ev, sendefehler);
            }
            return {};
        }),
        end: t.mock.fn(async () => {}),
    };
}

function testlauf(t, verbindungen, pruefen = false) {
    const offene_versuche = verbindungen.values();
    const makeWASocket = t.mock.fn(() => {
        const socket = offene_versuche.next().value;
        assert.ok(socket, 'Es wurde eine unerwartete Neuverbindung angefordert');
        queueMicrotask(() => socket.verbinden());
        return socket;
    });
    const saveCreds = t.mock.fn(async () => {});
    const ergebnis = ausfuehren({
        makeWASocket, socket_optionen: {}, saveCreds, DisconnectReason: { restartRequired: 515 },
        koppeln: false, pruefen, jid: JID, nachricht: NACHRICHT, messageId: MESSAGE_ID,
    });
    return { makeWASocket, saveCreds, ergebnis };
}

test('Verbindungsabbruch beim Versand verbindet einmal neu und behält die Nachrichten-ID', async t => {
    const erster = testverbindung(t, { sendefehler: 428 });
    const zweiter = testverbindung(t);
    const { makeWASocket, ergebnis } = testlauf(t, [erster, zweiter]);

    assert.equal(await ergebnis, 'WhatsApp-Nachricht vom Server bestätigt.');
    assert.equal(makeWASocket.mock.callCount(), 2);
    for (const socket of [erster, zweiter]) {
        assert.equal(socket.waitForMessage.mock.callCount(), 1);
        assert.equal(socket.waitForMessage.mock.calls[0].arguments[0], MESSAGE_ID);
        assert.equal(socket.sendMessage.mock.callCount(), 1);
        assert.deepEqual(socket.sendMessage.mock.calls[0].arguments, [
            JID, { text: NACHRICHT, linkPreview: null }, { messageId: MESSAGE_ID },
        ]);
        assert.equal(socket.end.mock.callCount(), 1);
    }
});

test('Ein zweiter Verbindungsabbruch beendet den Versand', async t => {
    const erster = testverbindung(t, { sendefehler: 428 });
    const zweiter = testverbindung(t, { verbindungsfehler: 503 });
    const { makeWASocket, ergebnis } = testlauf(t, [erster, zweiter]);

    await assert.rejects(ergebnis, { message: /Code 428.*\n.*Code 503/ });
    assert.equal(makeWASocket.mock.callCount(), 2);
    assert.equal(zweiter.sendMessage.mock.callCount(), 0);
    assert.equal(zweiter.end.mock.callCount(), 1);
});

test('Bei einer Abmeldung meldet der Helfer die erforderliche Kopplung ohne Neuverbindung', async t => {
    const socket = testverbindung(t, { sendefehler: 401 });
    const { makeWASocket, ergebnis } = testlauf(t, [socket]);

    await assert.rejects(ergebnis, { code: 2, message: 'WhatsApp abgemeldet - koppeln.bat erneut ausführen' });
    assert.equal(makeWASocket.mock.callCount(), 1);
    assert.equal(socket.end.mock.callCount(), 1);
});

test('--pruefen verbindet und trennt ohne Versand, ACK oder Speicherung', async t => {
    const socket = testverbindung(t);
    const { makeWASocket, saveCreds, ergebnis } = testlauf(t, [socket], true);

    assert.equal(await ergebnis, 'WhatsApp verbunden. Gekoppelt: ja. Abgemeldet: nein.');
    assert.equal(makeWASocket.mock.callCount(), 1);
    assert.equal(socket.sendMessage.mock.callCount(), 0);
    assert.equal(socket.waitForMessage.mock.callCount(), 0);
    assert.equal(socket.end.mock.callCount(), 1);
    assert.equal(saveCreds.mock.callCount(), 0);
});

test('Schlüsseländerungen und Löschungen bleiben im Prüfspeicher', async t => {
    const dateischluessel = {
        get: t.mock.fn(async (_typ, ids) => Object.fromEntries(ids.map(id => [id, 'Dateiwert']))),
        set: t.mock.fn(async () => {}),
    };
    const schluessel = schluessel_im_speicher(dateischluessel);

    await schluessel.set({ session: { geaendert: 'Neuer Wert', geloescht: null } });
    assert.deepEqual(await schluessel.get('session', ['geaendert', 'geloescht', 'sonstiger']), {
        geaendert: 'Neuer Wert', geloescht: null, sonstiger: 'Dateiwert',
    });
    assert.equal(dateischluessel.get.mock.callCount(), 1);
    assert.deepEqual(dateischluessel.get.mock.calls[0].arguments, ['session', ['sonstiger']]);
    assert.equal(dateischluessel.set.mock.callCount(), 0);
});
