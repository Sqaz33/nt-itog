param([ValidateSet('T01','T02')][string]$Mode='T01',[string]$TargetHost='')
$ErrorActionPreference='Stop'
$project=Split-Path $PSScriptRoot -Parent
$outDir=Join-Path $project ('out/'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+$Mode)
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$jmeter='D:/apache-jmeter-5.6.3/bin/jmeter.bat'
if(Get-NetTCPConnection -LocalPort 9198 -State Listen -ErrorAction SilentlyContinue){throw 'Port 9198 is already in use'}
$python=(Get-Command python -ErrorAction Stop).Source
$exporterArgs=@('-u',"`"$PSScriptRoot/monitoring/intensity.py`"",'--profile',"`"$project/Scenarios/$Mode.properties`"",'--out',"`"$outDir`"")
$exporter=Start-Process -FilePath $python -ArgumentList $exporterArgs -PassThru -WindowStyle Hidden -RedirectStandardOutput "$outDir/intensity.log" -RedirectStandardError "$outDir/intensity-error.log"
try{
    $jmeterArgs=@('-n','-t',"$PSScriptRoot/aos.jmx",'-q',"$project/Scenarios/$Mode.properties","-JoutDir=$outDir",'-Jjmeter.save.saveservice.autoflush=true','-j',"$outDir/jmeter.log")
    if($TargetHost){$jmeterArgs+="-Jhost=$TargetHost"}
    & $jmeter @jmeterArgs
    $testExit=$LASTEXITCODE
    if($testExit -eq 0){
        & $jmeter -g "$outDir/results.csv" -o "$outDir/html" -j "$outDir/report.log"
    }
}
finally{
    # Сохранить финальное состояние в Prometheus перед остановкой экспортёра.
    Start-Sleep -Seconds 6
    if(-not $exporter.HasExited){Stop-Process -Id $exporter.Id -ErrorAction SilentlyContinue}
}
