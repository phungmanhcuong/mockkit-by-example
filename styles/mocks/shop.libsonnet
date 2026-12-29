// What the Jsonnet files share. Each name stands here once: region, table and queue.
local region = 'us-east-1', table = 'stock';
local queue = 'https://sqs.%s.amazonaws.com/123456789012/packing' % region;

{
  env: { AWS_DEFAULT_REGION: region, STOCK_TABLE: table, PACKING_QUEUE: queue },

  // The answer to one write: `change('kettle', -2)` takes two. `refused='InternalServerError'`: AWS says no.
  change(sku, by, refused=null):: {
    service: 'dynamodb',
    operation: 'UpdateItem',
    plain: true,
    match: { TableName: table, Key: { sku: sku }, ExpressionAttributeValues: { ':by': by } },
  } + $.says({}, refused),

  // The answer to the message for the packing team.
  tell(sku, qty, refused=null):: {
    service: 'sqs',
    operation: 'SendMessage',
    match: { QueueUrl: queue, MessageBody: { '$json': { sku: sku, qty: qty } } },
  } + $.says({ MessageId: 'm-1' }, refused),

  says(response, refused)::
    if refused == null then { response: response } else { 'error': { code: refused, message: refused } },
}
