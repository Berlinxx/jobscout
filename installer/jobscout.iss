[Setup]
AppName=JobScout
AppVersion=1.0.0
AppPublisher=JobScout
DefaultDirName={localappdata}\Programs\JobScout
DefaultGroupName=JobScout
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=output
OutputBaseFilename=JobScout_Setup
SetupIconFile=..\assets\jobscout.ico
UninstallDisplayIcon={app}\JobScout.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\JobScout\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\JobScout"; Filename: "{app}\JobScout.exe"
Name: "{autodesktop}\JobScout"; Filename: "{app}\JobScout.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\JobScout.exe"; Description: "{cm:LaunchProgram,JobScout}"; Flags: nowait postinstall skipifsilent
