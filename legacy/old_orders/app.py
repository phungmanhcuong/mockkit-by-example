"""The order manager. Everybody uses the one at the bottom of the file."""

import json
import smtplib
import time
import urllib.request

import pymysql


class Base:
    def __init__(self):
        self.db = pymysql.connect(host='db.shop.internal', user='shop', password='shop', database='shop')
        self.rates = json.loads(urllib.request.urlopen('http://rates.shop.internal/latest').read())
        self.started = time.time()

    def q(self, sql, *args):
        with self.db.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()


class OrderManager(Base):
    _instance = None

    @classmethod
    def get(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def place(self, customer, sku, qty, currency='EUR'):
        rows = self.q('SELECT cents, stock FROM products WHERE sku = %s', sku)
        if not rows:
            return 'unknown'
        cents, stock = rows[0]
        if stock < qty:
            self.mail('buying@shop.example', f'{sku} is short: {stock} left, {qty} wanted')
            return 'short'
        price = cents * qty
        if qty >= 10:
            price = price * 95 // 100
        if qty >= 100:
            price = price * 90 // 100
        if currency != 'EUR':
            price = int(price * self.rates[currency])
        self.q('UPDATE products SET stock = stock - %s WHERE sku = %s', qty, sku)
        self.q('INSERT INTO orders (customer, sku, qty, price, currency) VALUES (%s, %s, %s, %s, %s)',
               customer, sku, qty, price, currency)
        self.db.commit()
        return price

    def mail(self, to, text):
        s = smtplib.SMTP('mail.shop.internal')
        s.sendmail('shop@shop.example', to, text)
        s.quit()


def place_order(customer, sku, qty, currency='EUR'):
    return OrderManager.get().place(customer, sku, qty, currency)
