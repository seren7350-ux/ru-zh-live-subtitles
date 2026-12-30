#ifndef PackageDir
  #error Use build_offline.py to generate the package definitions
#endif
#ifndef AppVersion
  #error AppVersion is required
#endif
[Setup]
AppId={{8773A11B-6B74-42AF-85AF-CAD43EB946CF}
AppMutex=Local\RuZhLiveSubtitles.Running
AppName=Russian–Chinese Live Subtitles
#ifdef NativeVersion
AppVerName={cm:ProductTitle} {#AppVersion}
#else
AppVerName={cm:ProductTitle} {#AppVersion} (Python)
#endif
AppVersion={#AppVersion}
#ifdef NativeVersion
VersionInfoVersion={#NativeVersion}
VersionInfoDescription=Russian–Chinese Live Subtitles Setup
OutputBaseFilename=RuZhSubtitles-{#AppVersion}-Setup-x64
#else
VersionInfoVersion={#AppVersion}.0
VersionInfoDescription=Russian–Chinese Live Subtitles (Python) Setup
OutputBaseFilename=RuZhSubtitles-{#AppVersion}-Python-Setup-x64
#endif
VersionInfoProductName=Russian–Chinese Live Subtitles
SetupIconFile={#PackageDir}\subtitles.ico
WizardStyle=modern dynamic
ShowLanguageDialog=auto
AppPublisher=seren7350-ux
DefaultDirName={localappdata}\Programs\RuZhLiveSubtitles
DefaultGroupName=Russian–Chinese Live Subtitles
PrivilegesRequired=lowest
SetupArchitecture=x64
MinVersion=10.0
ArchiveExtraction=full
Compression=lzma2/fast
SolidCompression=no
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\ru-zh-subtitles.exe
Uninstallable=not ValidationInstall
SetupLogging=yes
[Languages]
Name: en; MessagesFile: "compiler:Default.isl"
Name: zh; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: ru; MessagesFile: "compiler:Languages\Russian.isl"
[Messages]
en.DiskSpaceMBLabel=Full install: {#InstallMiB} MiB plus {#StageMiB} MiB of temporary space.
zh.DiskSpaceMBLabel=完整安装约需 {#InstallMiB} MiB，解压另需 {#StageMiB} MiB 临时空间。
ru.DiskSpaceMBLabel=Для установки нужно {#InstallMiB} МиБ и ещё {#StageMiB} МиБ для распаковки.
en.DiskSpaceGBLabel=Full install: {#InstallMiB} MiB plus {#StageMiB} MiB of temporary space.
zh.DiskSpaceGBLabel=完整安装约需 {#InstallMiB} MiB，解压另需 {#StageMiB} MiB 临时空间。
ru.DiskSpaceGBLabel=Для установки нужно {#InstallMiB} МиБ и ещё {#StageMiB} МиБ для распаковки.
[CustomMessages]
en.ProductTitle=Russian–Chinese Live Subtitles
zh.ProductTitle=俄中实时字幕
ru.ProductTitle=Субтитры с русского на китайский
en.InstallComponents=Installing offline components
zh.InstallComponents=正在安装离线组件
ru.InstallComponents=Установка автономных компонентов
en.ExtractComponents=Unpacking the speech recognition and translation files.
zh.ExtractComponents=正在解压语音识别和翻译所需的文件。
ru.ExtractComponents=Распаковка файлов для распознавания и перевода речи.
en.ChecksumError=Could not read the list of component checksums.
zh.ChecksumError=无法读取组件校验清单。
ru.ChecksumError=Не удалось прочитать список контрольных сумм.
en.ReplaceFile= (SHA-256 mismatch)
zh.ReplaceFile=（SHA-256 校验失败）
ru.ReplaceFile= (ошибка проверки SHA-256)
en.PlacePackages=Place these files next to the installer and try again.
zh.PlacePackages=请将以下文件放在安装程序所在的文件夹中，然后重试。
ru.PlacePackages=Поместите эти файлы рядом с установщиком и повторите попытку.
en.NeedSpace=Free at least %1 MiB on drive %2 to continue.
zh.NeedSpace=请确保 %2 至少有 %1 MiB 可用空间，然后重试。
ru.NeedSpace=Для продолжения на диске %2 должно быть свободно не менее %1 МиБ.
en.SpaceUnknown=Could not check free disk space on %1.
zh.SpaceUnknown=无法检查 %1 的可用空间。
ru.SpaceUnknown=Не удалось проверить свободное место на диске %1.
#ifndef NativeVersion
[InstallDelete]
Type: files; Name: "{app}\ru-zh-subtitles-console.exe"
Type: files; Name: "{group}\Model setup instructions.lnk"; Check: not ValidationInstall
#endif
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
  Unpacked: array of Int64;
  ExtractionPage: TExtractionWizardPage;

function ValidationInstall: Boolean;
begin
  Result := ExpandConstant('{param:VALIDATION|0}') = '1';
end;

procedure InitializeWizard;
begin
  ExtractionPage := CreateExtractionPage(CustomMessage('InstallComponents'),
    CustomMessage('ExtractComponents'), nil);
  ExtractionPage.ShowArchiveInsteadOfFile := True;
end;

function NeedsPackage(Index: Integer): Boolean;
begin
  Result := False;
  if Index < GetArrayLength(Needed) then Result := Needed[Index];
end;

function FileMatches(const Path, Expected: String): Boolean;
begin
  Result := False;
  if not FileExists(Path) then Exit;
  try
    Result := CompareText(GetSHA256OfFile(Path), Expected) = 0;
  except
    Log('Cannot verify ' + Path + ': ' + GetExceptionMessage);
  end;
end;

procedure ScanInstalledFiles;
var
  Lines: TArrayOfString;
  I, N, Separator: Integer;
  Line, RelativeName, Target: String;
begin
  { Adapted from the 0.4.2 InstalledRuntimeMatches file-by-file SHA-256 check. }
  if not LoadStringsFromFile(ExpandConstant('{tmp}\dependencies.txt'), Lines) then
    RaiseException(CustomMessage('ChecksumError'));
  N := -1;
  SetArrayLength(Needed, 0);
  SetArrayLength(Names, 0);
  for I := 0 to GetArrayLength(Lines) - 1 do begin
    Line := Lines[I];
    if Copy(Line, 1, 1) = '@' then begin
      N := N + 1;
      SetArrayLength(Names, N + 1);
      SetArrayLength(Hashes, N + 1);
      SetArrayLength(Needed, N + 1);
      SetArrayLength(Unpacked, N + 1);
      Separator := Pos('|', Line);
      if (Separator < 3) or (Copy(Line, Separator + 65, 1) <> '|') then
        RaiseException(CustomMessage('ChecksumError'));
      Names[N] := Copy(Line, 2, Separator - 2);
      Hashes[N] := Copy(Line, Separator + 1, 64);
      Unpacked[N] := StrToInt64(Copy(Line, Separator + 66, MaxInt));
      Needed[N] := False;
    end else if Line <> '' then begin
      if (N < 0) or (Copy(Line, 65, 1) <> '|') then
        RaiseException(CustomMessage('ChecksumError'));
      if Needed[N] then Continue;
      RelativeName := Copy(Line, 66, MaxInt);
      StringChangeEx(RelativeName, '/', '\', True);
      Target := AddBackslash(ExpandConstant('{app}')) + RelativeName;
      Needed[N] := not FileMatches(Target, Copy(Line, 1, 64));
    end;
  end;
  if N < 0 then RaiseException(CustomMessage('ChecksumError'));
end;

function CheckSpace(const Path: String; Required: Int64): String;
var
  FreeBytes, TotalBytes: Int64;
  Probe, Drive: String;
begin
  Result := '';
  if Required = 0 then Exit;
  Drive := ExtractFileDrive(Path);
  Probe := Path;
  while not DirExists(Probe) do begin
    if ExtractFileDir(Probe) = Probe then Break;
    Probe := ExtractFileDir(Probe);
  end;
  if not GetSpaceOnDisk64(Probe, FreeBytes, TotalBytes) then
    Result := FmtMessage(CustomMessage('SpaceUnknown'), [Drive])
  else if FreeBytes < Required then
    Result := FmtMessage(CustomMessage('NeedSpace'), [IntToStr((Required + 1048575) div 1048576), Drive]);
  Log('Required bytes on ' + Drive + ': ' + IntToStr(Required) + ', free: ' + IntToStr(FreeBytes));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  I: Integer;
  Archive, Stage, AppDir, TempDir: String;
  StageBytes, InstallBytes: Int64;
begin
  Result := '';
  try
    if not FileExists(ExpandConstant('{tmp}\dependencies.txt')) then
      ExtractTemporaryFile('dependencies.txt');
    ScanInstalledFiles;
    ExtractionPage.Clear;
    StageBytes := 0;
    for I := 0 to GetArrayLength(Names) - 1 do begin
      if NeedsPackage(I) then begin
        Archive := AddBackslash(ExpandConstant('{src}')) + Names[I];
        if not FileExists(Archive) then
          Result := Result + #13#10 + Names[I]
        else if not FileMatches(Archive, Hashes[I]) then
          Result := Result + #13#10 + Names[I] + CustomMessage('ReplaceFile')
        else begin
          Stage := ExpandConstant('{tmp}\component-') + IntToStr(I);
          ForceDirectories(Stage);
          ExtractionPage.Add(Archive, Stage, True);
          StageBytes := StageBytes + Unpacked[I];
          Log('Install dependency: ' + Names[I]);
        end;
      end else Log('Reuse installed dependency: ' + Names[I]);
    end;
    if Result <> '' then begin
      Result := CustomMessage('PlacePackages') + #13#10 + Result;
      Log(Result);
      Exit;
    end;
    AppDir := ExpandConstant('{app}');
    TempDir := ExpandConstant('{tmp}');
    InstallBytes := StageBytes + {#AppBytes};
    if CompareText(ExtractFileDrive(AppDir), ExtractFileDrive(TempDir)) = 0 then
      Result := CheckSpace(AppDir, InstallBytes + StageBytes)
    else begin
      Result := CheckSpace(TempDir, StageBytes);
      if Result = '' then Result := CheckSpace(AppDir, InstallBytes);
    end;
    if Result <> '' then Exit;
    if StageBytes > 0 then begin
      ExtractionPage.Show;
      try
        ExtractionPage.Extract;
      finally
        ExtractionPage.Hide;
      end;
      Result := CheckSpace(AppDir, InstallBytes);
    end;
  except
    Result := GetExceptionMessage;
  end;
end;
