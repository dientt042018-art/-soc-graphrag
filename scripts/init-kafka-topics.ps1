#Requires -Version 7.0
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$compose = @('compose', '--project-directory', $projectRoot, '-f', (Join-Path $projectRoot 'compose.yaml'), '-p', 'soc-graphrag-dev')
$topic = 'soc.raw.logs.v1'
$partitions = 3
$replicas = 1
$configs = [ordered]@{
    'min.insync.replicas' = '1'
    'cleanup.policy'      = 'delete'
    'retention.ms'       = '604800000'
    'retention.bytes'    = '1073741824'
    'segment.bytes'      = '67108864'
}

function Invoke-KafkaTopics {
    param([string[]]$TopicArguments)

    $result = & docker @compose exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 @TopicArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Kafka topic command failed with exit code $LASTEXITCODE. Check the Kafka service and broker readiness."
    }
    $result
}

$exactTopic = '^' + [regex]::Escape($topic) + '$'
$description = @(Invoke-KafkaTopics -TopicArguments @('--describe', '--topic', $exactTopic, '--if-exists'))
if (-not ($description -match 'PartitionCount:')) {
    $create = @('--create', '--if-not-exists', '--topic', $topic, '--partitions', "$partitions", '--replication-factor', "$replicas")
    foreach ($key in $configs.Keys) {
        $create += @('--config', "$key=$($configs[$key])")
    }
    Invoke-KafkaTopics -TopicArguments $create
    $description = @(Invoke-KafkaTopics -TopicArguments @('--describe', '--topic', $exactTopic))
}
$header = @($description -match 'PartitionCount:')
if ($header.Count -ne 1 -or $header[0] -notmatch 'PartitionCount:\s*(\d+)\s+ReplicationFactor:\s*(\d+)\s+Configs:\s*(.*)$') {
    throw "Could not verify the broker description for $topic."
}
$actualPartitions = [int]$Matches[1]
$actualReplicas = [int]$Matches[2]
$actualConfigs = @{}
foreach ($pair in [regex]::Matches($Matches[3], '(?:^|,)([\w.-]+)=([^=]*?)(?=,[\w.-]+=|$)')) {
    $actualConfigs[$pair.Groups[1].Value] = $pair.Groups[2].Value.Trim()
}

$differences = @(
    if ($actualPartitions -ne $partitions) { "partitions expected=$partitions actual=$actualPartitions" }
    if ($actualReplicas -ne $replicas) { "replication factor expected=$replicas actual=$actualReplicas" }
    foreach ($key in $configs.Keys) {
        $actual = if ($actualConfigs.ContainsKey($key)) { $actualConfigs[$key] } else { '<no override>' }
        if ($actual -cne $configs[$key]) { "$key expected=$($configs[$key]) actual=$actual" }
    }
)
if ($differences.Count) {
    throw "Topic $topic has configuration drift. Review before making changes. $($differences -join ', ')"
}

$description | Write-Output
Write-Output "Verified $topic with the required partition count, replication factor and topic settings."
