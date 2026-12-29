// A hundred products from one line: p-1 has 1 piece, p-2 has 2, ... The table and the queue work, moto holds them.
local shop = import 'shop.libsonnet';

{
  env: shop.env,
  resources: {
    tables: { stock: { key: 'sku', items: [{ sku: 'p-%d' % n, qty: n } for n in std.range(1, 100)] } },
    queues: ['packing'],
  },
}
