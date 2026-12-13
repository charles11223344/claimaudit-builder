@description('Azure region for Azure Container Registry.')
param location string

@description('Globally unique name of the Azure Container Registry.')
param containerRegistryName string

@description('Resource tags applied to all resources.')
param tags object

resource containerRegistry 'Microsoft.ContainerRegistry/registries@2025-11-01' = {
  name: containerRegistryName
  location: location
  tags: tags
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Enabled'
  }
}

output id string = containerRegistry.id
output name string = containerRegistry.name
output loginServer string = containerRegistry.properties.loginServer
