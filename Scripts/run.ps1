param([ValidateSet('T01','T02')][string]$Mode='T01',[string]$TargetHost='')
$ErrorActionPreference='Stop'
$project=Split-Path $PSScriptRoot -Parent
$jmeter='D:/apache-jmeter-5.6.3/bin/jmeter.bat'
$python=(Get-Command python -ErrorAction Stop).Source
$commandPort=4455

function Invoke-AosTest([string]$TestMode,[string]$Profile){
    if(Get-NetTCPConnection -LocalPort 9198 -State Listen -ErrorAction SilentlyContinue){throw 'Port 9198 is already in use'}
    if(Get-NetUDPEndpoint -LocalPort $commandPort -ErrorAction SilentlyContinue){throw "Port $commandPort is already in use"}
    $outDir=Join-Path $project ('out/'+(Get-Date -Format 'yyyyMMdd-HHmmssfff')+'-'+$TestMode)
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    Copy-Item -LiteralPath $Profile -Destination "$outDir/profile.properties"
    $profilePath="$outDir/profile.properties"
    $exporter=$null
    $watcher=$null
    Write-Host "$TestMode -> $outDir"
    try{
        $exporterArgs=@('-u',"`"$PSScriptRoot/monitoring/intensity.py`"",'--profile',"`"$profilePath`"",'--out',"`"$outDir`"")
        $exporter=Start-Process -FilePath $python -ArgumentList $exporterArgs -PassThru -WindowStyle Hidden -RedirectStandardOutput "$outDir/intensity.log" -RedirectStandardError "$outDir/intensity-error.log"
        if($TestMode -eq 'T01'){
            $watcherArgs=@('-u',"`"$PSScriptRoot/sla.py`"",'--profile',"`"$profilePath`"",'--out',"`"$outDir`"",'--next-profile',"`"$project/Scenarios/T02.properties`"",'--stop-port',$commandPort)
            $watcher=Start-Process -FilePath $python -ArgumentList $watcherArgs -PassThru -WindowStyle Hidden -RedirectStandardOutput "$outDir/sla.log" -RedirectStandardError "$outDir/sla-error.log"
        }
        $jmeterArgs=@('-n','-t',"$PSScriptRoot/aos.jmx",'-q',$profilePath,"-JoutDir=$outDir",'-Jjmeter.save.saveservice.autoflush=true',"-Jjmeterengine.nongui.port=$commandPort","-Jjmeterengine.nongui.maxport=$commandPort",'-j',"$outDir/jmeter.log")
        if($TargetHost){$jmeterArgs+="-Jhost=$TargetHost"}
        & $jmeter @jmeterArgs | Out-Host
        if($LASTEXITCODE -ne 0){throw "JMeter failed: $outDir/jmeter.log"}
        if($watcher){
            if(-not $watcher.WaitForExit(10000)){throw "SLA assessment did not finish: $outDir/sla-error.log"}
            if($watcher.ExitCode -ne 0){throw "SLA assessment failed: $outDir/sla-error.log"}
        }
    }
    finally{
        # Оставить финальные метрики доступными для Prometheus.
        Start-Sleep -Seconds 6
        foreach($process in @($exporter,$watcher)){
            if($process -and -not $process.HasExited){Stop-Process -Id $process.Id -ErrorAction SilentlyContinue}
        }
    }
    return $outDir
}

$runs=@()
try{
    $first=Invoke-AosTest $Mode "$project/Scenarios/$Mode.properties"
    $runs+=$first
    if($Mode -eq 'T01'){
        $assessment=Get-Content -LiteralPath "$first/sla.json" -Raw | ConvertFrom-Json
        if($assessment.status -notin @('failed','complete') -or $assessment.passedRate -le 0){
            throw "T02 not started: no confirmed passing level ($($assessment.status)). See $first/sla.json"
        }
        Write-Host "T01: passing level $($assessment.passedRate) operations/min; T02: $($assessment.stabilityRate) operations/min for 90 min"
        if($assessment.status -eq 'complete'){Write-Warning 'All T01 stages passed; the maximum was not reached. T02 uses 70% of the highest tested level.'}
        $runs+=Invoke-AosTest 'T02' "$first/T02.properties"
    }
}
finally{
    # Отчёты строятся после нагрузки, чтобы не задерживать переход к T02.
    foreach($run in $runs){
        & $jmeter -g "$run/results.csv" -o "$run/html" -j "$run/report.log" | Out-Host
        if($LASTEXITCODE -ne 0){Write-Warning "Dashboard generation failed: $run/report.log"}
    }
}
