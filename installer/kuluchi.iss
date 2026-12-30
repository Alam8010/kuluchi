; The installer: Kuluchi-Setup.exe. build.ps1 uses this. It needs no administrator, because it installs for one person.

#ifndef Version
  #define Version "0"
#endif

[Setup]
AppId={{7C0B0E3B-5B0C-4E0E-9C59-7F5C6E0B8A41}
AppName=Kuluchi
AppVersion={#Version}
AppVerName=Kuluchi {#Version}
AppPublisher=Kuluchi
AppPublisherURL=https://github.com/Alam8010/kuluchi
DefaultDirName={autopf}\Kuluchi
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
DisableDirPage=auto
AppMutex=Kuluchi is running
SetupIconFile=build\kuluchi.ico
UninstallDisplayIcon={app}\Kuluchi.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=build
OutputBaseFilename=Kuluchi-Setup

[Messages]
WelcomeLabel2=This installs Kuluchi, a voice assistant for your PC.%n%nWhen he starts for the first time, he downloads his ears and his voice (1.7 GB). He needs about 3 GB of room on your disk, and a microphone.
SetupAppRunningError=Kuluchi is running. Please close his window first, then press OK.
UninstallAppRunningError=Kuluchi is running. Please close his window first, then press OK.

[Tasks]
Name: desktop; Description: "Put Kuluchi on the desktop"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "build\dist\Kuluchi\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "build\licences\*"; DestDir: "{app}\licences"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Kuluchi"; Filename: "{app}\Kuluchi.exe"; AppUserModelID: "Kuluchi"; Comment: "Your voice assistant"
Name: "{autodesktop}\Kuluchi"; Filename: "{app}\Kuluchi.exe"; AppUserModelID: "Kuluchi"; Tasks: desktop

[Run]
Filename: "{app}\Kuluchi.exe"; Description: "Start Kuluchi"; Flags: nowait postinstall skipifsilent

[Code]
{ What he remembers stays, unless they want it gone. A copy that runs from its source code has its libraries in the same
  place ("venv") and still needs all of it, so then nothing is asked or deleted. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Home, Names: String;
  Parts: TStringList;
  I: Integer;
begin
  Home := ExpandConstant('{%USERPROFILE}\.kuluchi');
  if (Step <> usPostUninstall) or UninstallSilent or not DirExists(Home) or DirExists(Home + '\venv') then
    exit;
  if MsgBox('Should everything else go too: what Kuluchi remembers, your settings and keys, and the models that he downloaded?',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    exit;
  Names := 'data,logs,models,local,claude,gpt,keys';
  Parts := TStringList.Create;
  Parts.CommaText := Names;
  for I := 0 to Parts.Count - 1 do
    DelTree(Home + '\' + Parts[I], True, True, True);
  Parts.Free;
  DeleteFile(Home + '\settings.toml');
  DeleteFile(Home + '\ready');
  RemoveDir(Home);
end;
