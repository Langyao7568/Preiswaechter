"""Status, Stopp und Browserstart für den Wächter in diesem Projektordner."""

import ctypes
import errno
import json
import msvcrt
import subprocess
import sys
import time
import webbrowser
import _winapi
from collections import deque
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from webapp import DIENST_KENNUNG, PORT as WEB_PORT

ORDNER = Path(__file__).resolve().parent
SPERRDATEI = ORDNER / ".waechter.lock"
LOGDATEI = ORDNER / "waechter.log"
EVENT_MODIFY_STATE = 0x0002
ERROR_FILE_NOT_FOUND = 2
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STOPP_TIMEOUT_MS = 75_000
FILE_PROCESS_IDS_USING_FILE_INFORMATION = 47
PROCESS_COMMAND_LINE_INFORMATION = 60

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
shell32 = ctypes.WinDLL("shell32")

kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
)
kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.LocalFree.argtypes = (wintypes.HLOCAL,)
kernel32.LocalFree.restype = wintypes.HLOCAL
shell32.CommandLineToArgvW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int))
shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)


class IoStatusBlock(ctypes.Structure):
    _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_size_t)]


class Prozessliste(ctypes.Structure):
    _fields_ = [("anzahl", wintypes.ULONG), ("pids", ctypes.c_size_t * 128)]


class UnicodeString(ctypes.Structure):
    _fields_ = [
        ("laenge", wintypes.USHORT),
        ("max_laenge", wintypes.USHORT),
        ("puffer", ctypes.c_void_p),
    ]


ntdll.NtQueryInformationFile.argtypes = (
    wintypes.HANDLE, ctypes.POINTER(IoStatusBlock), ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG,
)
ntdll.NtQueryInformationProcess.argtypes = (
    wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
)


@contextmanager
def handle_schliessen(handle):
    try:
        yield handle
    finally:
        _winapi.CloseHandle(handle)


