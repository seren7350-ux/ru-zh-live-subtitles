#ifndef PackageDir
  #error Use build_offline.py to generate the package definitions
#endif
#ifndef AppVersion
  #error AppVersion is required
#endif
[Setup]
AppId={{8773A11B-6B74-42AF-85AF-CAD43EB946CF}
AppName=Russian–Chinese Live Subtitles
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
AppPublisher=seren7350-ux
DefaultDirName={localappdata}\Programs\RuZhLiveSubtitles
DefaultGroupName=Russian–Chinese Live Subtitles
PrivilegesRequired=lowest
SetupArchitecture=x64
MinVersion=10.0
OutputBaseFilename=RuZhSubtitles-{#AppVersion}-Setup-x64
ArchiveExtraction=full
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
Source: "{#PackageDir}\dependencies.txt"; Flags: dontcopy
#include PackageDir + "\application.iss"
[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Icons]
Name: "{group}\Russian–Chinese Live Subtitles"; Filename: "{app}\ru-zh-subtitles.exe"; Check: not ValidationInstall
Name: "{autodesktop}\Russian–Chinese Live Subtitles"; Filename: "{app}\ru-zh-subtitles.exe"; Tasks: desktopicon; Check: not ValidationInstall
[Code]
var
  Names, Hashes: TArrayOfString;
  Needed: array of Boolean;
  ExtractionPage: TExtractionWizardPage;

function ValidationInstall: Boolean;
begin
  Result := ExpandConstant('{param:VALIDATION|0}') = '1';
end;

procedure InitializeWizard;
begin
  ExtractionPage := CreateExtractionPage('Installing offline dependencies',
    'Unpacking the required components.', nil);
  ExtractionPage.ShowArchiveInsteadOfFile := True;
end;

function NeedsPackage(Index: Integer): Boolean;
begin
  Result := False;
  if Index < GetArrayLength(Needed) then Result := Needed[Index];
end;

procedure ScanInstalledFiles;
var
  Lines: TArrayOfString;
  I, N, Separator: Integer;
  Line, RelativeName, Target: String;
begin
  { Adapted from the 0.4.2 InstalledRuntimeMatches file-by-file SHA-256 check. }
  if not LoadStringsFromFile(ExpandConstant('{tmp}\dependencies.txt'), Lines) then
    RaiseException('Could not read dependency checksums.');
  N := -1;
  for I := 0 to GetArrayLength(Lines) - 1 do begin
    Line := Lines[I];
    if Copy(Line, 1, 1) = '@' then begin
      N := N + 1;
      SetArrayLength(Names, N + 1);
      SetArrayLength(Hashes, N + 1);
      SetArrayLength(Needed, N + 1);
      Separator := Pos('|', Line);
      Names[N] := Copy(Line, 2, Separator - 2);
      Hashes[N] := Copy(Line, Separator + 1, MaxInt);
      Needed[N] := False;
    end else if (Line <> '') and not Needed[N] then begin
      RelativeName := Copy(Line, 66, MaxInt);
      StringChangeEx(RelativeName, '/', '\', True);
      Target := AddBackslash(ExpandConstant('{app}')) + RelativeName;
      if not FileExists(Target) then Needed[N] := True
      else Needed[N] := CompareText(GetSHA256OfFile(Target), Copy(Line, 1, 64)) <> 0;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  I: Integer;
  Archive, Stage: String;
  ExtractAny: Boolean;
begin
  Result := '';
  try
    if not FileExists(ExpandConstant('{tmp}\dependencies.txt')) then
      ExtractTemporaryFile('dependencies.txt');
    ScanInstalledFiles;
    ExtractionPage.Clear;
    ExtractAny := False;
    for I := 0 to GetArrayLength(Names) - 1 do begin
      if NeedsPackage(I) then begin
        Archive := AddBackslash(ExpandConstant('{src}')) + Names[I];
        if not FileExists(Archive) then
          Result := Result + #13#10 + Names[I]
        else if CompareText(GetSHA256OfFile(Archive), Hashes[I]) <> 0 then
          Result := Result + #13#10 + Names[I] + ' (SHA-256 mismatch)'
        else begin
          Stage := ExpandConstant('{tmp}\component-') + IntToStr(I);
          ForceDirectories(Stage);
          ExtractionPage.Add(Archive, Stage, True);
          ExtractAny := True;
          Log('Install dependency: ' + Names[I]);
        end;
      end else Log('Reuse installed dependency: ' + Names[I]);
    end;
    if Result <> '' then begin
      Result := 'Place the following offline packages beside Setup and retry:' + Result;
      Log(Result);
      Exit;
    end;
    if ExtractAny then begin
      ExtractionPage.Show;
      try
        ExtractionPage.Extract;
      finally
        ExtractionPage.Hide;
      end;
    end;
  except
    Result := GetExceptionMessage;
  end;
end;
