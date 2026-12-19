; The book-nar installer. Built by tools/build-installer.py, which passes Version, Source (the
; assembled build\installer folder) and PipWheel (the wheel's file name in Source\pip).

#ifndef Version
  #error Build with tools/build-installer.py, which passes /DVersion
#endif
#ifndef Source
  #error Build with tools/build-installer.py, which passes /DSource
#endif
#ifndef PipWheel
  #error Build with tools/build-installer.py, which passes /DPipWheel
#endif

; python313._pth reaches the runtime in Data through a path relative to AppDir.
#define AppDir "{localappdata}\Programs\book-nar"
#define Data "{localappdata}\book-nar"
#define Settings "{localappdata}\book-nar\settings.json"

[Setup]
AppId={{0521D105-4291-4FAA-A1E5-6B45672576D2}
AppName=book-nar
AppVersion={#Version}
AppPublisher=book-nar
AppPublisherURL=https://github.com/dseelinger/book-nar
DefaultDirName={#AppDir}
DisableDirPage=yes
UsePreviousAppDir=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=book-nar-setup-{#Version}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=book-nar
UninstallDisplayIcon={app}\python.exe
CloseApplications=no

[Tasks]
Name: desktopicon; Description: "Add a book-nar shortcut to the desktop"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\booknar"
Type: filesandordirs; Name: "{app}\ffmpeg"
Type: filesandordirs; Name: "{app}\pip"
Type: filesandordirs; Name: "{app}\installer"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
Name: "{#Data}"; Flags: uninsneveruninstall

; The same shortcut that `booknar.desktop.shortcut` describes; tests/unit/test_installer.py checks it.
[Icons]
Name: "{userprograms}\book-nar"; Filename: "{app}\pythonw.exe"; Parameters: "-B -m booknar --settings ""{#Settings}"" launch"; WorkingDir: "{app}"
Name: "{userdesktop}\book-nar"; Filename: "{app}\pythonw.exe"; Parameters: "-B -m booknar --settings ""{#Settings}"" launch"; WorkingDir: "{app}"; Tasks: desktopicon

[Code]
const
  StillRunning = 3;  // booknar.inno.STILL_RUNNING

var
  BooksPage: TInputDirWizardPage;
  KeptBooks: String;

function Arg(const Value: String): String;
begin
  // A trailing backslash would escape the closing quote.
  if (Value <> '') and (Value[Length(Value)] = '\') then
    Result := '"' + Value + '\"'
  else
    Result := '"' + Value + '"';
end;

// Runs `python -B -m booknar.inno <Params>` with no window; -1 when it cannot be started.
function RunInno(const Python, Params: String): Integer;
begin
  if not FileExists(Python) then
    Result := -1
  else if not Exec(Python, '-B -m booknar.inno ' + Params, ExtractFileDir(Python), SW_HIDE,
                   ewWaitUntilTerminated, Result) then
    Result := -1;
end;

// The books folder the settings name, read with an installed Python; '' when there is none.
function CurrentBooks(const Python: String): String;
var
  Answer: String;
  Text: AnsiString;
begin
  Result := '';
  if not FileExists(ExpandConstant('{#Settings}')) then
    Exit;
  Answer := GenerateUniqueName(GetTempDir, '.txt');
  if (RunInno(Python, 'books --settings ' + Arg(ExpandConstant('{#Settings}')) + ' --out ' + Arg(Answer)) = 0)
     and LoadStringFromFile(Answer, Text) then
    Result := UTF8Decode(Text);
  DeleteFile(Answer);
end;

// Stops a running book-nar server with an installed Python. False while one is still running.
function StopServer(const Python: String): Boolean;
begin
  Result := RunInno(Python, 'stop --settings ' + Arg(ExpandConstant('{#Settings}'))) <> StillRunning;
end;

procedure InitializeWizard;
var
  Books: String;
begin
  BooksPage := CreateInputDirPage(wpSelectTasks, 'Books folder', 'Where should book-nar keep books?',
    'book-nar keeps each book you add in a folder of its own here, with its finished audio. The folder can be ' +
    'in OneDrive, so that other PCs with book-nar can play the books.' + #13#10#13#10 +
    'The work files of its narration, about 2 GB for a book the length of Moby-Dick, stay on this PC, in ' +
    ExpandConstant('{#Data}\state') + '.', False, '');
  BooksPage.Add('');
  Books := CurrentBooks(ExpandConstant('{#AppDir}\python.exe'));
  if Books = '' then
    Books := ExpandConstant('{userdocs}\book-nar\books');
  BooksPage.Values[0] := Books;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = BooksPage.ID) and (ExtractFileDrive(BooksPage.Values[0]) = '') then
  begin
    SuppressibleMsgBox('Choose a full path for the books folder, such as C:\Books.', mbError, MB_OK, IDOK);
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not StopServer(ExpandConstant('{#AppDir}\python.exe')) then
    Result := 'book-nar is still running. Click Quit on its page, wait for it to close, then run Setup again.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Params: String;
begin
  if CurStep <> ssPostInstall then
    Exit;
  Params := 'configure --settings ' + Arg(ExpandConstant('{#Settings}')) +
    ' --python ' + Arg(ExpandConstant('{app}\python.exe')) +
    ' --pip-wheel ' + Arg(ExpandConstant('{app}\pip\{#PipWheel}')) +
    ' --ffmpeg ' + Arg(ExpandConstant('{app}\ffmpeg\ffmpeg.exe')) +
    ' --books ' + Arg(BooksPage.Values[0]);
  if RunInno(ExpandConstant('{app}\python.exe'), Params) <> 0 then
    SuppressibleMsgBox('book-nar could not write ' + ExpandConstant('{#Settings}') + ' or create ' +
      BooksPage.Values[0] + '. Run Setup again, or set "books" in that file by hand.', mbError, MB_OK, IDOK);
end;

function InitializeUninstall: Boolean;
var
  Python: String;
begin
  Python := ExpandConstant('{app}\python.exe');
  KeptBooks := CurrentBooks(Python);
  Result := StopServer(Python);
  if not Result then
    SuppressibleMsgBox('book-nar is still running. Click Quit on its page, wait for it to close, then ' +
      'uninstall again.', mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Kept: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  Kept := 'Settings, the narration runtime, the models and the books'' work files: ' + ExpandConstant('{#Data}');
  if KeptBooks <> '' then
    Kept := 'Books: ' + KeptBooks + #13#10 + Kept;
  SuppressibleMsgBox('book-nar is removed. These folders were kept:' + #13#10#13#10 + Kept + #13#10#13#10 +
    'Delete them to free the space they use.', mbInformation, MB_OK, IDOK);
end;
