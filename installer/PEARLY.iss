; PEARLY installer (Inno Setup 6, free: https://jrsoftware.org/isinfo.php)
; Built by installer\build_windows.bat - do not run directly.
#ifndef Ver
  #define Ver "0.2.0"
#endif

[Setup]
AppName=PEARLY
AppVersion={#Ver}
AppPublisher=Offshore Tech Solutions
DefaultDirName={commonappdata}\PEARLY
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
OutputDir=..\dist
OutputBaseFilename=PEARLY Setup {#Ver}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=PEARLY price check bot

[Tasks]
Name: "desktopicon"; Description: "Put PEARLY on the desktop"
Name: "startup"; Description: "Start PEARLY when this PC starts"

[Dirs]
; staff (normal Windows users) must be able to write here: updates, settings, database, backups
Name: "{app}"; Permissions: users-modify
Name: "{app}\data"; Permissions: users-modify
Name: "{app}\app"; Permissions: users-modify

[Files]
Source: "build\python\*"; DestDir: "{app}\python"; Flags: recursesubdirs ignoreversion
Source: "build\app\*"; DestDir: "{app}\app\{#Ver}"; Flags: recursesubdirs ignoreversion
Source: "..\launcher\launcher.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "build\current.txt"; DestDir: "{app}\app"; Flags: ignoreversion
; company settings and the MASTER format: only on a first install, never over staff edits
Source: "build\seed\settings\*"; DestDir: "{app}\data\settings"; Flags: onlyifdoesntexist recursesubdirs skipifsourcedoesntexist
Source: "build\seed\templates\*"; DestDir: "{app}\data\templates"; Flags: onlyifdoesntexist recursesubdirs skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\PEARLY"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"
Name: "{autodesktop}\PEARLY"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{commonstartup}\PEARLY"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; Tasks: startup

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; Description: "Start PEARLY now"; Flags: postinstall nowait

[UninstallDelete]
; data (settings, history, backups) is kept on uninstall on purpose
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"
