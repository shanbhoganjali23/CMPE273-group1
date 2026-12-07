// AgentMesh on Azure Container Apps. Azure-specific infrastructure only: the application images are the same ones used locally.
// Phase 1 (deployApps=false): registry, Key Vault, PostgreSQL, storage, Container Apps environment.
// Phase 2 (deployApps=true):  RabbitMQ and all services, after images are pushed and database roles exist (deploy.sh does both).
targetScope = 'resourceGroup'

param prefix string = 'agentmesh'
param location string = resourceGroup().location
param imageTag string = 'latest'
param deployApps bool = false
param rabbitmqPersistent bool = false

@secure()
param postgresAdminPassword string
@secure()
param apiToken string
@secure()
param sessionSecret string
@secure()
param rabbitmqPassword string
// username:password:role,... (role approver|viewer)
@secure()
param users string
@secure()
param anthropicApiKey string = ''
// Alphanumeric only (they are embedded in connection URLs): { order, inventory, payment, worker, control, analysis }
@secure()
param dbPasswords object

param rabbitmqUser string = 'agentmesh'
param analysisProvider string = 'auto'
param analysisModel string = 'claude-sonnet-5-5'

var suffix = uniqueString(resourceGroup().id)
var acrName = take('${replace(prefix, '-', '')}${suffix}', 50)
var kvName = take('${prefix}-kv-${suffix}', 24)
var pgName = take('${prefix}-pg-${suffix}', 63)
var saName = take('${replace(prefix, '-', '')}st${suffix}', 24)
var pgAdmin = 'pgadmin'
var databases = [
  { key: 'order', db: 'orderdb', user: 'order_user' }
  { key: 'inventory', db: 'inventorydb', user: 'inventory_user' }
  { key: 'payment', db: 'paymentdb', user: 'payment_user' }
  { key: 'worker', db: 'workerdb', user: 'worker_user' }
  { key: 'control', db: 'controldb', user: 'control_user' }
  { key: 'analysis', db: 'analysisdb', user: 'analysis_user' }
]

// ---------------------------------------------------------------- observability
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

// ---------------------------------------------------------------- identity, registry, secrets
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-identity'
  location: location
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

var acrPullRole = '7f951dda-4ed3-4680-a7ca-43fe172d538d'
resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, identity.id, acrPullRole)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPullRole)
  }
}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: kvName
  location: location
  properties: {
    sku: { family: 'A', name: 'standard' }
    tenantId: subscription().tenantId
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
  }
}

var kvSecretsUserRole = '4633458b-17de-408a-b874-0445c86b69e6'
resource kvAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: kv
  name: guid(kv.id, identity.id, kvSecretsUserRole)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', kvSecretsUserRole)
  }
}

// ---------------------------------------------------------------- PostgreSQL (managed, persistent)
resource pg 'Microsoft.DBforPostgreSQL/flexibleServers@2023-12-01-preview' = {
  name: pgName
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '16'
    administratorLogin: pgAdmin
    administratorLoginPassword: postgresAdminPassword
    storage: { storageSizeGB: 32 }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
    network: { publicNetworkAccess: 'Enabled' }
  }
}

resource pgAllowAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2023-12-01-preview' = {
  parent: pg
  name: 'AllowAzureServices'
  properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
}

resource pgDbs 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2023-12-01-preview' = [for d in databases: {
  parent: pg
  name: d.db
  properties: { charset: 'UTF8', collation: 'en_US.utf8' }
}]

// ---------------------------------------------------------------- Key Vault secrets (values never appear in outputs)
var rabbitUrl = 'amqp://${rabbitmqUser}:${rabbitmqPassword}@rabbitmq:5672/%2F'
resource secretApi 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = { parent: kv, name: 'api-token', properties: { value: apiToken } }
resource secretSession 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = { parent: kv, name: 'session-secret', properties: { value: sessionSecret } }
resource secretUsers 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = { parent: kv, name: 'users', properties: { value: users } }
resource secretRabbitPw 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = { parent: kv, name: 'rabbitmq-password', properties: { value: rabbitmqPassword } }
resource secretRabbitUrl 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = { parent: kv, name: 'rabbitmq-url', properties: { value: rabbitUrl } }
resource secretAnthropic 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = { parent: kv, name: 'anthropic-api-key', properties: { value: empty(anthropicApiKey) ? 'unset' : anthropicApiKey } }
resource secretDbUrls 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = [for d in databases: {
  parent: kv
  name: '${d.key}-database-url'
  properties: { value: 'postgresql://${d.user}:${dbPasswords[d.key]}@${pg.properties.fullyQualifiedDomainName}:5432/${d.db}?sslmode=require' }
}]

