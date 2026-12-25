; How Inno Setup makes WhotoSetup.exe from dist\Whoto:  iscc /DVersion=1.0.0 installer\whoto.iss
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{B6B0C0B4-6C0E-4B0E-9A55-6D8E6F1A7C21}
AppName=Whoto
AppVersion={#Version}
AppPublisher=Alading Kun
AppPublisherURL=https://aladingkun.com
AppSupportURL=https://github.com/AladingKun/whoto
; for this user only: no administrator needed
PrivilegesRequired=lowest
DefaultDirName={autopf}\Whoto
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; whoto/desktop.py holds this while Whoto runs: Setup asks to quit it first
AppMutex=WhotoRunning
SetupIconFile=whoto.ico
UninstallDisplayIcon={app}\Whoto.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=WhotoSetup

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; an update: nothing of the old version stays behind (the library is elsewhere: %LOCALAPPDATA%\Whoto)
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Whoto\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Whoto"; Filename: "{app}\Whoto.exe"
Name: "{autodesktop}\Whoto"; Filename: "{app}\Whoto.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Whoto.exe"; Description: "{cm:LaunchProgram,Whoto}"; Flags: postinstall nowait skipifsilent
