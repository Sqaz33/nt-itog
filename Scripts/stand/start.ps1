param([switch]$Laptop)
$ErrorActionPreference='Stop'
if(-not(Test-Path -LiteralPath "$PSScriptRoot/.env")){throw 'Create stand/.env using .env.example first'}
& "$PSScriptRoot/../monitoring/install.ps1"
if($Laptop){docker compose -f "$PSScriptRoot/compose.yaml" -f "$PSScriptRoot/compose.laptop.yaml" up -d}
else{docker compose -f "$PSScriptRoot/compose.yaml" up -d}
if($LASTEXITCODE -ne 0){throw 'AOS failed to start'}
$sql="DO `$`$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='aos_monitor') THEN CREATE ROLE aos_monitor WITH LOGIN PASSWORD 'aos_monitor_test'; END IF; END `$`$; GRANT pg_monitor TO aos_monitor;"
docker exec aos-debug-postgresql-1 psql -U aos -d postgres -v ON_ERROR_STOP=1 -c $sql
foreach($dbName in @('adv_account','adv_catalog','adv_order')){
    docker exec aos-debug-postgresql-1 psql -U aos -d $dbName -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS pg_stat_statements;'
    if($LASTEXITCODE -ne 0){throw "Database diagnostics failed: $dbName"}
}
Write-Output 'AOS started. Wait for http://localhost:18080/order/api/v1/healthcheck before running JMeter.'
