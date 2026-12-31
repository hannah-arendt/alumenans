#define AppName "ALumenans"
#define AppVersion "0.1.0"
#define AppPublisher "ALumenans"
#define AppExeName "pythonw.exe"

[Setup]
AppId={{4DE7CB5A-838A-4F8F-BD7D-060767FFAFA9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/hannah-arendt/alumenans
AppSupportURL=https://github.com/hannah-arendt/alumenans
AppCopyright=Copyright (C) 2026 ALumenans
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=output
OutputBaseFilename=ALumenans-Setup-{#AppVersion}
SetupIconFile=..\..\src\alumenans\resources\ALumenans_logo.ico
UninstallDisplayIcon={app}\ALumenans_logo.ico
UninstallDisplayName={#AppName}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription=Установка {#AppName}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
; Solid LZMA2 is single-threaded by default: ~34,000 files took over six
; minutes on a 4-core CI runner. Blocks compressed in parallel cost a
; little size. Each thread needs ~700 MB at ultra64, more than the 32-bit
; compiler can address, so compression runs in a separate process
; (islzma64.exe on 64-bit Windows) that has no such limit.
LZMANumBlockThreads=4
LZMAUseSeparateProcess=yes
WizardStyle=modern
WizardSizePercent=110
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes

; The installer's language also becomes the program's interface language
; (see [Code]); the person can change it later in the program itself.
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
; Offered only where an earlier version left these models (see [Code]).
Name: "oldmodels"; Description: "{cm:DeleteOldModels}"; GroupDescription: "{cm:EarlierVersion}"; Check: HasOldModels

[CustomMessages]
english.EarlierVersion=Earlier version:
english.DeleteOldModels=Delete the models of the earlier version that this version does not use (about 2 GB)
russian.EarlierVersion=Предыдущая версия:
russian.DeleteOldModels=Удалить модели предыдущей версии, которые этой версии не нужны (около 2 ГБ)

[Files]
; *.dist-info\licenses\* keeps each wheel's own source tree, which can go
; deep enough to pass Windows' 260-character path limit under
; {localappdata}\Programs, where the installer cannot write. The same texts
; ship flattened in {app}\licenses (third_party_licenses.py collects them
; before compiling).
Source: "python-runtime\*"; DestDir: "{app}\runtime"; Excludes: "Doc\*;Lib\test\*;tcl\tk8.6\demos\*;*.dist-info\licenses\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\src\alumenans\*"; DestDir: "{app}\alumenans"; Excludes: "__pycache__,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\src\alumenans\resources\ALumenans_logo.ico"; DestDir: "{app}"; Flags: ignoreversion
; Licenses: the program's own (GPLv3), the notices, and the full texts of
; every bundled component, collected by build-installer.ps1.
Source: "..\..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; DestName: "THIRD-PARTY-NOTICES.txt"; Flags: ignoreversion
Source: "output\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs

; Before 0.3.0 the modules lived directly in {app}. When upgrading over an
; old version they would stay next to the package as dead weight.
[InstallDelete]
Type: files; Name: "{app}\*.py"
Type: files; Name: "{app}\anonymizer.html"
Type: files; Name: "{app}\slovar-imen-i-organizacij.txt"
Type: files; Name: "{app}\requirements-transcriber.txt"
Type: files; Name: "{app}\python-setup.html"
Type: files; Name: "{app}\ALumenans_logo.png"
Type: filesandordirs; Name: "{app}\__pycache__"
; That version also wrote four small files of its own to {app}.
Type: files; Name: "{app}\.установлено"
Type: files; Name: "{app}\.запуск.log"
Type: files; Name: "{app}\.последняя-папка"
Type: files; Name: "{app}\.исследователь"
; The runtime and the package are code, not state, and are replaced whole:
; copied over the old ones they would keep every file the new version no
; longer has (a package that was dropped, a module that was removed).
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\alumenans"
; The license folder is rebuilt every time: a package that was dropped
; must not leave its license behind.
Type: filesandordirs; Name: "{app}\licenses"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\runtime\{#AppExeName}"; Parameters: "-m alumenans"; WorkingDir: "{app}"; IconFilename: "{app}\ALumenans_logo.ico"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\runtime\{#AppExeName}"; Parameters: "-m alumenans"; WorkingDir: "{app}"; IconFilename: "{app}\ALumenans_logo.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\runtime\{#AppExeName}"; Parameters: "-m alumenans"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; What the program wrote itself is outside {app}: the models and its two
; state files. Uninstalling removes them too.
[UninstallDelete]
Type: filesandordirs; Name: "{app}"
Type: filesandordirs; Name: "{localappdata}\{#AppName}"

[Code]
// The first versions of the program, the ones whose modules lived directly
// in {app}, kept their models in two places that this version does not look
// in.
//
// The models for transcription were in {app}. This version uses the same
// files, so they are moved to the data folder, under the names that the
// models have now. The two folders are on one drive unless the person chose
// another folder for the program. Then the move fails, the model is deleted
// with the rest of {app}\models, and the program downloads it again.
procedure AdoptModel(OldName, Name: String);
var
  Source: String;
  Target: String;
begin
  Source := ExpandConstant('{app}\models\transcriber\') + OldName;
  Target := ExpandConstant('{localappdata}\{#AppName}\models\') + Name;
  if DirExists(Source) and not DirExists(Target) then
  begin
    ForceDirectories(ExtractFileDir(Target));
    RenameFile(Source, Target);
  end;
end;

// GLiNER ran on PyTorch, from files in the Hugging Face cache. This version
// cannot use them. Other programs share that cache, so the person is asked
// (the task "oldmodels").
const
  OldGliner = 'models--urchade--gliner_multi-v2.1';
  OldTokenizer = 'models--microsoft--mdeberta-v3-base';

function InHuggingFaceCache(Repository: String): String;
begin
  Result := ExpandConstant('{%USERPROFILE}\.cache\huggingface\hub\') + Repository;
end;

function HasOldModels: Boolean;
begin
  Result := DirExists(InHuggingFaceCache(OldGliner)) or DirExists(InHuggingFaceCache(OldTokenizer));
end;

// The interface language starts as the installer's language. An upgrade keeps
// whatever the person has chosen in the program since. The program keeps the
// choice in its data folder.
procedure CurStepChanged(CurStep: TSetupStep);
var
  DataFolder: String;
  LanguageFile: String;
  Code: String;
begin
  if CurStep = ssInstall then
  begin
    AdoptModel('asr', 'gigaam-v3-e2e-ctc');
    AdoptModel('vad', 'silero-vad');
    AdoptModel('embedding', 'speaker-voices');
    DelTree(ExpandConstant('{app}\models'), True, True, True);
    if WizardIsTaskSelected('oldmodels') then
    begin
      DelTree(InHuggingFaceCache(OldGliner), True, True, True);
      DelTree(InHuggingFaceCache(OldTokenizer), True, True, True);
    end;
  end;
  if CurStep = ssPostInstall then
  begin
    DataFolder := ExpandConstant('{localappdata}\{#AppName}');
    LanguageFile := DataFolder + '\.ui-language';
    if not FileExists(LanguageFile) then
    begin
      if ActiveLanguage = 'english' then Code := 'en' else Code := 'ru';
      ForceDirectories(DataFolder);
      SaveStringToFile(LanguageFile, Code, False);
    end;
  end;
end;
