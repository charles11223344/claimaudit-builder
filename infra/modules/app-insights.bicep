@description('Azure region for Application Insights.')
param location string

@description('Name of the Application Insights component.')
param appInsightsName string

@description('Full ARM resource ID of the backing Log Analytics Workspace.')
param logAnalyticsWorkspaceId string

@description('Resource tags applied to all resources.')
param tags object

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  kind: 'web'
  tags: tags
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalyticsWorkspaceId
    RetentionInDays: 30
    IngestionMode: 'LogAnalytics'
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

output id string = appInsights.id
output name string = appInsights.name
output connectionString string = appInsights.properties.ConnectionString
