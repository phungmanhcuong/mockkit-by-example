local letters = 'abcde';
{
  env: { AWS_DEFAULT_REGION: 'us-east-1', PRICES_TABLE: 'prices' },
  resources: {
    tables: { prices: [{ pk: letters[i], cents: 100 * (i + 1) } for i in std.range(0, std.length(letters) - 1)] },
  },
}
