$ErrorActionPreference='Stop'
$tools=Join-Path $PSScriptRoot 'tools'
New-Item -ItemType Directory -Force -Path $tools | Out-Null
$exe=Join-Path $tools 'windows_exporter.exe'
if(-not(Test-Path -LiteralPath $exe)){
    Invoke-WebRequest 'https://github.com/prometheus-community/windows_exporter/releases/download/v0.32.1/windows_exporter-0.32.1-amd64.exe' -OutFile $exe
}
if((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne 'DA0E3D3BD45A32FEED3AE966225A2892CF3FDBC0918CF6EA4971BEFA17295DEA'){
    throw 'Windows exporter checksum differs'
}
$jar=Join-Path $tools 'jmx_prometheus_javaagent-1.0.1.jar'
if(-not(Test-Path -LiteralPath $jar)){
    Invoke-WebRequest 'https://repo.maven.apache.org/maven2/io/prometheus/jmx/jmx_prometheus_javaagent/1.0.1/jmx_prometheus_javaagent-1.0.1.jar' -OutFile $jar
}
Write-Output 'Monitoring tools are ready'
