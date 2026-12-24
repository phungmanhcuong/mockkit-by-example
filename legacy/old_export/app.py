#!/usr/bin/env python
# usage: app.py 2026-12-23
import csv
import io
import sys

import boto3

day = sys.argv[1]
s3 = boto3.client('s3')
ddb = boto3.client('dynamodb')

out = io.StringIO()
w = csv.writer(out, delimiter=';')
count = 0
start = None
while True:
    args = {'TableName': 'orders'}
    if start:
        args['ExclusiveStartKey'] = start
    page = ddb.scan(**args)
    for item in page['Items']:
        if item['day']['S'] != day:
            continue
        if 'cancelled' in item and item['cancelled']['BOOL']:
            continue
        w.writerow([item['pk']['S'], item['customer']['S'], item['cents']['N'].zfill(8)])
        count += 1
    start = page.get('LastEvaluatedKey')
    if not start:
        break

if count == 0:
    print('nothing to export for', day)
    sys.exit(3)

s3.put_object(Bucket='shop-export', Key=day.replace('-', '/') + '/orders.csv', Body=out.getvalue().encode('latin-1'))
print(count, 'orders exported')