// ---------------------------------------------------------------- storage for RabbitMQ data
resource sa 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: saName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false, supportsHttpsTrafficOnly: true }
}
resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = { parent: sa, name: 'default' }
resource rabbitShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = { parent: fileService, name: 'rabbitmq-data', properties: { shareQuota: 5 } }

// ---------------------------------------------------------------- Container Apps environment
resource env 'Microsoft.App/managedEnvironments@2026-03-02-preview' = {
  name: '${prefix}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: { customerId: logs.properties.customerId, sharedKey: logs.listKeys().primarySharedKey }
    }
    environmentMode: 'WorkloadProfiles'
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
  }
}
resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = if (rabbitmqPersistent) {
  parent: env
  name: 'rabbitmq-data'
  properties: { azureFile: { accountName: sa.name, accountKey: sa.listKeys().keys[0].value, shareName: rabbitShare.name, accessMode: 'ReadWrite' } }
}

// ---------------------------------------------------------------- applications (phase 2)
var registry = '${acrName}${environment().suffixes.acrLoginServer}'
var kvUri = 'https://${kvName}${environment().suffixes.keyvaultDns}/'
func secretRef(name string) object => { name: name, secretRef: name }

var commonEnv = [
  { name: 'OTEL_EXPORTER_OTLP_ENDPOINT', value: 'https://otlp.us5.datadoghq.com' }
  { name: 'OTEL_EXPORTER_OTLP_HEADERS', secretRef: 'datadog-otlp-headers' }
  { name: 'PORT', value: '8080' }
  { name: 'LOG_LEVEL', value: 'INFO' }
  { name: 'AGENTMESH_REQUIRE_SECRETS', value: 'true' }
  { name: 'ORDER_BASE_URL', value: 'http://order-service' }
  { name: 'INVENTORY_BASE_URL', value: 'http://inventory-service' }
  { name: 'PAYMENT_BASE_URL', value: 'http://payment-service' }
  { name: 'WORKER_BASE_URL', value: 'http://worker-service' }
  { name: 'ANALYSIS_BASE_URL', value: 'http://analysis-service' }
  { name: 'CONTROL_BASE_URL', value: 'http://control-service' }
  { name: 'AGENTMESH_API_TOKEN', secretRef: 'api-token' }
]
var commonSecrets = [
  { name: 'datadog-otlp-headers', keyVaultUrl: '${kvUri}secrets/datadog-otlp-headers' }
  { name: 'api-token', keyVaultUrl: '${kvUri}secrets/api-token' }
  { name: 'rabbitmq-url', keyVaultUrl: '${kvUri}secrets/rabbitmq-url' }
]
var rabbitEnv = [ { name: 'RABBITMQ_URL', secretRef: 'rabbitmq-url' } ]

module rabbitmq 'modules/containerapp.bicep' = if (deployApps) {
  name: 'app-rabbitmq'
  dependsOn: [ kvAccess, envStorage ]
  params: {
    name: 'rabbitmq'
    location: location
    environmentId: env.id
    identityId: identity.id
    registryServer: registry
    image: 'docker.io/library/rabbitmq:3.13-management-alpine'
    targetPort: 5672
    exposedPort: 5672
    transport: 'tcp'
    cpu: '0.5'
    memory: '1Gi'
    withProbes: false
    env: [
      { name: 'RABBITMQ_DEFAULT_USER', value: rabbitmqUser }
      { name: 'RABBITMQ_DEFAULT_PASS', secretRef: 'rabbitmq-password' }
    ]
    secrets: [ { name: 'rabbitmq-password', keyVaultUrl: '${kvUri}secrets/rabbitmq-password' } ]
    volumeName: rabbitmqPersistent ? 'data' : ''
    volumeStorageName: 'rabbitmq-data'
    volumeMountPath: '/var/lib/rabbitmq'
    volumeMountOptions: 'uid=999,gid=999,file_mode=0770,dir_mode=0770,nobrl'
  }
}

