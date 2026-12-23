; Inno Setup script. Installs for the current user, so no administrator rights are needed.
[Setup]
AppId={{6E0B4C1B-6B0B-4B0E-9B8D-2C1D5B7F3A10}
AppName=Stock Advisor
AppVersion=1.0.0
DefaultDirName={localappdata}\Programs\StockAdvisor
DefaultGroupName=Stock Advisor
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=StockAdvisor-Setup
Compression=lzma2
SolidCompression=yes
DisableProgramGroupPage=yes

[Files]
Source: "..\dist\StockAdvisor\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Stock Advisor"; Filename: "{app}\StockAdvisor.exe"
Name: "{userdesktop}\Stock Advisor"; Filename: "{app}\StockAdvisor.exe"

[Run]
Filename: "{app}\StockAdvisor.exe"; Description: "Start Stock Advisor"; Flags: nowait postinstall skipifsilent
