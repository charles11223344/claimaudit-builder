@description('Azure region for Key Vault.')
param location string

@description('Name of the Key Vault.')
param kvName string

@description('Resource tags applied to all resources.')
param tags object

@description('Set true only when seeding secrets directly via Bicep parameters instead of reading existing Key Vault secrets via ARM parameter references.')
param writeSecretsToKeyVault bool = false

@description('Optional primary LLM API key stored as Key Vault secret llm-api-key. Leave empty to skip or preserve existing secret.')
@secure()
param llmApiKey string = ''

@description('Optional fallback LLM API key stored as Key Vault secret llm-fallback-api-key. Leave empty to skip or preserve existing secret.')
@secure()
param llmFallbackApiKey string = ''

@description('Optional Upstash Redis REST URL stored as Key Vault secret upstash-redis-rest-url. Leave empty to skip or preserve existing secret.')
@secure()
param upstashRedisRestUrl string = ''

@description('Optional Upstash Redis REST token stored as Key Vault secret upstash-redis-rest-token. Leave empty to skip or preserve existing secret.')
@secure()
param upstashRedisRestToken string = ''

@description('Optional owner unlock code stored as Key Vault secret owner-access-code. Leave empty to skip or preserve existing secret.')
@secure()
param ownerAccessCode string = ''

@description('Optional comma-separated access codes stored as Key Vault secret access-codes. Leave empty to skip or preserve existing secret.')
@secure()
param accessCodes string = ''

resource kv 'Microsoft.KeyVault/vaults@2026-05-15' = {
  name: kvName
  location: location
  tags: tags
  properties: {
    sku: {
      family: 'A'
      name: 'standard'
    }
    tenantId: subscription().tenantId
    enableRbacAuthorization: true
    enabledForTemplateDeployment: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    networkAcls: {
      defaultAction: 'Allow'
      bypass: 'AzureServices'
    }
  }
}

resource llmApiKeySecret 'Microsoft.KeyVault/vaults/secrets@2026-05-15' = if (writeSecretsToKeyVault && !empty(llmApiKey)) {
  parent: kv
  name: 'llm-api-key'
  tags: tags
  properties: {
    value: llmApiKey
  }
}

resource llmFallbackApiKeySecret 'Microsoft.KeyVault/vaults/secrets@2026-05-15' = if (writeSecretsToKeyVault && !empty(llmFallbackApiKey)) {
  parent: kv
  name: 'llm-fallback-api-key'
  tags: tags
  properties: {
    value: llmFallbackApiKey
  }
}

resource upstashRedisRestUrlSecret 'Microsoft.KeyVault/vaults/secrets@2026-05-15' = if (writeSecretsToKeyVault && !empty(upstashRedisRestUrl)) {
  parent: kv
  name: 'upstash-redis-rest-url'
  tags: tags
  properties: {
    value: upstashRedisRestUrl
  }
}

resource upstashRedisRestTokenSecret 'Microsoft.KeyVault/vaults/secrets@2026-05-15' = if (writeSecretsToKeyVault && !empty(upstashRedisRestToken)) {
  parent: kv
  name: 'upstash-redis-rest-token'
  tags: tags
  properties: {
    value: upstashRedisRestToken
  }
}

resource ownerAccessCodeSecret 'Microsoft.KeyVault/vaults/secrets@2026-05-15' = if (writeSecretsToKeyVault && !empty(ownerAccessCode)) {
  parent: kv
  name: 'owner-access-code'
  tags: tags
  properties: {
    value: ownerAccessCode
  }
}

resource accessCodesSecret 'Microsoft.KeyVault/vaults/secrets@2026-05-15' = if (writeSecretsToKeyVault && !empty(accessCodes)) {
  parent: kv
  name: 'access-codes'
  tags: tags
  properties: {
    value: accessCodes
  }
}

output id string = kv.id
output name string = kv.name
output vaultUri string = kv.properties.vaultUri
