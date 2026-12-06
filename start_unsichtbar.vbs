Option Explicit

Dim shell, dateisystem, ordner, protokollpfad, exitcode
Set shell = CreateObject("WScript.Shell")
Set dateisystem = CreateObject("Scripting.FileSystemObject")
ordner = dateisystem.GetParentFolderName(WScript.ScriptFullName)
protokollpfad = dateisystem.BuildPath(ordner, "waechter.log")
shell.CurrentDirectory = ordner

exitcode = UnsichtbarAusfuehren( _
    "cmd.exe /d /c "".\start.bat --vorbereiten >> waechter.log 2>&1""", _
    "Vorbereitung")

If exitcode = 0 Then
    exitcode = UnsichtbarAusfuehren( _
        Anfuehren(dateisystem.BuildPath(ordner, ".venv\Scripts\pythonw.exe")) & _
        " -X utf8 " & Anfuehren(dateisystem.BuildPath(ordner, "waechter.py")), _
        "Dienst")
End If

WScript.Quit exitcode

Function Anfuehren(pfad)
    Anfuehren = """" & pfad & """"
End Function

Function UnsichtbarAusfuehren(befehl, schritt)
    On Error Resume Next
    UnsichtbarAusfuehren = shell.Run(befehl, 0, True)
    If Err.Number <> 0 Then
        Protokollieren schritt & " konnte nicht gestartet werden (WSH " & Err.Number & ")."
        UnsichtbarAusfuehren = 1
    ElseIf UnsichtbarAusfuehren <> 0 Then
        Protokollieren schritt & " beendet mit Fehlercode " & UnsichtbarAusfuehren & "."
    End If
    On Error GoTo 0
End Function

Sub Protokollieren(meldung)
    Dim datei
    On Error Resume Next
    Set datei = dateisystem.OpenTextFile(protokollpfad, 8, True)
    If Err.Number = 0 Then
        datei.WriteLine Now & " ERROR " & meldung
        datei.Close
    End If
    On Error GoTo 0
End Sub
