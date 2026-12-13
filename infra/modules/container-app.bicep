@description('Azure region for the Container App.')
param location string

@description('Name of the Container App.')
param containerAppName string

@description('Resource ID of the Container Apps Environment.')
param containerAppsEnvironmentId string

@description('Resource ID of the User-Assigned Managed Identity.')
param managedIdentityId string

@description('Login server of the Azure Container Registry.')
param acrLoginServer string

@description('Name of the Key Vault holding application secrets.')
param keyVaultName string

@description('Application Insights connection string (non-secret telemetry endpoint).')
param appInsightsConnectionString string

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

@description('Bind Key Vault secret llm-api-key to LLM_API_KEY in Phase 2.')
param bindLlmApiKey bool = false

@description('Bind Key Vault secret llm-fallback-api-key to LLM_FALLBACK_API_KEY in Phase 2.')
param bindLlmFallbackApiKey bool = false

@description('Bind Key Vault secret upstash-redis-rest-url to UPSTASH_REDIS_REST_URL in Phase 2.')
param bindUpstashRedisRestUrl bool = false

@description('Bind Key Vault secret upstash-redis-rest-token to UPSTASH_REDIS_REST_TOKEN in Phase 2.')
param bindUpstashRedisRestToken bool = false

@description('Bind Key Vault secret owner-access-code to OWNER_ACCESS_CODE in Phase 2.')
param bindOwnerAccessCode bool = false

@description('Bind Key Vault secret access-codes to ACCESS_CODES in Phase 2.')
param bindAccessCodes bool = false

@description('Resource tags applied to all resources.')
param tags object

var appPort = 8000
var isPlaceholder = containerImage == 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
var effectivePort = isPlaceholder ? 80 : appPort
var effectiveMockLlm = !empty(mockLlm) ? mockLlm : (bindLlmApiKey ? 'false' : 'true')

var kvSecrets = isPlaceholder ? [] : concat(
  bindLlmApiKey ? [
    {
      name: 'llm-api-key'
      #disable-next-line no-hardcoded-env-urls
      keyVaultUrl: 'https://${keyVaultName}.vault.azure.net/secrets/llm-api-key'
      identity: managedIdentityId
    }
  ] : [],
  bindLlmFallbackApiKey ? [
    {
      name: 'llm-fallback-api-key'
      #disable-next-line no-hardcoded-env-urls
      keyVaultUrl: 'https://${keyVaultName}.vault.azure.net/secrets/llm-fallback-api-key'
      identity: managedIdentityId
    }
  ] : [],
  bindUpstashRedisRestUrl ? [
    {
      name: 'upstash-redis-rest-url'
      #disable-next-line no-hardcoded-env-urls
      keyVaultUrl: 'https://${keyVaultName}.vault.azure.net/secrets/upstash-redis-rest-url'
      identity: managedIdentityId
    }
  ] : [],
  bindUpstashRedisRestToken ? [
    {
      name: 'upstash-redis-rest-token'
      #disable-next-line no-hardcoded-env-urls
      keyVaultUrl: 'https://${keyVaultName}.vault.azure.net/secrets/upstash-redis-rest-token'
      identity: managedIdentityId
    }
  ] : [],
  bindOwnerAccessCode ? [
    {
      name: 'owner-access-code'
      #disable-next-line no-hardcoded-env-urls
      keyVaultUrl: 'https://${keyVaultName}.vault.azure.net/secrets/owner-access-code'
      identity: managedIdentityId
    }
  ] : [],
  bindAccessCodes ? [
    {
      name: 'access-codes'
      #disable-next-line no-hardcoded-env-urls
      keyVaultUrl: 'https://${keyVaultName}.vault.azure.net/secrets/access-codes'
      identity: managedIdentityId
    }
  ] : []
)

