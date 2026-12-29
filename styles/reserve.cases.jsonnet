// STYLE 5, no Python at all: each case is an event, a mock file and the answer. This one is in Jsonnet, so a new case is
// one more line in the table; `tests/read_order.cases.json` shows the same in plain JSON.
local cases = [
  { name: 'goods are reserved', sku: 'kettle', qty: 2, mocks: 'mocks/reserved.json', status: 202, says: { status: 'reserved' } },
  { name: 'not enough in stock', sku: 'kettle', qty: 50, mocks: 'mocks/sold_out.json', status: 409, says: { 'error': 'not enough in stock' } },
];

{
  lambda: 'reserve:handler',
  path: ['.'],
  cases: [
    {
      name: c.name,
      event: { body: std.manifestJsonMinified({ sku: c.sku, qty: c.qty }) },
      mocks: c.mocks,
      output: { statusCode: c.status, body: { '$json': c.says } },
    }
    for c in cases
  ],
}
