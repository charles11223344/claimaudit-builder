targetScope = 'subscription'

@minLength(1)
@maxLength(64)
@description('Environment prefix from prepare-plan.json (includes 4-char session suffix).')
param environmentName string

@minLength(1)
@description('Azure region for all resources.')
param location string

@description('AppOnboard session identifier for resource tagging.')
param sessionId string

@description('Display name of the deploying user for resource tagging.')
param deployedBy string

@description('ISO 8601 deployment creation timestamp passed from main.parameters.json.')
param createdAt string

@description('Object ID of the deploying user for Key Vault Secrets Officer RBAC (passed at deploy time via az ad signed-in-user show --query id -o tsv).')
param deployerObjectId string = ''

@description('Container image to deploy. Phase 1 uses the public placeholder image; Phase 2 passes the ACR image.')
param containerImage string = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

@description('OpenAI-compatible primary LLM API base URL.')
param llmBaseUrl string = 'https://api.openai.com/v1'

@description('Primary LLM model name.')
param llmModel string = 'gpt-4o-mini'

@description('Optional fallback OpenAI-compatible LLM API base URL.')
param llmFallbackBaseUrl string = 'https://openrouter.ai/api/v1'

@description('Optional fallback LLM model name.')
param llmFallbackModel string = 'openai/gpt-4o-mini'

@description('Override MOCK_LLM setting ("true" or "false"). Leave empty to auto-set "false" when LLM_API_KEY is bound, else "true".')
@allowed(['', 'true', 'false'])
param mockLlm string = ''

@description('Optional primary LLM API key (never commit to main.parameters.json; pass via CLI or seed in Key Vault).')
@secure()
param llmApiKey string = ''

@description('Optional fallback LLM API key (never commit to main.parameters.json; pass via CLI or seed in Key Vault).')
@secure()
param llmFallbackApiKey string = ''

@description('Optional Upstash Redis REST URL (never commit to main.parameters.json; pass via CLI or seed in Key Vault).')
@secure()
param upstashRedisRestUrl string = ''

@description('Optional Upstash Redis REST token (never commit to main.parameters.json; pass via CLI or seed in Key Vault).')
@secure()
param upstashRedisRestToken string = ''

@description('Optional owner access code (never commit to main.parameters.json; pass via CLI or seed in Key Vault).')
@secure()
param ownerAccessCode string = ''

@description('Optional comma-separated access codes (never commit to main.parameters.json; pass via CLI or seed in Key Vault).')
@secure()
param accessCodes string = ''

@description('Explicitly bind Key Vault secret llm-api-key in Phase 2 when seeded out-of-band via az keyvault secret set.')
param enableLlmApiKeySecret bool = false

@description('Explicitly bind Key Vault secret llm-fallback-api-key in Phase 2 when seeded out-of-band via az keyvault secret set.')
param enableLlmFallbackApiKeySecret bool = false

@description('Explicitly bind Key Vault secret upstash-redis-rest-url in Phase 2 when seeded out-of-band via az keyvault secret set.')
param enableUpstashRedisRestUrlSecret bool = false

@description('Explicitly bind Key Vault secret upstash-redis-rest-token in Phase 2 when seeded out-of-band via az keyvault secret set.')
param enableUpstashRedisRestTokenSecret bool = false

@description('Explicitly bind Key Vault secret owner-access-code in Phase 2 when seeded out-of-band via az keyvault secret set.')
param enableOwnerAccessCodeSecret bool = false

@description('Explicitly bind Key Vault secret access-codes in Phase 2 when seeded out-of-band via az keyvault secret set.')
param enableAccessCodesSecret bool = false

var tags = {
  'app-onboard-skill': 'true'
  'app-onboard-session-id': sessionId
  'created-at': createdAt
  environment: environmentName
  'deployed-by': deployedBy
}

// Resource names from prepare-plan.json.naming.resources[]
var resourceGroupName = 'rg-claimaudit-dev-5423'
var managedIdentityName = 'id-claimaudit-dev-5423'
var logAnalyticsName = 'log-claimaudit-dev-5423'
var appInsightsName = 'appi-claimaudit-dev-5423'
var keyVaultName = 'kv-claimaudit-dev-5423'
var containerRegistryName = 'crclaimauditdev5423'
var containerAppsEnvironmentName = 'cae-claimaudit-dev-5423'
var containerAppName = 'ca-claimaudit-dev-5423'

