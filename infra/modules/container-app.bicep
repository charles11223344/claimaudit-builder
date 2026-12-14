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

@description('Optional primary LLM API key resolved server-side from Key Vault via ARM parameter reference.')
@secure()
param llmApiKey string = ''

@description('Optional fallback LLM API key resolved server-side from Key Vault via ARM parameter reference.')
@secure()
param llmFallbackApiKey string = ''

@description('Optional Upstash Redis REST URL resolved server-side from Key Vault via ARM parameter reference.')
@secure()
param upstashRedisRestUrl string = ''

@description('Optional Upstash Redis REST token resolved server-side from Key Vault via ARM parameter reference.')
@secure()
param upstashRedisRestToken string = ''

@description('Optional owner access code resolved server-side from Key Vault via ARM parameter reference.')
@secure()
param ownerAccessCode string = ''

@description('Optional comma-separated access codes resolved server-side from Key Vault via ARM parameter reference.')
@secure()
param accessCodes string = ''

@description('Resource tags applied to all resources.')
param tags object

var appPort = 8000
var isPlaceholder = containerImage == 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'
var effectivePort = isPlaceholder ? 80 : appPort
var effectiveMockLlm = !empty(mockLlm) ? mockLlm : (!empty(llmApiKey) ? 'false' : 'true')

// Azure Container Apps Express environments do not support properties.configuration.secrets[].keyVaultUrl;
// secrets are resolved server-side from Azure Key Vault via ARM parameter references and stored encrypted on the app.
var appSecrets = isPlaceholder ? [] : concat(
  !empty(llmApiKey) ? [
    {
      name: 'llm-api-key'
      value: llmApiKey
    }
  ] : [],
  !empty(llmFallbackApiKey) ? [
    {
      name: 'llm-fallback-api-key'
      value: llmFallbackApiKey
    }
  ] : [],
  !empty(upstashRedisRestUrl) ? [
    {
      name: 'upstash-redis-rest-url'
      value: upstashRedisRestUrl
    }
  ] : [],
  !empty(upstashRedisRestToken) ? [
    {
      name: 'upstash-redis-rest-token'
      value: upstashRedisRestToken
    }
  ] : [],
  !empty(ownerAccessCode) ? [
    {
      name: 'owner-access-code'
      value: ownerAccessCode
    }
  ] : [],
  !empty(accessCodes) ? [
    {
      name: 'access-codes'
      value: accessCodes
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
  { name: 'DAILY_LIVE_LIMIT_PER_VISITOR', value: '10' }
  { name: 'DAILY_GLOBAL_LIVE_LIMIT', value: '50' }
  { name: 'DEMO_SAMPLES_USE_MOCK', value: 'true' }
  { name: 'FEEDBACK_EMIT_STDOUT', value: 'true' }
  { name: 'SHIPMAS_TRACKING_ENABLED', value: 'false' }
  { name: 'VISITOR_COUNTER_ENABLED', value: 'true' }
  { name: 'OFFLINE_PRIVACY_MODE', value: 'false' }
  { name: 'DISABLE_URL_FETCH', value: 'false' }
]

var secretEnvVars = isPlaceholder ? [] : concat(
  !empty(llmApiKey) ? [{ name: 'LLM_API_KEY', secretRef: 'llm-api-key' }] : [],
  !empty(llmFallbackApiKey) ? [{ name: 'LLM_FALLBACK_API_KEY', secretRef: 'llm-fallback-api-key' }] : [],
  !empty(upstashRedisRestUrl) ? [{ name: 'UPSTASH_REDIS_REST_URL', secretRef: 'upstash-redis-rest-url' }] : [],
  !empty(upstashRedisRestToken) ? [{ name: 'UPSTASH_REDIS_REST_TOKEN', secretRef: 'upstash-redis-rest-token' }] : [],
  !empty(ownerAccessCode) ? [{ name: 'OWNER_ACCESS_CODE', secretRef: 'owner-access-code' }] : [],
  !empty(accessCodes) ? [{ name: 'ACCESS_CODES', secretRef: 'access-codes' }] : []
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
      secrets: appSecrets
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
