Unicode True
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!define APP "YT Downloader"
!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\YTDownloader"
Name "${APP}"
OutFile "../dist/YT-Downloader-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\YTDownloader"
RequestExecutionLevel user
SetCompressor zlib
SetCompress auto
SetOverwrite on
Icon "../downloader/music.ico"
UninstallIcon "../downloader/music.ico"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileDescription" "YT Downloader Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "YT Downloader contributors"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION Launch
!define MUI_FINISHPAGE_RUN_TEXT "Άνοιγμα του YT Downloader"
!define MUI_WELCOMEPAGE_TEXT "Η εφαρμογή θα εγκατασταθεί για τον τρέχοντα χρήστη και θα ενημερώνεται αυτόματα.$\r$\n$\r$\nΓια τεχνική υποστήριξη, αποστέλλονται στο Firebase στοιχεία χρήσης, σφαλμάτων και ελέγχου USB με τυχαίο κωδικό. Δεν περιλαμβάνονται σύνδεσμοι ή τίτλοι τραγουδιών. Μπορείτε να απενεργοποιήσετε την αποστολή πατώντας F1."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Greek"

!macro CheckRunning
    IfFileExists "$INSTDIR\running.lock" 0 done
    ClearErrors
    Delete "$INSTDIR\running.lock"
    IfErrors 0 done
    MessageBox MB_OK|MB_ICONEXCLAMATION "Κλείστε πρώτα το YT Downloader." /SD IDOK
    Abort
    done:
!macroend

Function .onInit
    ${IfNot} ${RunningX64}
        MessageBox MB_OK "Απαιτούνται Windows 64-bit." /SD IDOK
        Abort
    ${EndIf}
    !insertmacro CheckRunning
FunctionEnd

Function un.onInit
    !insertmacro CheckRunning
FunctionEnd

Function Launch
    ExecShell "open" "$SMPROGRAMS\${APP}.lnk"
FunctionEnd

Section "YT Downloader"
    SetShellVarContext current
    SetOutPath "$INSTDIR\base"
    File /r "../build/base/*"
    SetOutPath "$INSTDIR"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    CreateShortCut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\base\python\pythonw.exe" '-I -B "$INSTDIR\base\app\run.py" --launch' "$INSTDIR\base\app\downloader\music.ico"
    CreateShortCut "$DESKTOP\${APP}.lnk" "$INSTDIR\base\python\pythonw.exe" '-I -B "$INSTDIR\base\app\run.py" --launch' "$INSTDIR\base\app\downloader\music.ico"
    WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "${APP}"
    WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "$INSTDIR\base\app\downloader\music.ico"
    WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "${UNINSTALL}" "NoModify" 1
    WriteRegDWORD HKCU "${UNINSTALL}" "NoRepair" 1
SectionEnd

Section "Uninstall"
    SetShellVarContext current
    Delete "$SMPROGRAMS\${APP}.lnk"
    Delete "$DESKTOP\${APP}.lnk"
    DeleteRegKey HKCU "${UNINSTALL}"
    RMDir /r "$INSTDIR\updates"
    RMDir /r "$INSTDIR\base"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir /r "$INSTDIR\diagnostics"
    Delete "$INSTDIR\desktop.log"
    Delete "$INSTDIR\started"
    Delete "$INSTDIR\running.lock"
    RMDir "$INSTDIR"
SectionEnd
