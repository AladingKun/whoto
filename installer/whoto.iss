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
; whoto/desktop.py holds this while Whoto runs: Setup asks to close it first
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

[CustomMessages]
en.DeleteLibrary=Also delete your Whoto library?%n%nThis removes the names you gave, the faces and the backups for good. Your photos are not touched.%n%nChoose No to keep it for when you install Whoto again.
de.DeleteLibrary=Auch deine Whoto-Bibliothek löschen?%n%nDas entfernt die vergebenen Namen, die Gesichter und die Backups endgültig. Deine Fotos bleiben unberührt.%n%nWähle Nein, um sie für eine spätere Installation zu behalten.
es.DeleteLibrary=¿Eliminar también tu biblioteca de Whoto?%n%nEsto borra para siempre los nombres que pusiste, las caras y las copias de seguridad. Tus fotos no se tocan.%n%nElige No para conservarla por si vuelves a instalar Whoto.
fr.DeleteLibrary=Supprimer aussi votre bibliothèque Whoto ?%n%nCela efface définitivement les noms donnés, les visages et les sauvegardes. Vos photos ne sont pas touchées.%n%nChoisissez Non pour la garder si vous réinstallez Whoto.
ja.DeleteLibrary=Whoto のライブラリも削除しますか？%n%n付けた名前、顔、バックアップが完全に削除されます。写真には影響しません。%n%nもう一度インストールするときのために残すには「いいえ」を選んでください。
pt.DeleteLibrary=Excluir também sua biblioteca do Whoto?%n%nIsso apaga para sempre os nomes que você deu, os rostos e os backups. Suas fotos não são alteradas.%n%nEscolha Não para mantê-la caso instale o Whoto de novo.

[Code]
// Uninstalling: what Whoto can download or make again goes; the library (names, faces, backups) only if the user says so
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
  Everything: Boolean;
begin
  if CurUninstallStep <> usPostUninstall then
    exit;
  Data := ExpandConstant('{localappdata}\Whoto');
  if not DirExists(Data) then
    exit;
  DelTree(Data + '\nvidia', True, True, True);
  DelTree(Data + '\exiftool', True, True, True);
  DelTree(Data + '\models', True, True, True);
  DelTree(Data + '\places', True, True, True);
  DelTree(Data + '\cache', True, True, True);
  DelTree(Data + '\webview', True, True, True);
  DeleteFile(Data + '\window.json');
  DeleteFile(Data + '\library.faces.npz');
  DeleteFile(Data + '\running.json');
  DeleteFile(Data + '\whoto.log');
  Everything := Pos('/DELETELIBRARY', Uppercase(GetCmdTail)) > 0;
  if (not Everything) and (not UninstallSilent) and FileExists(Data + '\library.db') then
    Everything := MsgBox(CustomMessage('DeleteLibrary'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if Everything then
    DelTree(Data, True, True, True)
  else
    RemoveDir(Data);  // only when nothing is left in it
end;
