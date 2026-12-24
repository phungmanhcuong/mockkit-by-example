// One late invoice of one customer. A test says what is different: values={"days": 14, "language": "de"}
local shop = import 'shop.libsonnet';

function(days=3, language='en', mail=true, letter=0, status='OPEN', ses={ response: { MessageId: 'm-1' } })
  shop.world(
    invoices=[shop.invoice('i-1', days, letter=letter, status=status)],
    customers=[shop.customer('ann', language, mail)],
    ses=ses,
  )
