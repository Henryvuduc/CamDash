# Tiến trình cập nhật CamDash — CHẠY TRÊN MÁY CHỦ WINDOWS (ngoài container).
# Chạy mỗi phút bằng Task Scheduler. Khi dashboard bấm "Cập nhật ngay", CamDash ghi
# state\request.json; script này tự git pull + build + up -d + kiểm thử, lỗi thì quay lại bản cũ.
#
# Tạo Scheduled Task (PowerShell quyền Administrator):
#   $a = New-ScheduledTaskAction -Execute "powershell.exe" `
#        -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\camdash\updater\camdash-updater.ps1"
#   $t = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
#   Register-ScheduledTask -TaskName "CamDash Updater" -Action $a -Trigger $t -RunLevel Highest -User "SYSTEM"

$ErrorActionPreference = "Stop"
$ProjectDir = $env:CAMDASH_DIR; if (-not $ProjectDir) { $ProjectDir = "C:\camdash" }
$Branch  = $env:CAMDASH_BRANCH;  if (-not $Branch)  { $Branch  = "main" }
$Service = $env:CAMDASH_SERVICE; if (-not $Service) { $Service = "camdash-tm" }
$Image   = $env:CAMDASH_IMAGE;   if (-not $Image)   { $Image   = "camdash-tm:latest" }
$StateDir = Join-Path $ProjectDir "state"
$Req = Join-Path $StateDir "request.json"
$Sta = Join-Path $StateDir "status.json"
$Log = Join-Path $StateDir "updater.log"

if (-not (Test-Path $Req)) { exit 0 }           # không có yêu cầu
Set-Location $ProjectDir
New-Item -ItemType Directory -Force -Path $StateDir | Out-Null

# chỉ cho một tiến trình chạy
$lock = Join-Path $StateDir ".lock"
try { $fs = [System.IO.File]::Open($lock, 'OpenOrCreate', 'ReadWrite', 'None') } catch { exit 0 }

$ImageBackup = ($Image -split ':')[0] + ":backup"
$Target = ""
try { $Target = (Get-Content $Req -Raw | ConvertFrom-Json).version } catch {}
Remove-Item $Req -Force -ErrorAction SilentlyContinue
$OldRef = (git rev-parse HEAD) 2>$null

function Set-Status($state, $msg) {
  $o = @{ state = $state; msg = $msg; ts = [int][double]::Parse((Get-Date -UFormat %s)); version = $Target }
  ($o | ConvertTo-Json -Compress) | Set-Content -Path $Sta -Encoding UTF8
}
function Rollback($why) {
  Set-Status "rolledback" $why
  Add-Content $Log "[rollback] $why"
  if ($OldRef) { git checkout -f $OldRef *>> $Log }
  docker tag $ImageBackup $Image *>> $Log
  docker compose up -d *>> $Log
  $fs.Close(); exit 1
}

Add-Content $Log "==== $(Get-Date) cap nhat len '$Target' ===="
docker tag $Image $ImageBackup *>> $Log       # giữ image cũ

Set-Status "pulling" "Tải mã nguồn mới"
git fetch --all --tags --prune *>> $Log
if (-not $?) { Set-Status "failed" "git fetch loi"; $fs.Close(); exit 1 }

$tag = "v$Target"
$hasTag = $false; if ($Target) { git rev-parse $tag *> $null; $hasTag = $? }
if ($hasTag) {
  git checkout -f $tag *>> $Log
} else {
  git checkout -f $Branch *>> $Log; git pull --ff-only origin $Branch *>> $Log
}
if (-not $?) { Set-Status "failed" "git checkout/pull loi"; $fs.Close(); exit 1 }

Set-Status "building" "Dựng image mới"
docker compose build *>> $Log; if (-not $?) { Rollback "build loi" }

Set-Status "starting" "Khởi động bản mới"
docker compose up -d *>> $Log; if (-not $?) { Rollback "up -d loi" }

Start-Sleep -Seconds 25
Set-Status "testing" "Kiểm thử"
if ($Target) { docker exec $Service python tools/smoke_test.py --expect-version $Target *>> $Log }
else { docker exec $Service python tools/smoke_test.py *>> $Log }
if ($?) { Set-Status "done" "Cập nhật thành công"; Add-Content $Log "[done] $(Get-Date)" }
else { Rollback "kiem thu khong dat" }
$fs.Close()
