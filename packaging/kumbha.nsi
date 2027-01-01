; Kumbha's Windows installer: one click, for this user only (no admin), like Nyabagam's.
; Built by packaging/build.py, which passes VERSION, STAGE (the files to install) and OUTFILE.
;
; It copies the app to %LOCALAPPDATA%\Programs\Kumbha, then uv (shipped inside) fetches Python 3.11 and the packages
; from uv.lock into .venv there. Settings, keys, memory, models and logs stay in Documents\Kumbha: installing,
; updating and uninstalling never touch them.
;
; Options: /S silent (updates from the app use it), /R start Kumbha when done (after an update).

Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel user

!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh

!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kumbha"
!define PYW "$INSTDIR\.venv\Scripts\pythonw.exe"

Name "Kumbha"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\Kumbha"
InstallDirRegKey HKCU "${UNINST}" "InstallLocation"
ShowInstDetails show
ShowUninstDetails show
BrandingText "Kumbha ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Kumbha"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "Kumbha Setup"
VIAddVersionKey "CompanyName" "Ravana Yogan"
VIAddVersionKey "LegalCopyright" "Ravana Yogan"

!define MUI_ICON "${STAGE}\kumbha.ico"
!define MUI_UNICON "${STAGE}\kumbha.ico"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start Kumbha"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenKumbha
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var running

; Stops the Kumbha that runs from this folder (only that one: a git checkout's Kumbha is left alone).
!macro StopKumbha un
Function ${un}StopKumbha
  System::Call 'Kernel32::SetEnvironmentVariable(t "K_DIR", t "$INSTDIR")'
  nsExec::Exec `powershell -NoProfile -NonInteractive -Command "if (Get-Process pythonw,python -ErrorAction SilentlyContinue | Where-Object { $$_.Path -like ($$env:K_DIR + '\*') }) { exit 1 }"`
  Pop $running
  ${If} $running == 1
    MessageBox MB_OKCANCEL|MB_ICONINFORMATION "Kumbha is running. Setup will close him first." /SD IDOK IDOK +2
    Quit
    nsExec::Exec `powershell -NoProfile -NonInteractive -Command "Get-Process pythonw,python -ErrorAction SilentlyContinue | Where-Object { $$_.Path -like ($$env:K_DIR + '\*') } | Stop-Process -Force; Start-Sleep -Seconds 2"`
    Pop $0
  ${EndIf}
FunctionEnd
!macroend
!insertmacro StopKumbha ""
!insertmacro StopKumbha "un."

Function StartKumbha  ; after an update: stays off if he was switched off in the tray
  SetOutPath "$INSTDIR"
  Exec '"${PYW}" -m kumbha.app --background'
FunctionEnd

Function OpenKumbha  ; the tick box on the last page: opened by hand, so he's active
  SetOutPath "$INSTDIR"
  Exec '"${PYW}" -m kumbha.app'
FunctionEnd

Section "Kumbha"
  SetShellVarContext current
  Call StopKumbha
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\src"  ; drop files a newer version no longer has
  File /r "${STAGE}\*.*"

  DetailPrint "Getting Python 3.11 and Kumbha's packages. The first install downloads about 3 GB; updates only what changed."
  System::Call 'Kernel32::SetEnvironmentVariable(t "UV_PROJECT_ENVIRONMENT", t "$INSTDIR\.venv")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "UV_PYTHON_INSTALL_DIR", t "$INSTDIR\python")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "UV_PYTHON_PREFERENCE", t "only-managed")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "UV_NO_PROGRESS", t "1")'
  nsExec::ExecToLog '"$INSTDIR\uv.exe" sync --frozen --no-dev --project "$INSTDIR"'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "Kumbha's packages could not be installed (uv exit code $0). Check the internet connection and run the setup again." /SD IDOK
    Abort
  ${EndIf}

  CreateShortCut "$SMPROGRAMS\Kumbha.lnk" "${PYW}" "-m kumbha.app" "$INSTDIR\kumbha.ico" 0 SW_SHOWNORMAL "" "Kumbha voice assistant"
  ${IfNot} ${Silent}  ; installed by hand: a desktop shortcut. He only runs when opened (the tray can start him with Windows)
    CreateShortCut "$DESKTOP\Kumbha.lnk" "${PYW}" "-m kumbha.app" "$INSTDIR\kumbha.ico" 0 SW_SHOWNORMAL "" "Kumbha voice assistant"
  ${EndIf}

  WriteUninstaller "$INSTDIR\Uninstall Kumbha.exe"
  WriteRegStr HKCU "${UNINST}" "DisplayName" "Kumbha"
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST}" "Publisher" "Ravana Yogan"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\kumbha.ico"
  WriteRegStr HKCU "${UNINST}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST}" "URLInfoAbout" "https://github.com/RavanaYogan/kumbha"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall Kumbha.exe"'
  WriteRegStr HKCU "${UNINST}" "QuietUninstallString" '"$INSTDIR\Uninstall Kumbha.exe" /S'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1

  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/R" $R1
  ${IfNot} ${Errors}
    Call StartKumbha
  ${ElseIf} $running == 1
  ${AndIf} ${Silent}
    Call StartKumbha  ; setup closed him: start him again
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Call un.StopKumbha
  Delete "$SMPROGRAMS\Kumbha.lnk"
  Delete "$DESKTOP\Kumbha.lnk"
  ; the start-up shortcut only if it starts this copy (a git checkout may own it)
  System::Call 'Kernel32::SetEnvironmentVariable(t "K_LINK", t "$SMSTARTUP\Kumbha.lnk")'
  nsExec::Exec `powershell -NoProfile -NonInteractive -Command "if (Test-Path $$env:K_LINK) { $$s = (New-Object -ComObject WScript.Shell).CreateShortcut($$env:K_LINK); if ($$s.TargetPath -like ($$env:K_DIR + '\*')) { Remove-Item $$env:K_LINK } }"`
  Pop $0
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINST}"
  DetailPrint "Your settings, keys, memory and models in Documents\Kumbha are kept."
SectionEnd
