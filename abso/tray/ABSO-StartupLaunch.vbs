' ABSO-StartupLaunch.vbs - Console-free logon entry point for the startup task
' Task Scheduler starting powershell.exe directly creates a visible console
' that only hides once the script runs; at logon that console can be torn down
' before PowerShell initializes (exit 0xC000013A), so the tray never starts.
' wscript.exe has no console, and Run with window style 0 creates PowerShell
' already hidden. The task passes ABSO-StartupLaunch.ps1 as the argument so
' startup-status checks keep matching the launcher path.

Set objShell = CreateObject("WScript.Shell")
Set objFSO = CreateObject("Scripting.FileSystemObject")

strScriptDir = objFSO.GetParentFolderName(WScript.ScriptFullName)
strLauncher = objFSO.BuildPath(strScriptDir, "ABSO-StartupLaunch.ps1")

' Only accept an argument that names the sibling launcher; anything else falls
' back to it, so this file cannot be used to run an arbitrary script.
If WScript.Arguments.Count > 0 Then
    strRequested = objFSO.GetAbsolutePathName(WScript.Arguments(0))
    If LCase(strRequested) = LCase(strLauncher) Then
        strLauncher = strRequested
    End If
End If

objShell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & strLauncher & """", 0, False

Set objShell = Nothing
Set objFSO = Nothing
