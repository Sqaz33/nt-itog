param([ValidateSet('T01','T02')][string]$Mode='T01')
$ErrorActionPreference='Stop'
$project=Split-Path $PSScriptRoot -Parent
$outDir=Join-Path $project ('out/'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+$Mode)
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$jmeter='D:/apache-jmeter-5.6.3/bin/jmeter.bat'
& $jmeter -n -t "$PSScriptRoot/aos.jmx" -q "$project/Scenarios/$Mode.properties" "-JoutDir=$outDir" -j "$outDir/jmeter.log"
if($LASTEXITCODE -eq 0){
    & $jmeter -g "$outDir/results.csv" -o "$outDir/html" -j "$outDir/report.log"
}
