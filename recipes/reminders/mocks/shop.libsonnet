// Small functions that the mock files share. Each argument has a default, so a file says only what matters to it.
{
  // The tests run on 2026-12-31. Jsonnet has no calendar, and up to 60 days back this is enough.
  daysAgo(n):: if n < 31 then '2026-12-%02d' % (31 - n) else '2026-11-%02d' % (61 - n),

  invoice(pk, days, customer='ann', status='OPEN', cents=4200, letter=0):: {
    pk: pk,
    due: $.daysAgo(days),
    customer: customer,
    status: status,
    cents: cents,
    [if letter > 0 then 'letter']: letter,
  },

  // Who wants no e-mail has no address: `mail=false`.
  customer(pk, language='en', mail=true):: {
    pk: pk,
    language: language,
    [if mail then 'mail']: pk + '@mail.example',
  },

  // The tables, and what the e-mail service answers. `ses=null`: the test answers for it.
  world(invoices, customers, ses={ response: { MessageId: 'm-1' } }):: {
    env: {
      AWS_DEFAULT_REGION: 'us-east-1',
      INVOICES_TABLE: 'invoices',
      CUSTOMERS_TABLE: 'customers',
      SENDER: 'billing@shop.example',
    },
    resources: {
      tables: {
        invoices: { gsi: { 'by-status': { key: 'status', sort: 'due' } }, items: invoices },
        customers: customers,
      },
    },
    aws: if ses == null then [] else [{ service: 'sesv2', operation: 'SendEmail', lenient: true } + ses],
  },

  // The answers to Query, one for each page. Every page but the last names its last item, and the next call must
  // start exactly there. By hand this is where mistakes happen.
  pages(items, size):: [
    local end = std.min(from + size, std.length(items));
    local key(n) = { [name]: items[n][name] for name in ['pk', 'status', 'due'] };
    {
      service: 'dynamodb',
      operation: 'Query',
      plain: true,
      match: { ExclusiveStartKey: if from == 0 then { '$exists': false } else key(from - 1) },
      response: { Items: items[from:end], [if end < std.length(items) then 'LastEvaluatedKey']: key(end - 1) },
    }
    for from in std.range(0, std.length(items) - 1)
    if from % size == 0
  ],
}
