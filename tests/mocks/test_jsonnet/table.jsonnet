// What all tests need. Region and table have one place.
local table = 'prices';
{
  env: { AWS_DEFAULT_REGION: 'us-east-1', PRICES_TABLE: table },
  resources: { tables: { [table]: [] } },
}
