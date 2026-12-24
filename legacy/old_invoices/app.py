# invoice job v2 (copied from job_new.py)      !!! do not touch before month end, ask Ben !!!
import boto3, datetime, json, os, time, uuid
import urllib3

ddb = boto3.resource('dynamodb')
s3 = boto3.client('s3')
http = urllib3.PoolManager()
TBL = os.environ['INVOICES_TABLE']
BUCKET = os.environ.get('REPORT_BUCKET', 'reports')
CUST = {}
last_error = None


def get_cust(id):
    if id not in CUST:
        CUST[id] = ddb.Table('customers').get_item(Key={'pk': id}).get('Item')
    return CUST[id]


def lambda_handler(event, context):
    global last_error
    res = {'ok': 0, 'skip': 0, 'err': 0, 'sum': 0}
    lines = []
    now = datetime.datetime.now()
    items = ddb.Table(TBL).scan()['Items']
    for i in items:
        try:
            if i['status'] == 'PAID' or i.get('hold'):
                res['skip'] = res['skip'] + 1
                continue
            c = get_cust(i['customer'])
            d = (now - datetime.datetime.strptime(i['due'], '%Y-%m-%d')).days
            fee = 0
            if d > 0:
                if c.get('vip'):
                    if d > 30:
                        fee = 5
                else:
                    if d > 60:
                        fee = float(i['amount']) * 0.1
                        if fee < 25:
                            fee = 25
                    elif d > 30:
                        fee = float(i['amount']) * 0.05
                        if fee < 10:
                            fee = 10
                    elif d > 7:
                        fee = 5
                if c['country'] == 'DE' and fee > 40:
                    fee = 40  # law!! see mail from 2019
            else:
                if not event.get('force'):
                    res['skip'] = res['skip'] + 1
                    continue
            total = float(i['amount']) + fee
            n = 0
            while True:
                n = n + 1
                r = http.request('POST', 'https://pay.oldbank.example/v1/charges',
                                 body=json.dumps({'ref': str(uuid.uuid4()), 'invoice': i['pk'], 'amount': round(total, 2)}),
                                 headers={'Content-Type': 'application/json'}, retries=False)
                if r.status == 503 and n < 3:
                    time.sleep(2)
                    continue
                break
            if r.status == 200:
                ddb.Table(TBL).update_item(Key={'pk': i['pk']}, UpdateExpression='SET #s = :s, fee = :f',
                                           ExpressionAttributeNames={'#s': 'status'},
                                           ExpressionAttributeValues={':s': 'PAID', ':f': str(fee)})
                res['ok'] = res['ok'] + 1
                res['sum'] = res['sum'] + total
                lines.append('%s;%s;%.2f' % (i['pk'], c['name'], total))
            else:
                res['err'] = res['err'] + 1
                last_error = r.status
        except Exception as e:
            print('ERROR', e)
            res['err'] = res['err'] + 1
            last_error = str(e)
    if lines:
        s3.put_object(Bucket=BUCKET, Key='invoices/' + now.strftime('%Y%m%d') + '.csv', Body='\n'.join(lines))
    res['last_error'] = last_error
    return res
