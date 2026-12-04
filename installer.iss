; Rose Installer Script for Inno Setup
; This creates a proper Windows installer that registers the app

#define MyAppName "aarose"
#define MyAppVersion "1.7.2"
#define MyAppVersionInfo "1.7.2.0"
#define MyAppPublisher "aameow"
#define MyAppURL "https://github.com/nekox41/aarose"
#define MyAppExeName "aarose.exe"
#define MyAppDescription "Effortless skin changer for League of Legends"
; Must match config.SINGLE_INSTANCE_MUTEX_NAME (used by the app to enforce single-instance)
#define MyAppMutex "Local\aaroseSingleInstance"

[Setup]
; NOTE: The value of AppId uniquely identifies this application.
; Do not use the same AppId value in installers for other applications.
AppId={{16F70ECB-3B1C-4EA6-A42B-2E16255F78F3}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=installer
OutputBaseFilename=rose-setup
SetupIconFile=assets\icon.ico
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
VersionInfoVersion={#MyAppVersionInfo}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppDescription}
VersionInfoProductName={#MyAppName}
; Prevent install/uninstall while Rose is running (mutex is created by the running app)
AppMutex={#MyAppMutex}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "quicklaunchicon"; Description: "{cm:CreateQuickLaunchIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked; OnlyBelowVersion: 6.1; Check: not IsAdminInstallMode

[Files]
; Main application files
Source: "dist\aarose\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\icon.ico"; DestDir: "{app}"; Flags: ignoreversion
; NOTE: Don't use "Flags: ignoreversion" on any shared system files

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; IconFilename: "{app}\icon.ico"
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: quicklaunchicon; IconFilename: "{app}\icon.ico"

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: "--prefetch-chroma-art"; Flags: nowait runhidden
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}} (as Administrator)"; Flags: nowait postinstall skipifsilent shellexec; Verb: runas

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN aarose /F"; Flags: runhidden

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\injection\overlay"
Type: filesandordirs; Name: "{app}\injection\mods"
; %LOCALAPPDATA%\aarose is not listed here: whether it survives is a checkbox on
; the uninstaller page, see _KeepUserData() in [Code] ([UninstallDelete] checks
; run at install time, not when the user answers)

[Code]
#include "installer/upgrade_cleanup.iss"
var
  { The uninstaller's keep-data checkbox. Left nil in silent mode. }
  KeepUserDataBox: TNewCheckBox;
  UpgradePrepared: Boolean;
  PreviousSkinCache: String;
  PreviousCardCache: String;

function _UserDataFolder(): String;
begin
  { Rose stores user data in %LOCALAPPDATA%\aarose }
  Result := ExpandConstant('{localappdata}\aarose');
end;

function _KeepUserData(): Boolean;
begin
  { No page means a silent uninstall, which removes Rose completely as it
    always did: only a user who ticks the box keeps their data. }
  Result := (KeepUserDataBox <> nil) and KeepUserDataBox.Checked;
end;

{ Inno Setup cannot add wizard pages to the uninstaller, so the only way to
  offer a checkbox is to borrow the progress form's notebook for one step. }
procedure InitializeUninstallProgressForm();
var
  Page: TNewNotebookPage;
  IntroText: TNewStaticText;
  UninstallButton: TNewButton;
  SavedPageName, SavedPageDescription: String;
  SavedCancelEnabled: Boolean;
  SavedCancelModalResult: Integer;
  SavedCancelLeft: Integer;
  Top0, Left0, Width0: Integer;
begin
  if UninstallSilent then
    Exit;

  Top0 := UninstallProgressForm.StatusLabel.Top;
  Left0 := UninstallProgressForm.StatusLabel.Left;
  Width0 := UninstallProgressForm.StatusLabel.Width;

  SavedPageName := UninstallProgressForm.PageNameLabel.Caption;
  SavedPageDescription := UninstallProgressForm.PageDescriptionLabel.Caption;
  SavedCancelEnabled := UninstallProgressForm.CancelButton.Enabled;
  SavedCancelModalResult := UninstallProgressForm.CancelButton.ModalResult;

  Page := TNewNotebookPage.Create(UninstallProgressForm);
  Page.Notebook := UninstallProgressForm.InnerNotebook;
  Page.Parent := UninstallProgressForm.InnerNotebook;
  Page.Align := alClient;
  UninstallProgressForm.InnerNotebook.ActivePage := Page;

  IntroText := TNewStaticText.Create(UninstallProgressForm);
  IntroText.Parent := Page;
  IntroText.Left := Left0;
  IntroText.Top := Top0;
  IntroText.Width := Width0;
  IntroText.Height := ScaleY(36);
  IntroText.AutoSize := False;
  IntroText.ShowAccelChar := False;
  IntroText.Caption := 'Your settings, skin history and downloaded skins are kept unless you untick this.';

  KeepUserDataBox := TNewCheckBox.Create(UninstallProgressForm);
  KeepUserDataBox.Parent := Page;
  KeepUserDataBox.Left := Left0;
  KeepUserDataBox.Top := Top0 + ScaleY(48);
  KeepUserDataBox.Width := Width0;
  KeepUserDataBox.Caption := 'Keep my data in ' + _UserDataFolder();
  KeepUserDataBox.Checked := True;

  { The uninstaller form only has a Cancel button, on the right. Take its spot
    for the button that continues and shift Cancel to the left of it. }
  UninstallButton := TNewButton.Create(UninstallProgressForm);
  UninstallButton.Parent := UninstallProgressForm;
  UninstallButton.Width := UninstallProgressForm.CancelButton.Width;
  UninstallButton.Height := UninstallProgressForm.CancelButton.Height;
  UninstallButton.Left := UninstallProgressForm.CancelButton.Left;
  UninstallButton.Top := UninstallProgressForm.CancelButton.Top;
  UninstallButton.Caption := 'Uninstall';
  UninstallButton.ModalResult := mrOK;
  UninstallButton.TabOrder := UninstallProgressForm.CancelButton.TabOrder;

  SavedCancelLeft := UninstallProgressForm.CancelButton.Left;
  UninstallProgressForm.CancelButton.Left :=
    SavedCancelLeft - UninstallButton.Width - ScaleX(10);
  UninstallProgressForm.CancelButton.TabOrder := UninstallButton.TabOrder + 1;

  UninstallProgressForm.PageNameLabel.Caption := 'Uninstall {#MyAppName}';
  UninstallProgressForm.PageDescriptionLabel.Caption :=
    'Tick the data you want to keep, then continue.';
  UninstallProgressForm.CancelButton.Enabled := True;
  UninstallProgressForm.CancelButton.ModalResult := mrCancel;

  if UninstallProgressForm.ShowModal = mrCancel then
    Abort;

  { Put the standard page back for the rest of the run. }
  UninstallButton.Visible := False;
  UninstallProgressForm.PageNameLabel.Caption := SavedPageName;
  UninstallProgressForm.PageDescriptionLabel.Caption := SavedPageDescription;
  UninstallProgressForm.CancelButton.Enabled := SavedCancelEnabled;
  UninstallProgressForm.CancelButton.ModalResult := SavedCancelModalResult;
  UninstallProgressForm.CancelButton.Left := SavedCancelLeft;
end;

function _IsLeagueRunning(): Boolean;
var
  WbemLocator, WMIService, Processes: Variant;
begin
  Result := False;
  try
    WbemLocator := CreateOleObject('WbemScripting.SWbemLocator');
    WMIService := WbemLocator.ConnectServer('localhost', 'root\CIMV2');
    Processes := WMIService.ExecQuery(
      'SELECT Name FROM Win32_Process WHERE ' +
      'Name="LeagueClient.exe" OR ' +
      'Name="LeagueClientUx.exe" OR ' +
      'Name="LeagueClientUxRender.exe" OR ' +
      'Name="League of Legends.exe"'
    );
    Result := (Processes.Count > 0);
  except
    { If WMI fails, don't block the uninstall }
    Result := False;
  end;
end;

function InitializeUninstall(): Boolean;
var
  RoseRunning: Boolean;
  LeagueRunning: Boolean;
begin
  RoseRunning := CheckForMutexes('{#MyAppMutex}');
  LeagueRunning := _IsLeagueRunning();

  if RoseRunning and LeagueRunning then
  begin
    MsgBox(
      '{#MyAppName} and League of Legends are both currently running.'#13#10 +
      'Please close both applications and try uninstalling again.',
      mbCriticalError,
      MB_OK
    );
    Result := False;
    exit;
  end;

  if RoseRunning then
  begin
    MsgBox(
      '{#MyAppName} is currently running.'#13#10 +
      'Please close it completely (including the tray) and try uninstalling again.',
      mbCriticalError,
      MB_OK
    );
    Result := False;
    exit;
  end;

  if LeagueRunning then
  begin
    MsgBox(
      'League of Legends is currently running.'#13#10 +
      'Please close League of Legends and try uninstalling again.',
      mbCriticalError,
      MB_OK
    );
    Result := False;
    exit;
  end;

  Result := True;
end;

function _ContainsTextLower(const Haystack: string; const NeedleLower: string): Boolean;
begin
  Result := Pos(NeedleLower, LowerCase(Haystack)) > 0;
end;

procedure _DeleteStartupValuesIfMatch(const RootKey: Integer; const SubKey: string);
var
  Names: TArrayOfString;
  I: Integer;
  Val: string;
  ValLower: string;
begin
  if not RegGetValueNames(RootKey, SubKey, Names) then
    exit;

  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    if RegQueryStringValue(RootKey, SubKey, Names[I], Val) then
    begin
      ValLower := LowerCase(Val);

      { Remove legacy/broken startup entries that invoke rundll32 on Pengu Loader core.dll.
        This is what produces the RunDLL "module not found" dialog after uninstall. }
      if _ContainsTextLower(ValLower, Lowercase(ExpandConstant('{app}\_internal\Pengu Loader\core.dll'))) then
      begin
        RegDeleteValue(RootKey, SubKey, Names[I]);
      end;
    end;
  end;
end;

const
  RunKey      = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunOnceKey  = 'Software\Microsoft\Windows\CurrentVersion\RunOnce';
  RunKey6432  = 'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run';
  RunOnce6432 = 'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\RunOnce';

procedure _CleanupStartupRegistry();
begin
  { 64-bit and user/machine startup keys }
  _DeleteStartupValuesIfMatch(HKCU, RunKey);
  _DeleteStartupValuesIfMatch(HKLM, RunKey);
  _DeleteStartupValuesIfMatch(HKCU, RunOnceKey);
  _DeleteStartupValuesIfMatch(HKLM, RunOnceKey);

  { 32-bit view keys (defensive) }
  _DeleteStartupValuesIfMatch(HKCU, RunKey6432);
  _DeleteStartupValuesIfMatch(HKLM, RunKey6432);
  _DeleteStartupValuesIfMatch(HKCU, RunOnce6432);
  _DeleteStartupValuesIfMatch(HKLM, RunOnce6432);
end;

const
  IfeoKey = 'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\LeagueClientUx.exe';

{ Pengu hooks the client with an IFEO debugger: rundll32 "<dir>\core.dll", #6000.
  If that core.dll is gone (Rose uninstalled or moved), Windows shows a RunDLL
  "module not found" error on every League start, so remove the dead entry.
  A working Pengu install elsewhere keeps its key. }
procedure _RemoveAarosePenguIfeo();
var
  Debugger: string;
  StartPos: Integer;
  Rest: string;
  EndPos: Integer;
  DllPath: string;
begin
  if not RegQueryStringValue(HKLM, IfeoKey, 'Debugger', Debugger) then
    exit;
  if not _ContainsTextLower(Debugger, 'core.dll') then
    exit;

  DllPath := '';
  StartPos := Pos('"', Debugger);
  if StartPos > 0 then
  begin
    Rest := Copy(Debugger, StartPos + 1, Length(Debugger));
    EndPos := Pos('"', Rest);
    if EndPos > 0 then
      DllPath := Copy(Rest, 1, EndPos - 1);
  end;

  if (CompareText(DllPath, ExpandConstant('{app}\_internal\Pengu Loader\core.dll')) = 0) or
     (CompareText(DllPath, ExpandConstant('{localappdata}\aarose\Pengu Loader\core.dll')) = 0) then
    RegDeleteValue(HKLM, IfeoKey, 'Debugger');
end;

const
  LegacyUninstallKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppName}';

procedure _CleanupLegacyUninstallEntry();
var
  InstallLocation: string;
  DisplayName: string;
  Publisher: string;
begin
  { Inno owns the AppId-based Apps entry. Remove only our duplicate from older
    installers, and only when it belongs to this installation. }
  if RegQueryStringValue(HKLM, LegacyUninstallKey, 'InstallLocation', InstallLocation) and
     RegQueryStringValue(HKLM, LegacyUninstallKey, 'DisplayName', DisplayName) and
     RegQueryStringValue(HKLM, LegacyUninstallKey, 'Publisher', Publisher) and
     (CompareText(AddBackslash(InstallLocation), AddBackslash(ExpandConstant('{app}'))) = 0) and
     (DisplayName = '{#MyAppName}') and (Publisher = '{#MyAppPublisher}') then
  begin
    RegDeleteKeyIncludingSubkeys(HKLM, LegacyUninstallKey);
  end;
end;

procedure _DeleteLocalAppDataRose();
begin
  { Ensure user data is removed before running external cleanup }
  if not _DeleteOwnedTree(_UserDataFolder()) then
    RaiseException('无法清理旧版用户数据，请关闭 aarose 后重试。');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    _CleanupStartupRegistry();
    _CleanupLegacyUninstallEntry();
  end;

  if CurUninstallStep = usPostUninstall then
  begin
    if not _KeepUserData then
      _DeleteLocalAppDataRose();
    { Inno removes installed files; a shared/custom install root may also
      contain unrelated files. Remove the root only when it is empty. }
    RemoveDir(ExpandConstant('{app}'));
    _RemoveAarosePenguIfeo();
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    _CleanupLegacyUninstallEntry();
  end;
end;

{ Reset upgrades run before file extraction, after the user starts installation. }
procedure _CapturePreviousCaches();
var
  IniPath: String;
begin
  IniPath := AddBackslash(_UserDataFolder()) + 'config.ini';
  if not FileExists(IniPath) then IniPath := ExpandConstant('{localappdata}\aarose-upgrade-reset.ini');
  PreviousSkinCache := Trim(GetIniString('Downloads', 'skin_directory', '', IniPath));
  PreviousCardCache := Trim(GetIniString('Downloads', 'card_directory', '', IniPath));
end;

function _CachePathsSafe(): Boolean;
begin
  Result := _SafeDirectory(_UserDataFolder());
  if not Result then Exit;
  if PreviousSkinCache <> '' then
  begin
    Result := _SafeDirectory(PreviousSkinCache);
    if Result and DirExists(PreviousSkinCache) then
      Result := FileExists(AddBackslash(PreviousSkinCache) + '.aarose-skin-library') and
        _ValidateTree(PreviousSkinCache);
    if not Result then Exit;
  end;
  { The runtime only stores separate card caches under a marked skin library. }
  if (PreviousCardCache <> '') and DirExists(PreviousCardCache) then
    Result := (CompareText(ExtractFileName(_Canonical(PreviousCardCache)), '.chroma_art') = 0) and
      _SafeDirectory(PreviousCardCache) and
      ((CompareText(_Canonical(PreviousCardCache), _Canonical(_UserDataFolder() + '\skins\.chroma_art')) = 0) or
       (FileExists(AddBackslash(ExtractFileDir(_Canonical(PreviousCardCache))) + '.aarose-skin-library'))) and
      _ValidateTree(PreviousCardCache);
end;

function _UninstallPrevious(const RootKey: Integer): Boolean;
var
  Key, Command, Location, DisplayName, Uninstaller: String;
  Code: Integer;
begin
  Result := True;
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{16F70ECB-3B1C-4EA6-A42B-2E16255F78F3}_is1';
  if not RegQueryStringValue(RootKey, Key, 'UninstallString', Command) then Exit;
  if not RegQueryStringValue(RootKey, Key, 'DisplayName', DisplayName) or
     (Pos('aarose', Lowercase(DisplayName)) = 0) then
  begin Result := False; Exit; end;
  if not RegQueryStringValue(RootKey, Key, 'InstallLocation', Location) then
  begin Result := False; Exit; end;
  Uninstaller := RemoveQuotes(Trim(Command));
  if not _SafeDirectory(Location) or
     (CompareText(_Canonical(ExtractFileDir(Uninstaller)), _Canonical(Location)) <> 0) or
     (Pos('unins', Lowercase(ExtractFileName(Uninstaller))) <> 1) or
     (CompareText(ExtractFileExt(Uninstaller), '.exe') <> 0) or
     not FileExists(Uninstaller) then
  begin Result := False; Exit; end;
  if not _UnlinkOwnedReferences(AddBackslash(Location) + '_internal') or
     not _UnlinkOwnedReferences(AddBackslash(Location) + 'injection\mods') or
     not _UnlinkOwnedReferences(AddBackslash(Location) + 'injection\overlay') then
  begin Result := False; Exit; end;
  Log('Uninstalling previous aarose: ' + Uninstaller);
  Result := Exec(Uninstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART',
    Location, SW_HIDE, ewWaitUntilTerminated, Code);
  if Result then Result := (Code = 0) and not RegKeyExists(RootKey, Key);
end;

function _AaroseProcessesRunning(): Boolean;
var
  Locator, Service, Processes: Variant;
begin
  Result := True; { Fail closed: a download worker must never race cleanup. }
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('localhost', 'root\CIMV2');
    Processes := Service.ExecQuery('SELECT Name FROM Win32_Process WHERE Name="aarose.exe"');
    Result := Processes.Count > 0;
  except
    Log('Cannot inspect aarose processes; refusing destructive upgrade.');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if UpgradePrepared then Exit;
  if CheckForMutexes('{#MyAppMutex}') or _AaroseProcessesRunning() or _IsLeagueRunning() then
  begin
    Result := '请先退出 aarose（包括托盘和后台卡面下载）及英雄联盟，再重新安装。';
    Exit;
  end;
  if not _SafeDirectory(ExpandConstant('{app}')) or
     not _SafeDirectory(ExpandConstant('{localappdata}')) or
     ((_WinGetFileAttributes(ExpandConstant('{localappdata}\aarose-upgrade-reset.ini')) <> -1) and
      ((_WinGetFileAttributes(ExpandConstant('{localappdata}\aarose-upgrade-reset.ini')) and $400) <> 0)) then
  begin Result := '安装或清理记录路径包含链接，已停止安装。'; Exit; end;
  _CapturePreviousCaches();
  if not _CachePathsSafe() then
  begin Result := '旧版缓存路径不安全或含有目录链接，已停止安装，未清理数据。'; Exit; end;
  { Persist outside the old data root so cleanup remains retryable after uninstall. }
  if not SetIniString('Downloads', 'skin_directory', PreviousSkinCache, ExpandConstant('{localappdata}\aarose-upgrade-reset.ini')) or
     not SetIniString('Downloads', 'card_directory', PreviousCardCache, ExpandConstant('{localappdata}\aarose-upgrade-reset.ini')) then
  begin Result := '无法保存升级清理记录，已停止安装。'; Exit; end;
  if not _UnlinkOwnedReferences(_UserDataFolder()) then
  begin Result := '旧版用户数据中的链接无法移除，已停止安装。'; Exit; end;
  if not _UninstallPrevious(HKLM64) or not _UninstallPrevious(HKLM32) or
     not _UninstallPrevious(HKCU64) or not _UninstallPrevious(HKCU32) then
  begin Result := '旧版本卸载未完成，已停止安装。请检查旧版卸载程序后重试。'; Exit; end;
  { Delete card cache before the library marker is removed. }
  if (PreviousCardCache <> '') and DirExists(PreviousCardCache) then
    if not _DeleteOwnedTree(PreviousCardCache) then
    begin Result := '旧版卡面缓存清理失败，已停止安装。'; Exit; end;
  if not _CleanExternalSkinCache(PreviousSkinCache) then
  begin Result := '旧版皮肤缓存清理失败，已停止安装。'; Exit; end;
  if not _DeleteOwnedTree(_UserDataFolder()) then
  begin Result := '旧版配置或缓存仍被占用，已停止安装。'; Exit; end;
  { Never allow a portable config in the installation root to resurrect settings. }
  if FileExists(ExpandConstant('{app}\config.ini')) then
    if not DeleteFile(ExpandConstant('{app}\config.ini')) then
    begin Result := '旧版安装目录配置清理失败，已停止安装。'; Exit; end;
  if not DeleteFile(ExpandConstant('{localappdata}\aarose-upgrade-reset.ini')) then
  begin Result := '升级清理记录仍被占用，已停止安装。'; Exit; end;
  if PreviousSkinCache <> '' then
  begin
    DeleteFile(AddBackslash(PreviousSkinCache) + '.aarose-skin-library');
    RemoveDir(PreviousSkinCache);
  end;
  UpgradePrepared := True;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo,
  MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + MemoGroupInfo + NewLine + MemoTasksInfo + NewLine + NewLine +
    '本次安装会卸载旧版 aarose，并清除旧配置、皮肤及臻彩卡面缓存（包括已迁移的缓存）。';
end;
