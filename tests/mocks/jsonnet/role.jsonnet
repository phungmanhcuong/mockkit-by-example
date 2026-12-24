local arn(table) = 'arn:aws:dynamodb:us-east-1:123456789012:table/' + table;

function(reads=['prices']) {
  Version: '2012-10-17',
  Statement: [{ Effect: 'Allow', Action: 'dynamodb:GetItem', Resource: [arn(table) for table in reads] }],
}
