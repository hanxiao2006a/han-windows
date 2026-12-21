; 小韩筋斗云 PC版 Inno Setup 安装脚本
#define MyAppName "小韩筋斗云 PC版"
#define MyAppVersion "1.1.0"
#define MyAppPublisher "韩晓寒"
#define MyAppExeName "XiaohanJindouyunPC.exe"

[Setup]
AppId={{8F3A2C41-6B7D-4E9A-B5C2-1D4E6F7A8B90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\XiaohanJindouyunPC
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=XiaohanJindouyunPC-Setup-v1.1.0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
SetupIconFile=..\src\icon.ico

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："; Flags: checkedonce

[Files]
Source: "..\payload\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\payload\icon.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\payload\core\sing-box.exe"; DestDir: "{app}\core"; Flags: ignoreversion
Source: "使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动小韩筋斗云 PC版"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