def gesperrt(datei):
    datei.seek(0)
    try:
        msvcrt.locking(datei.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        if exc.errno != errno.EACCES:
            raise
        return True
    msvcrt.locking(datei.fileno(), msvcrt.LK_UNLCK, 1)
    return False


def pid_lesen(datei):
    # Das erste Byte ist gesperrt. Die PID steht dahinter.
    datei.seek(1)
    eintrag = datei.read(32).strip()
    return int(eintrag) if eintrag.isdigit() else None


def prozesse_mit_sperrdatei(datei):
    # Die Prozessliste gilt nur für die geöffnete Sperrdatei dieses Projekts.
    liste = Prozessliste()
    status = IoStatusBlock()
    ergebnis = ntdll.NtQueryInformationFile(
        msvcrt.get_osfhandle(datei.fileno()), ctypes.byref(status), ctypes.byref(liste),
        ctypes.sizeof(liste), FILE_PROCESS_IDS_USING_FILE_INFORMATION,
    )
    if ergebnis != 0 or liste.anzahl > len(liste.pids):
        raise OSError(f"Prozesse der Sperrdatei konnten nicht ermittelt werden (0x{ergebnis & 0xFFFFFFFF:08X}).")
    return liste.pids[:liste.anzahl]


def python_skript(prozess):
    programmpfad = ctypes.create_unicode_buffer(32768)
    laenge = wintypes.DWORD(len(programmpfad))
    if not kernel32.QueryFullProcessImageNameW(prozess, 0, programmpfad, ctypes.byref(laenge)):
        return None
    if Path(programmpfad.value).name.lower() not in {"python.exe", "pythonw.exe"}:
        return None

    groesse = wintypes.ULONG()
    ntdll.NtQueryInformationProcess(prozess, PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(groesse))
    if groesse.value < ctypes.sizeof(UnicodeString):
        return None
    puffer = ctypes.create_string_buffer(groesse.value)
    if ntdll.NtQueryInformationProcess(
        prozess, PROCESS_COMMAND_LINE_INFORMATION, puffer, groesse, ctypes.byref(groesse),
    ) != 0:
        return None
    befehl = UnicodeString.from_buffer(puffer)
    anzahl = ctypes.c_int()
    argv = shell32.CommandLineToArgvW(ctypes.wstring_at(befehl.puffer, befehl.laenge // 2), ctypes.byref(anzahl))
    if not argv:
        return None
    try:
        argumente = iter(argv[1:anzahl.value])
        for argument in argumente:
            if argument == "--":
                return next(argumente, None)
            if argument == "-" or argument.startswith(("-c", "-m")):
                return None
            if argument in {"-W", "-X", "--check-hash-based-pycs"}:
                next(argumente, None)
            elif not argument.startswith("-"):
                return argument
    finally:
        kernel32.LocalFree(argv)
    return None


def ist_projektwaechter(prozess):
    skript = python_skript(prozess)
    if skript is None:
        return False
    pfad = Path(skript)
    if pfad.is_absolute():
        return pfad.resolve() == ORDNER / "waechter.py"
    # Relative Starts (start.bat) sind bereits über diese Projekt-Sperrdatei identifiziert.
    return pfad.name.lower() == "waechter.py"


def prozess_stoppen(prozess, pid, aeltere_version=False):
    # Bei fehlendem Zugriff darf der Rückfall für alte Versionen nicht greifen.
    signal = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, f"Global\\Preiswaechter-{pid}")
    if not signal and ctypes.get_last_error() == ERROR_FILE_NOT_FOUND:
        # Eine beim Update noch laufende Version kennt nur den früheren Namen.
        signal = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, f"Global\\PortaSplit-Waechter-{pid}")
    if not signal:
        fehler = ctypes.get_last_error()
        if not aeltere_version or fehler != ERROR_FILE_NOT_FOUND:
            raise ctypes.WinError(fehler)
        print(f"Beende ältere Wächter-Version direkt (PID {pid}).", flush=True)
        _winapi.TerminateProcess(prozess, 0)
    else:
        with handle_schliessen(signal):
            _winapi.SetEvent(signal)
        print(f"Stopp angefordert (PID {pid}).", flush=True)

    if _winapi.WaitForSingleObject(prozess, STOPP_TIMEOUT_MS) == _winapi.WAIT_TIMEOUT:
        print(f"Wächter beendet sich noch (PID {pid}).")
        return 1
    print(f"Wächter beendet (PID {pid}).")
    return 0


def altes_exemplar_stoppen(datei):
    with ExitStack() as handles:
        kandidaten = []
        rechte = PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | _winapi.SYNCHRONIZE
        for pid in prozesse_mit_sperrdatei(datei):
            try:
                prozess = _winapi.OpenProcess(rechte, False, pid)
            except OSError:
                continue
            handles.enter_context(handle_schliessen(prozess))
            if ist_projektwaechter(prozess):
                kandidaten.append((pid, prozess))
        if len(kandidaten) != 1:
            raise OSError("Gestartete ältere Version konnte nicht eindeutig zugeordnet werden.")
        pid, prozess = kandidaten[0]
        hinterlegte_pid = pid_lesen(datei)
        if not gesperrt(datei) or hinterlegte_pid not in (None, pid):
            raise OSError("Der laufende Wächter hat gewechselt. Bitte stopp.bat erneut ausführen.")
        return prozess_stoppen(prozess, pid, aeltere_version=hinterlegte_pid is None)


def stoppen(datei, pid):
    if pid is None:
        return altes_exemplar_stoppen(datei)
    rechte = PROCESS_QUERY_LIMITED_INFORMATION | _winapi.SYNCHRONIZE
    with handle_schliessen(_winapi.OpenProcess(rechte, False, pid)) as prozess:
        if pid not in prozesse_mit_sperrdatei(datei) or not ist_projektwaechter(prozess):
            raise OSError("Die angegebene PID gehört nicht zum Wächter dieses Ordners.")
        return prozess_stoppen(prozess, pid)


def log_anzeigen():
    try:
        with LOGDATEI.open(encoding="utf-8", errors="replace") as log:
            zeilen = deque(log, maxlen=15)
    except FileNotFoundError:
        print("waechter.log ist noch nicht vorhanden.")
        return
    print("\nLetzte 15 Zeilen aus waechter.log")
    print("".join(zeilen).rstrip("\r\n"))


def oberflaeche_erreichbar():
    verbindung = HTTPConnection("127.0.0.1", WEB_PORT, timeout=1)
    try:
        verbindung.request("GET", "/api/gesundheit")
        antwort = verbindung.getresponse()
        if antwort.status != 200:
            return False
        kennung = json.loads(antwort.read(256))
        return kennung in ({"dienst": DIENST_KENNUNG}, {"dienst": "klima-preisbot"})
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        verbindung.close()


def oberflaeche_oeffnen():
    try:
        with SPERRDATEI.open("r+b", buffering=0) as datei:
            laeuft = gesperrt(datei)
    except FileNotFoundError:
        laeuft = False
    if not oberflaeche_erreichbar():
        startprozess = None
        if not laeuft:
            startprozess = subprocess.Popen(["wscript.exe", str(ORDNER / "start_unsichtbar.vbs")], cwd=ORDNER,
                                            creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            print("Der Wächter läuft. Warte auf die Oberfläche …", flush=True)
        deadline = time.monotonic() + (5 if laeuft else 60)
        while not oberflaeche_erreichbar():
            if time.monotonic() >= deadline or (startprozess is not None and startprozess.poll() is not None):
                print("Die Oberfläche ist nicht erreichbar. Bitte status.bat ausführen.", file=sys.stderr)
                if laeuft:
                    print("Für den Wechsel von der alten Version zuerst stopp.bat ausführen.", file=sys.stderr)
                return 1
            time.sleep(0.25)
    url = f"http://127.0.0.1:{WEB_PORT}/"
    if not webbrowser.open(url):
        print(f"Bitte im Browser öffnen: {url}")
    return 0


def main(aktion):
    try:
        if aktion == "oberflaeche":
            return oberflaeche_oeffnen()
        try:
            datei = SPERRDATEI.open("r+b", buffering=0)
        except FileNotFoundError:
            datei = None
        if datei is None:
            print("Wächter läuft nicht.")
        else:
            with datei:
                if not gesperrt(datei):
                    print("Wächter läuft nicht.")
                elif aktion == "stopp":
                    return stoppen(datei, pid_lesen(datei))
                else:
                    pid = pid_lesen(datei)
                    print("Wächter läuft (ältere Version)." if pid is None else f"Wächter läuft (PID {pid}).")
                    if oberflaeche_erreichbar():
                        print(f"Oberfläche: http://127.0.0.1:{WEB_PORT}/")
        if aktion == "status":
            log_anzeigen()
        return 0
    except OSError as exc:
        print(f"Wächter konnte nicht geprüft oder beendet werden ({exc})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
