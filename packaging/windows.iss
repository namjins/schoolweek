#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef BuildDir
  #define BuildDir "..\dist\Schoolweek"
#endif

[Setup]
AppId=org.schoolweek.desktop
AppName=Schoolweek
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Schoolweek
DefaultGroupName=Schoolweek
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..
OutputBaseFilename=Schoolweek-Windows-Setup
SetupIconFile=..\assets\schoolweek.ico
UninstallDisplayIcon={app}\Schoolweek.exe
RestartApplications=no
WizardStyle=modern

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Schoolweek"; Filename: "{app}\Schoolweek.exe"

[Run]
Filename: "{app}\Schoolweek.exe"; Description: "Open Schoolweek"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  BackupPrefix = 'Schoolweek-backup-';
  RunningMutex = 'Local\Schoolweek.Desktop.Running';
  QuitEventName = 'Local\Schoolweek.Desktop.Quit';
  ReadWriteAccess = $C0000000;
  OpenOrCreate = 4;
  NormalFile = $80;

var
  QuitEvent: THandle;
  PersonalDataLock: THandle;
  DataPurgeCompleted: Boolean;

function CreateEvent(EventAttributes: THandle; ManualReset, InitialState: Boolean; Name: String): THandle;
  external 'CreateEventW@kernel32.dll stdcall';
function SetEvent(Event: THandle): Boolean;
  external 'SetEvent@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function CreateFile(FileName: String; Access, ShareMode: Cardinal; Security: THandle;
  Creation, Attributes: Cardinal; TemplateFile: THandle): THandle;
  external 'CreateFileW@kernel32.dll stdcall';

function DataLockPath: String;
begin
  Result := ExpandConstant('{localappdata}\.Schoolweek.lock');
end;

procedure StopUninstall(const Reason: String);
begin
  Log(Reason);
  if not UninstallSilent then
    MsgBox(Reason, mbError, MB_OK);
  Abort;
end;

procedure QuitBeforeUninstall;
var
  Attempt: Integer;
begin
  QuitEvent := CreateEvent(0, True, True, QuitEventName);
  if (QuitEvent = 0) or (not SetEvent(QuitEvent)) then
    RaiseException('Could not ask Schoolweek to quit. Uninstall stopped before removing any files.');
  for Attempt := 1 to 100 do begin
    if not CheckForMutexes(RunningMutex) then
      Exit;
    Sleep(100);
  end;
  RaiseException('Schoolweek did not quit. Close it from its window or tray icon, then retry uninstall.');
end;

procedure DeinitializeUninstall;
begin
  if PersonalDataLock <> 0 then begin
    CloseHandle(PersonalDataLock);
    if DataPurgeCompleted then
      DeleteFile(DataLockPath);
  end;
  if QuitEvent <> 0 then
    CloseHandle(QuitEvent);
end;

function IsResetBackup(const Name: String): Boolean;
var
  Suffix: String;
  I: Integer;
begin
  Suffix := Copy(Name, Length(BackupPrefix) + 1, Length(Name));
  Result := False;
  if Length(Suffix) <> 12 then
    Exit;
  for I := 1 to Length(Suffix) do
    if Pos(Suffix[I], '0123456789abcdef') = 0 then
      Exit;
  Result := True;
end;

function RemovePersonalData: Boolean;
var
  Parent: String;
  Item: TFindRec;
begin
  Parent := ExpandConstant('{localappdata}\');
  Result := True;
  if DirExists(Parent + 'Schoolweek') then
    Result := DelTree(Parent + 'Schoolweek', True, True, True);
  if FindFirst(Parent + BackupPrefix + '*', Item) then
    try
      repeat
        if ((Item.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and IsResetBackup(Item.Name) then
          if not DelTree(Parent + Item.Name, True, True, True) then
            Result := False;
      until not FindNext(Item);
    finally
      FindClose(Item);
    end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
  DeleteData: Boolean;
begin
  if CurUninstallStep = usAppMutexCheck then
    QuitBeforeUninstall;
  if CurUninstallStep <> usUninstall then
    Exit;
  DeleteData := False;
  if not UninstallSilent then
    DeleteData := MsgBox('Also permanently delete this user''s saved Canvas setup, cached assignments, and reset backups?',
                         mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if DeleteData then begin
    { The Python launcher keeps this file open while it uses the data. }
    PersonalDataLock := CreateFile(DataLockPath, ReadWriteAccess, 0, 0, OpenOrCreate, NormalFile, 0);
    if PersonalDataLock = THandle(-1) then begin
      PersonalDataLock := 0;
      StopUninstall('Could not lock the saved Schoolweek data. Quit any other copy, including the terminal launcher, and retry uninstall.');
    end;
    if not RemovePersonalData then
      StopUninstall('Some Schoolweek data could not be removed. The uninstaller is still available so you can retry.');
    DataPurgeCompleted := True;
  end;
  if RegQueryStringValue(HKCU, RunKey, 'Schoolweek', Command) and
     (DeleteData or (CompareText(Command, '"' + ExpandConstant('{app}\Schoolweek.exe') + '" --tray') = 0)) then
    RegDeleteValue(HKCU, RunKey, 'Schoolweek');
end;