resource rg 'Microsoft.Resources/resourceGroups@2025-04-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module managedIdentity './modules/managed-identity.bicep' = {
  name: 'managed-identity'
  scope: rg
  params: {
    location: location
    managedIdentityName: managedIdentityName
    tags: tags
  }
}

module logAnalytics './modules/log-analytics.bicep' = {
  name: 'log-analytics'
  scope: rg
  params: {
    location: location
    logAnalyticsName: logAnalyticsName
    tags: tags
  }
}

module appInsights './modules/app-insights.bicep' = {
  name: 'app-insights'
  scope: rg
  params: {
    location: location
    appInsightsName: appInsightsName
    logAnalyticsWorkspaceId: logAnalytics.outputs.id
    tags: tags
  }
}

module keyVault './modules/key-vault.bicep' = {
  name: 'key-vault'
  scope: rg
  params: {
    location: location
    kvName: keyVaultName
    tags: tags
    llmApiKey: llmApiKey
    llmFallbackApiKey: llmFallbackApiKey
    upstashRedisRestUrl: upstashRedisRestUrl
    upstashRedisRestToken: upstashRedisRestToken
    ownerAccessCode: ownerAccessCode
    accessCodes: accessCodes
  }
}

module containerRegistry './modules/container-registry.bicep' = {
  name: 'container-registry'
  scope: rg
  params: {
    location: location
    containerRegistryName: containerRegistryName
    tags: tags
  }
}

module containerAppsEnvironment './modules/container-apps-environment.bicep' = {
  name: 'container-apps-environment'
  scope: rg
  params: {
    location: location
    containerAppsEnvironmentName: containerAppsEnvironmentName
    logAnalyticsWorkspaceName: logAnalytics.outputs.name
    tags: tags
  }
}

module roleAssignments './modules/role-assignments.bicep' = {
  name: 'role-assignments'
  scope: rg
  params: {
    keyVaultName: keyVault.outputs.name
    containerRegistryName: containerRegistry.outputs.name
    managedIdentityPrincipalId: managedIdentity.outputs.principalId
    deployerObjectId: deployerObjectId
  }
}

module containerApp './modules/container-app.bicep' = {
  name: 'container-app'
  scope: rg
  dependsOn: [
    roleAssignments
  ]
  params: {
    location: location
    containerAppName: containerAppName
    containerAppsEnvironmentId: containerAppsEnvironment.outputs.id
    managedIdentityId: managedIdentity.outputs.id
    acrLoginServer: containerRegistry.outputs.loginServer
    keyVaultName: keyVault.outputs.name
    appInsightsConnectionString: appInsights.outputs.connectionString
    containerImage: containerImage
    llmBaseUrl: llmBaseUrl
    llmModel: llmModel
    llmFallbackBaseUrl: llmFallbackBaseUrl
    llmFallbackModel: llmFallbackModel
    mockLlm: mockLlm
    bindLlmApiKey: enableLlmApiKeySecret || !empty(llmApiKey)
    bindLlmFallbackApiKey: enableLlmFallbackApiKeySecret || !empty(llmFallbackApiKey)
    bindUpstashRedisRestUrl: enableUpstashRedisRestUrlSecret || !empty(upstashRedisRestUrl)
    bindUpstashRedisRestToken: enableUpstashRedisRestTokenSecret || !empty(upstashRedisRestToken)
    bindOwnerAccessCode: enableOwnerAccessCodeSecret || !empty(ownerAccessCode)
    bindAccessCodes: enableAccessCodesSecret || !empty(accessCodes)
    tags: tags
  }
}

output resourceGroupName string = rg.name
output managedIdentityName string = managedIdentity.outputs.name
output managedIdentityPrincipalId string = managedIdentity.outputs.principalId
output logAnalyticsWorkspaceName string = logAnalytics.outputs.name
output appInsightsName string = appInsights.outputs.name
output keyVaultName string = keyVault.outputs.name
output keyVaultUri string = keyVault.outputs.vaultUri
output containerRegistryName string = containerRegistry.outputs.name
output containerRegistryLoginServer string = containerRegistry.outputs.loginServer
output containerAppsEnvironmentName string = containerAppsEnvironment.outputs.name
output containerAppName string = containerApp.outputs.name
output containerAppFqdn string = containerApp.outputs.fqdn
output containerAppUrl string = containerApp.outputs.url
