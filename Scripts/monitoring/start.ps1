param([switch]$AgentsOnly,[switch]$Laptop)
$ErrorActionPreference='Stop'
if($AgentsOnly -and $Laptop){throw 'Choose AgentsOnly on the laptop, Laptop on the generator'}
$runtimeDir=Join-Path $PSScriptRoot '../../Documents/Results/monitoring-runtime'
New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
& "$PSScriptRoot/install.ps1"
$exe=Join-Path $PSScriptRoot 'tools/windows_exporter.exe'
$pidFile=Join-Path $runtimeDir 'windows-exporter.pid'
if(-not(Get-NetTCPConnection -LocalPort 9184 -State Listen -ErrorAction SilentlyContinue)){
    $process=Start-Process -FilePath $exe -ArgumentList @('--web.listen-address=:9184','--collectors.enabled=cpu,memory,logical_disk,net,os,system,process') -PassThru -WindowStyle Hidden -RedirectStandardOutput "$runtimeDir/windows-exporter.log" -RedirectStandardError "$runtimeDir/windows-exporter-error.log"
    Set-Content -LiteralPath $pidFile -Value $process.Id
}
if($AgentsOnly){docker compose -f "$PSScriptRoot/compose.yaml" -f "$PSScriptRoot/compose.laptop-agents.yaml" up -d postgres-exporter telegraf}
elseif($Laptop){docker compose -f "$PSScriptRoot/compose.yaml" -f "$PSScriptRoot/compose.generator.yaml" up -d prometheus grafana}
else{docker compose -f "$PSScriptRoot/compose.yaml" up -d}
if($LASTEXITCODE -ne 0){throw 'Monitoring failed to start'}
