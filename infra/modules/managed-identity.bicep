@description('Azure region for the User-Assigned Managed Identity.')
param location string

@description('Name of the User-Assigned Managed Identity.')
param managedIdentityName string

@description('Resource tags applied to all resources.')
param tags object

resource managedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: managedIdentityName
  location: location
  tags: tags
}

output id string = managedIdentity.id
output name string = managedIdentity.name
output principalId string = managedIdentity.properties.principalId
output clientId string = managedIdentity.properties.clientId
