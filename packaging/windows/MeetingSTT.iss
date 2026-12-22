; 會議語音轉錄工作台（MeetingSTT）Windows Per-User 單一安裝精靈腳本
; 架構：免管理員權限（PrivilegesRequired=lowest）+ 分離式 runtime + 保護使用者資料
;
; 使用範例：
;   iscc.exe /DMyAppVersion=0.1.0 /DStageDir=build\windows\stage /DOutputDir=build\windows\dist MeetingSTT.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif

#ifndef MyAppName
  #define MyAppName "會議語音轉錄工作台"
#endif

#ifndef MyAppExeName
  #define MyAppExeName "pythonw.exe"
#endif

#ifndef MyAppPublisher
  #define MyAppPublisher "MeetingSTT"
#endif

#ifndef StageDir
  #define StageDir "stage"
#endif

#ifndef OutputDir
  #define OutputDir "dist"
#endif

#ifndef CudaIndexUrl
  #define CudaIndexUrl "https://download.pytorch.org/whl/cu124"
#endif

[Setup]
; 固定 AppId 以確保新版安裝檔可直接覆蓋升級，不可隨版本號變動
AppId={{8B6E4A2C-7D1F-4F3A-9C2E-5A1B8D3E7F01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
; Per-User 免系統管理員權限（不觸發 UAC 提權視窗）
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\MeetingSTT
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename=MeetingSTT-Setup-{#MyAppVersion}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\python\{#MyAppExeName}
; 如未來提供正式 .ico 圖示檔，可取消註解並加入建置檢核：
; SetupIconFile=MeetingSTT.ico

[Languages]
; 標準 Inno Setup 6（含 GitHub Actions windows-latest）內建 Default.isl，
; 不強制依賴第三方 ChineseTraditional.isl 以確保跨環境穩定編譯。
; 精靈中與使用者互動之選項與提示訊息均提供繁體中文文字。
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "建立桌面捷徑（MeetingSTT）"; GroupDescription: "其他圖示："; Flags: unchecked

[Files]
Source: "{#StageDir}\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\bin\*"; DestDir: "{app}\bin"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\web_dist\*"; DestDir: "{app}\web_dist"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; 使用 pythonw.exe 啟動，避免出現黑色主控台視窗；--base-python-path 僅供 runtime sync 建立 .venv，後端優先使用 .venv
Name: "{userprograms}\{#MyAppName}"; Filename: "{app}\python\{#MyAppExeName}"; Parameters: "-m pipeline.desktop.launcher --app-dir ""{app}\app"" --static-dir ""{app}\web_dist"" --bin-dir ""{app}\bin"" --base-python-path ""{app}\python\python.exe"" --uv-path ""{app}\bin\uv.exe"" --app-version ""{#MyAppVersion}"" --cuda-index-url ""{#CudaIndexUrl}"""; WorkingDir: "{app}"; Comment: "啟動{#MyAppName}（本機 127.0.0.1 服務與系統匣常駐）"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\python\{#MyAppExeName}"; Parameters: "-m pipeline.desktop.launcher --app-dir ""{app}\app"" --static-dir ""{app}\web_dist"" --bin-dir ""{app}\bin"" --base-python-path ""{app}\python\python.exe"" --uv-path ""{app}\bin\uv.exe"" --app-version ""{#MyAppVersion}"" --cuda-index-url ""{#CudaIndexUrl}"""; WorkingDir: "{app}"; Tasks: desktopicon; Comment: "啟動{#MyAppName}（本機 127.0.0.1 服務與系統匣常駐）"

[Run]
; 1. 最後一步提供可選 GPU 推論套件安裝（預設勾選狀態由 CurPageChanged 依 nvidia-smi 偵測自動設定；不隱藏視窗以便顯示即時下載進度）
Filename: "{app}\python\python.exe"; Parameters: "-m pipeline.desktop.runtime install-gpu --app-dir ""{app}\app"" --uv-path ""{app}\bin\uv.exe"" --bin-dir ""{app}\bin"" --cuda-index-url ""{#CudaIndexUrl}"""; Description: "立即安裝本機 GPU（NVIDIA CUDA）推論套件"; Flags: postinstall skipifsilent waituntilterminated unchecked

; 2. 完成後立即啟動桌面啟動器（無黑窗；因 ssPostInstall 已執行過 runtime sync，故加上 --skip-sync）
Filename: "{app}\python\{#MyAppExeName}"; Parameters: "-m pipeline.desktop.launcher --app-dir ""{app}\app"" --static-dir ""{app}\web_dist"" --bin-dir ""{app}\bin"" --base-python-path ""{app}\python\python.exe"" --uv-path ""{app}\bin\uv.exe"" --app-version ""{#MyAppVersion}"" --cuda-index-url ""{#CudaIndexUrl}"" --skip-sync"; Description: "立即啟動{#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  GpuChecked: Boolean;
  GpuDetected: Boolean;

function HasNvidiaGpu(): Boolean;
var
  ResultCode: Integer;
begin
  if GpuChecked then
  begin
    Result := GpuDetected;
    Exit;
  end;

  GpuDetected := False;
  if Exec(
    ExpandConstant('{cmd}'),
    '/C nvidia-smi --query-gpu=name --format=csv,noheader >nul 2>&1',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  ) then
  begin
    GpuDetected := (ResultCode = 0);
  end;

  GpuChecked := True;
  Result := GpuDetected;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  PythonExe: String;
  SyncParams: String;
  SyncLogPath: String;
  ResultCode: Integer;
  Ok: Boolean;
begin
  // 安裝完成後初始化／同步分離式 runtime 環境，並明確檢查結束碼以提醒使用者檢視日誌
  if CurStep = ssPostInstall then
  begin
    PythonExe := ExpandConstant('{app}\python\python.exe');
    SyncParams := ExpandConstant(
      '-m pipeline.desktop.runtime sync --app-dir "{app}\app" --app-version "{#MyAppVersion}" --python-path "{app}\python\python.exe" --uv-path "{app}\bin\uv.exe" --bin-dir "{app}\bin"'
    );
    SyncLogPath := ExpandConstant('{localappdata}\MeetingSTT\runtime\logs\sync.log');
    WizardForm.StatusLabel.Caption := '正在初始化／同步本機運行期環境...';
    Ok := Exec(PythonExe, SyncParams, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
    if (not Ok) or (ResultCode <> 0) then
    begin
      if not WizardSilent then
      begin
        MsgBox(
          '本機運行期環境同步未完成（結束碼：' + IntToStr(ResultCode) + '）。' + #13#10 + #13#10 +
          '安裝檔主程式已完成複製，但啟動前可能需要重新同步。請檢視以下日誌檔以了解詳細原因：' + #13#10 +
          SyncLogPath,
          mbError,
          MB_OK
        );
      end;
    end;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
var
  I: Integer;
begin
  if CurPageID = wpFinished then
  begin
    for I := 0 to WizardForm.RunList.Items.Count - 1 do
    begin
      if Pos('NVIDIA CUDA', WizardForm.RunList.Items[I]) > 0 then
      begin
        WizardForm.RunList.Checked[I] := HasNvidiaGpu();
        Break;
      end;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  RuntimeDir: String;
  Choice: Integer;
begin
  // 嚴格不變量：解除安裝僅移除主程式目錄（由 Inno Setup 自動執行），
  // 並可選擇性經使用者確認後移除分離式 runtime 環境。
  // 絕不可刪除使用者資料目錄（設定檔、secrets.toml、詞庫、聲紋庫與會議產物）。
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
  begin
    RuntimeDir := ExpandConstant('{localappdata}\MeetingSTT\runtime');
    if DirExists(RuntimeDir) then
    begin
      Choice := MsgBox(
        '是否一併清除本機運行期套件環境（約 4–5 GB GPU 套件與 .venv）？' + #13#10 + #13#10 +
        '注意：您的設定檔、金鑰（secrets.toml）、詞庫、聲紋庫與所有會議逐字稿／總結皆會完整保留，絕不會刪除。',
        mbConfirmation,
        MB_YESNO or MB_DEFBUTTON2
      );
      if Choice = IDYES then
      begin
        DelTree(RuntimeDir, True, True, True);
      end;
    end;
  end;
end;