var plainEnvVars = [
  { name: 'PORT', value: string(effectivePort) }
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsightsConnectionString }
  { name: 'LLM_BASE_URL', value: llmBaseUrl }
  { name: 'LLM_MODEL', value: llmModel }
  { name: 'LLM_FALLBACK_BASE_URL', value: llmFallbackBaseUrl }
  { name: 'LLM_FALLBACK_MODEL', value: llmFallbackModel }
  { name: 'MOCK_LLM', value: effectiveMockLlm }
  { name: 'MAX_FILE_MB', value: '30' }
  { name: 'MAX_PAGES', value: '30' }
  { name: 'MAX_CLAIMS', value: '25' }
  { name: 'AUDIT_CACHE_MAX_MB', value: '120' }
  { name: 'COMPARE_CACHE_MAX_MB', value: '60' }
  { name: 'DAILY_LIVE_LIMIT_PER_VISITOR', value: '3' }
  { name: 'DAILY_GLOBAL_LIVE_LIMIT', value: '50' }
  { name: 'DEMO_SAMPLES_USE_MOCK', value: 'true' }
  { name: 'FEEDBACK_EMIT_STDOUT', value: 'true' }
  { name: 'SHIPMAS_TRACKING_ENABLED', value: 'false' }
  { name: 'VISITOR_COUNTER_ENABLED', value: 'true' }
  { name: 'OFFLINE_PRIVACY_MODE', value: 'false' }
  { name: 'DISABLE_URL_FETCH', value: 'false' }
]

var secretEnvVars = isPlaceholder ? [] : concat(
  bindLlmApiKey ? [{ name: 'LLM_API_KEY', secretRef: 'llm-api-key' }] : [],
  bindLlmFallbackApiKey ? [{ name: 'LLM_FALLBACK_API_KEY', secretRef: 'llm-fallback-api-key' }] : [],
  bindUpstashRedisRestUrl ? [{ name: 'UPSTASH_REDIS_REST_URL', secretRef: 'upstash-redis-rest-url' }] : [],
  bindUpstashRedisRestToken ? [{ name: 'UPSTASH_REDIS_REST_TOKEN', secretRef: 'upstash-redis-rest-token' }] : [],
  bindOwnerAccessCode ? [{ name: 'OWNER_ACCESS_CODE', secretRef: 'owner-access-code' }] : [],
  bindAccessCodes ? [{ name: 'ACCESS_CODES', secretRef: 'access-codes' }] : []
)

resource containerApp 'Microsoft.App/containerApps@2026-07-01' = {
  name: containerAppName
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${managedIdentityId}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerAppsEnvironmentId
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: effectivePort
        allowInsecure: false
        transport: 'auto'
      }
      registries: isPlaceholder ? [] : [
        {
          server: acrLoginServer
          identity: managedIdentityId
        }
      ]
      secrets: kvSecrets
    }
    template: {
      containers: [
        {
          name: 'claimaudit'
          image: containerImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: concat(plainEnvVars, secretEnvVars)
          probes: isPlaceholder ? [] : [
            {
              type: 'Startup'
              httpGet: {
                path: '/api/health'
                port: appPort
                scheme: 'HTTP'
              }
              initialDelaySeconds: 5
              periodSeconds: 5
              timeoutSeconds: 5
              failureThreshold: 12
            }
            {
              type: 'Liveness'
              httpGet: {
                path: '/api/health'
                port: appPort
                scheme: 'HTTP'
              }
              initialDelaySeconds: 15
              periodSeconds: 30
              timeoutSeconds: 5
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/api/health'
                port: appPort
                scheme: 'HTTP'
              }
              initialDelaySeconds: 5
              periodSeconds: 10
              timeoutSeconds: 5
              failureThreshold: 3
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 3
        rules: [
          {
            name: 'http-scaling'
            http: {
              metadata: {
                concurrentRequests: '20'
              }
            }
          }
        ]
      }
    }
  }
}

output id string = containerApp.id
output name string = containerApp.name
output fqdn string = containerApp.properties.configuration.ingress.fqdn
output url string = 'https://${containerApp.properties.configuration.ingress.fqdn}'
