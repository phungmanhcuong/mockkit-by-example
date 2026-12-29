// One file for every way this can go. A test says what is different: values={"stock": "InternalServerError"}
//   uv run mockkit render styles/mocks/reserve.jsonnet --value queue=QueueDoesNotExist      shows what it becomes
local shop = import 'shop.libsonnet';

function(sku='kettle', qty=2, stock=null, queue=null) {
  env: shop.env,
  aws: [shop.change(sku, -qty, stock)]
       + (if stock == null then [shop.tell(sku, qty, queue)] else [])  // refused: nobody is told
       + (if queue != null then [shop.change(sku, qty)] else []),  // the queue is down: the goods go back
}