var serviceDefs = [
  { key: 'analysis', name: 'analysis-service', dbKey: 'analysis', extraEnv: [
      { name: 'ANALYSIS_DATABASE_URL', secretRef: 'analysis-database-url' }
      { name: 'ANALYSIS_PROVIDER', value: analysisProvider }
      { name: 'ANALYSIS_LLM_MODEL', value: analysisModel }
      { name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' } ]
    extraSecrets: [ { name: 'analysis-database-url', keyVaultUrl: '${kvUri}secrets/analysis-database-url' }, { name: 'anthropic-api-key', keyVaultUrl: '${kvUri}secrets/anthropic-api-key' } ] }
  { key: 'inventory', name: 'inventory-service', dbKey: 'inventory', extraEnv: [ { name: 'INVENTORY_DATABASE_URL', secretRef: 'inventory-database-url' } ]
    extraSecrets: [ { name: 'inventory-database-url', keyVaultUrl: '${kvUri}secrets/inventory-database-url' } ] }
  { key: 'payment', name: 'payment-service', dbKey: 'payment', extraEnv: [ { name: 'PAYMENT_DATABASE_URL', secretRef: 'payment-database-url' } ]
    extraSecrets: [ { name: 'payment-database-url', keyVaultUrl: '${kvUri}secrets/payment-database-url' } ] }
  { key: 'order', name: 'order-service', dbKey: 'order', extraEnv: [ { name: 'ORDER_DATABASE_URL', secretRef: 'order-database-url' }, { name: 'TRACE_PROPAGATION_ENABLED', value: 'true' } ]
    extraSecrets: [ { name: 'order-database-url', keyVaultUrl: '${kvUri}secrets/order-database-url' } ] }
  { key: 'worker', name: 'worker-service', dbKey: 'worker', extraEnv: [ { name: 'WORKER_DATABASE_URL', secretRef: 'worker-database-url' }, { name: 'PAYMENT_READ_TIMEOUT_SECONDS', value: '4' } ]
    extraSecrets: [ { name: 'worker-database-url', keyVaultUrl: '${kvUri}secrets/worker-database-url' } ] }
  { key: 'control', name: 'control-service', dbKey: 'control', extraEnv: [
      { name: 'CONTROL_DATABASE_URL', secretRef: 'control-database-url' }
      { name: 'AGENTMESH_SESSION_SECRET', secretRef: 'session-secret' }
      { name: 'AGENTMESH_USERS', secretRef: 'users' } ]
    extraSecrets: [
      { name: 'control-database-url', keyVaultUrl: '${kvUri}secrets/control-database-url' }
      { name: 'session-secret', keyVaultUrl: '${kvUri}secrets/session-secret' }
      { name: 'users', keyVaultUrl: '${kvUri}secrets/users' } ] }
]

module services 'modules/containerapp.bicep' = [for s in serviceDefs: if (deployApps) {
  name: 'app-${s.name}'
  dependsOn: [ rabbitmq, secretDbUrls, secretApi, secretSession, secretUsers, secretRabbitUrl, secretAnthropic, kvAccess, acrPull ]
  params: {
    name: s.name
    location: location
    environmentId: env.id
    identityId: identity.id
    registryServer: registry
    image: '${registry}/agentmesh/${s.key}:${imageTag}'
    targetPort: 8080
    env: concat(commonEnv, rabbitEnv, s.extraEnv)
    secrets: concat(commonSecrets, s.extraSecrets)
  }
}]

module web 'modules/containerapp.bicep' = if (deployApps) {
  name: 'app-web'
  dependsOn: [ services ]
  params: {
    name: 'web'
    location: location
    environmentId: env.id
    identityId: identity.id
    registryServer: registry
    image: '${registry}/agentmesh/web:${imageTag}'
    targetPort: 80
    external: true
    probePath: '/healthz'
    env: [ { name: 'CONTROL_UPSTREAM_URL', value: 'http://control-service' } ]
  }
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output keyVaultName string = kv.name
output postgresServer string = pg.name
output postgresFqdn string = pg.properties.fullyQualifiedDomainName
output environmentName string = env.name
output webUrl string = deployApps ? 'https://${web!.outputs.fqdn}' : ''
