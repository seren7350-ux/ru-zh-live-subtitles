#ifndef RuntimeDir
  #error RuntimeDir is required
#endif
#ifndef AssetsDir
  #error AssetsDir is required
#endif
[Setup]
AppId={{8773A11B-6B74-42AF-85AF-CAD43EB946CF}
AppName=Russian–Chinese Live Subtitles
AppVersion=0.6.0
VersionInfoVersion=0.6.0.0
AppPublisher=seren7350-ux
DefaultDirName={localappdata}\Programs\RuZhLiveSubtitles
DefaultGroupName=Russian–Chinese Live Subtitles
PrivilegesRequired=lowest
SetupArchitecture=x64
MinVersion=10.0
OutputBaseFilename=RuZhSubtitles-0.6.0-Windows-x64
Compression=lzma2/fast
SolidCompression=no
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\ru-zh-subtitles.exe
Uninstallable=not ValidationInstall
SetupLogging=yes
[InstallDelete]
Type: files; Name: "{app}\ru-zh-subtitles-console.exe"
Type: files; Name: "{group}\Model setup instructions.lnk"; Check: not ValidationInstall
[Files]
Source: "{#RuntimeDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#AssetsDir}\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "notices\llama-*-LICENSE.txt"; DestDir: "{app}\runtime\licenses\llama.cpp"; Flags: ignoreversion
[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Icons]
Name: "{group}\Russian–Chinese Live Subtitles"; Filename: "{app}\ru-zh-subtitles.exe"; Check: not ValidationInstall
Name: "{autodesktop}\Russian–Chinese Live Subtitles"; Filename: "{app}\ru-zh-subtitles.exe"; Tasks: desktopicon; Check: not ValidationInstall
[Code]
function ValidationInstall: Boolean;
begin
  Result := ExpandConstant('{param:VALIDATION|0}') = '1';
end;
