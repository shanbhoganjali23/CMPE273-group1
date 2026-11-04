// Generic Azure Container App used for every AgentMesh component.
param name string
param location string
param environmentId string
param identityId string
param registryServer string
param image string
param targetPort int
param external bool = false
@allowed(['auto', 'http', 'tcp'])
param transport string = 'auto'
param exposedPort int = 0
param cpu string = '0.25'
param memory string = '0.5Gi'
param env array = []
// secrets: [{ name, keyVaultUrl }] resolved with the managed identity (no secret values in the template output)
param secrets array = []
param probePath string = '/health/ready'
param withProbes bool = true
param volumeName string = ''
param volumeStorageName string = ''
param volumeMountPath string = ''
param volumeMountOptions string = ''

var probes = withProbes ? [
  { type: 'Liveness', httpGet: { path: '/health/live', port: targetPort }, initialDelaySeconds: 15, periodSeconds: 20, failureThreshold: 5 }
  { type: 'Readiness', httpGet: { path: probePath, port: targetPort }, initialDelaySeconds: 10, periodSeconds: 10, failureThreshold: 6 }
] : []

resource app 'Microsoft.App/containerApps@2024-03-01' = {
  name: name
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    managedEnvironmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Single'
      registries: [ { server: registryServer, identity: identityId } ]
      secrets: [for s in secrets: { name: s.name, keyVaultUrl: s.keyVaultUrl, identity: identityId }]
      ingress: {
        external: external
        targetPort: targetPort
        transport: transport
        exposedPort: transport == 'tcp' ? exposedPort : null
        allowInsecure: !external
      }
    }
    template: {
      containers: [
        {
          name: name
          image: image
          env: env
          resources: { cpu: json(cpu), memory: memory }
          probes: probes
          volumeMounts: empty(volumeName) ? [] : [ { volumeName: volumeName, mountPath: volumeMountPath } ]
        }
      ]
      volumes: empty(volumeName) ? [] : [ { name: volumeName, storageType: 'AzureFile', storageName: volumeStorageName, mountOptions: volumeMountOptions } ]
      // Single replica on purpose: the worker consumer, outbox publisher and detector are stateful singletons.
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

output fqdn string = app.properties.configuration.ingress.fqdn
output name string = app.name
