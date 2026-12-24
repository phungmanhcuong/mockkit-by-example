// 120 invoices, two for each customer, in three pages. The list is written once and used twice: as the content of the
// table, and as the pages that Query answers.
local shop = import 'shop.libsonnet';

function(count=120, size=50, ses={ response: { MessageId: 'm-1' } })
  local customer(n) = 'c-%d' % std.floor((n + 1) / 2);
  local invoices = [shop.invoice('i-%03d' % n, days=5, customer=customer(n), cents=100 * n) for n in std.range(1, count)];
  shop.world(invoices, [shop.customer(name) for name in std.set([i.customer for i in invoices])], ses)
  + { aws+: shop.pages(invoices, size) }
