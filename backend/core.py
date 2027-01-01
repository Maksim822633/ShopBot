"""Transactional inventory, cart and order engine; no payment collection."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3,json,time,hashlib
PRODUCTS={p['id']:p for p in json.loads((Path(__file__).parent.parent/'dist/products.json').read_text(encoding='utf-8'))}
STATUS={'new':'Новый','processing':'В сборке','ready':'Готов к выдаче','done':'Выполнен','cancelled':'Отменён'}
NEXT={'new':'processing','processing':'ready','ready':'done'}
SHIPPING={'pickup':0,'delivery':490}
class ShopError(Exception):pass
class DB:
    def __init__(self,path,admin_id,clock=time.time):
        self.path=Path(path);self.admin_id=int(admin_id);self.clock=clock
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS product(id INTEGER PRIMARY KEY, stock INTEGER NOT NULL CHECK(stock>=0 AND stock<=9999));
            CREATE TABLE IF NOT EXISTS cart(chat INTEGER, product INTEGER, qty INTEGER NOT NULL CHECK(qty>0 AND qty<=9999), PRIMARY KEY(chat,product));
            CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT,chat INTEGER NOT NULL,status TEXT NOT NULL,delivery TEXT NOT NULL,shipping INTEGER NOT NULL,total INTEGER NOT NULL,request_key TEXT NOT NULL UNIQUE,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS lines(order_id INTEGER,product INTEGER,name TEXT NOT NULL,price INTEGER NOT NULL,qty INTEGER NOT NULL,PRIMARY KEY(order_id,product));
            CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT,event_key TEXT UNIQUE,chat INTEGER,text TEXT,sent INTEGER DEFAULT 0,attempts INTEGER DEFAULT 0,next_try REAL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS actions(key TEXT PRIMARY KEY);
            """)
            for p in PRODUCTS.values():c.execute('INSERT OR IGNORE INTO product VALUES(?,?)',(p['id'],p['stock']))
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.path,timeout=10);c.row_factory=sqlite3.Row
        try:
            with c:yield c
        finally:c.close()
    def admin(self,actor):
        if not self.admin_id or actor!=self.admin_id:raise ShopError('Доступно только администратору.')
    def catalog(self,category=None):
        with self.connect() as c:stock={r['id']:r['stock'] for r in c.execute('SELECT * FROM product')}
        return [{**p,'stock':stock[p['id']]} for p in PRODUCTS.values() if not category or p['cat']==category]
    def cart(self,chat):
        with self.connect() as c:
            return [{**PRODUCTS[r['product']],'qty':r['qty'],'stock':r['stock']} for r in c.execute('SELECT cart.*,product.stock FROM cart JOIN product ON product.id=cart.product WHERE cart.chat=? ORDER BY cart.product',(chat,))]
    def adjust(self,chat,id,delta,action=None):
        if id not in PRODUCTS or delta not in (1,-1):raise ShopError('Некорректный товар.')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if action and c.execute('SELECT 1 FROM actions WHERE key=?',(action,)).fetchone():return
            old=c.execute('SELECT qty FROM cart WHERE chat=? AND product=?',(chat,id)).fetchone()
            n=(old['qty'] if old else 0)+delta
            stock=c.execute('SELECT stock FROM product WHERE id=?',(id,)).fetchone()['stock']
            if n<0 or (delta>0 and n>stock):raise ShopError('Недостаточно товара на складе.')
            if n==0:c.execute('DELETE FROM cart WHERE chat=? AND product=?',(chat,id))
            else:c.execute('INSERT INTO cart VALUES(?,?,?) ON CONFLICT(chat,product) DO UPDATE SET qty=excluded.qty',(chat,id,n))
            if action:c.execute('INSERT INTO actions VALUES(?)',(action,))
    def _order(self,c,id):
        o=c.execute('SELECT * FROM orders WHERE id=?',(id,)).fetchone()
        if not o:raise ShopError('Заказ не найден.')
        return {**dict(o),'lines':[dict(r) for r in c.execute('SELECT product,name,price,qty FROM lines WHERE order_id=? ORDER BY product',(id,))]}
    def queue(self,c,key,chat,text):
        if chat:c.execute('INSERT OR IGNORE INTO outbox(event_key,chat,text) VALUES(?,?,?)',(key,chat,text))
    def checkout(self,chat,delivery,request_key,expected=None):
        if delivery not in SHIPPING:raise ShopError('Неизвестный способ получения.')
        key=f'{chat}:{request_key}'
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            prev=c.execute('SELECT id FROM orders WHERE request_key=? AND chat=?',(key,chat)).fetchone()
            if prev:return self._order(c,prev['id']),False
            rows=c.execute('SELECT cart.*,product.stock FROM cart JOIN product ON product.id=cart.product WHERE cart.chat=?',(chat,)).fetchall()
            if not rows:raise ShopError('Корзина пуста.')
            if expected is not None and cart_fingerprint([(r['product'],r['qty']) for r in rows])!=expected:raise ShopError('Корзина изменилась. Проверьте сумму заново.')
            if any(r['qty']>r['stock'] for r in rows):raise ShopError('Остаток изменился. Проверьте корзину.')
            total=sum(PRODUCTS[r['product']]['price']*r['qty'] for r in rows)+SHIPPING[delivery]
            cur=c.execute("INSERT INTO orders(chat,status,delivery,shipping,total,request_key,created) VALUES(?,'new',?,?,?,?,?)",(chat,delivery,SHIPPING[delivery],total,key,self.clock()))
            id=cur.lastrowid
            for r in rows:
                p=PRODUCTS[r['product']]
                c.execute('UPDATE product SET stock=stock-? WHERE id=?',(r['qty'],p['id']))
                c.execute('INSERT INTO lines VALUES(?,?,?,?,?)',(id,p['id'],p['name'],p['price'],r['qty']))
            c.execute('DELETE FROM cart WHERE chat=?',(chat,))
            o=self._order(c,id)
            self.queue(c,f'new:{id}',self.admin_id,'Новый заказ:\n'+summary(o))
            return o,True
    def orders(self,actor,as_admin=False):
        if as_admin:self.admin(actor)
        with self.connect() as c:
            if as_admin:rows=c.execute('SELECT id FROM orders ORDER BY id DESC LIMIT 20').fetchall()
            else:rows=c.execute('SELECT id FROM orders WHERE chat=? ORDER BY id DESC LIMIT 20',(actor,)).fetchall()
            return [self._order(c,r['id']) for r in rows]
    def change(self,actor,id,expected,new,as_admin=False):
        if as_admin:self.admin(actor)
        elif not (expected=='new' and new=='cancelled'):raise ShopError('Отмена доступна только для нового заказа.')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');o=self._order(c,id)
            if not as_admin and o['chat']!=actor:raise ShopError('Заказ не найден.')
            if o['status']!=expected or expected not in NEXT or new not in (NEXT[expected],'cancelled'):
                raise ShopError('Статус изменился или действие недоступно.')
            if new=='cancelled':
                for l in o['lines']:
                    stock=c.execute('SELECT stock FROM product WHERE id=?',(l['product'],)).fetchone()['stock']
                    if stock+l['qty']>9999:raise ShopError('Остаток переполнен. Сначала уменьшите остаток.')
                    c.execute('UPDATE product SET stock=stock+? WHERE id=?',(l['qty'],l['product']))
            c.execute('UPDATE orders SET status=? WHERE id=?',(new,id));o['status']=new
            self.queue(c,f'status:{id}:{new}',o['chat'] if as_admin else self.admin_id,'Статус заказа обновлён:\n'+summary(o))
            return o
    def stock_adjust(self,actor,id,delta,action=None):
        self.admin(actor)
        if id not in PRODUCTS or delta not in (-1,1):raise ShopError('Некорректное изменение.')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if action and c.execute('SELECT 1 FROM actions WHERE key=?',(action,)).fetchone():return
            old=c.execute('SELECT stock FROM product WHERE id=?',(id,)).fetchone()['stock']
            if not 0<=old+delta<=9999:raise ShopError('Недопустимый остаток.')
            c.execute('UPDATE product SET stock=stock+? WHERE id=?',(delta,id))
            if action:c.execute('INSERT INTO actions VALUES(?)',(action,))
    def pending(self):
        with self.connect() as c:return [dict(r) for r in c.execute('SELECT * FROM outbox WHERE sent=0 AND next_try<=? ORDER BY id LIMIT 20',(self.clock(),))]
    def delivered(self,id,ok,permanent=False,retry=None):
        with self.connect() as c:
            r=c.execute('SELECT attempts FROM outbox WHERE id=?',(id,)).fetchone()
            if not r:return
            if ok or permanent:c.execute('UPDATE outbox SET sent=1,attempts=attempts+1 WHERE id=?',(id,))
            else:c.execute('UPDATE outbox SET attempts=attempts+1,next_try=? WHERE id=?',(self.clock()+max(5,min(3600,int(retry or 5*2**min(10,r['attempts'])))),id))
    def offset(self):
        with self.connect() as c:
            r=c.execute("SELECT value FROM settings WHERE key='offset'").fetchone()
            return int(r['value']) if r else 0
    def set_offset(self,v):
        with self.connect() as c:c.execute("INSERT INTO settings VALUES('offset',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(v),))
def cart_fingerprint(items):
    return hashlib.sha256(json.dumps(sorted(items),separators=(',',':')).encode()).hexdigest()[:20]
def money(n):return f'{n:,}'.replace(',',' ')+' ₽'
def summary(o):
    return f"SB-{o['id']:04d} · {STATUS[o['status']]}\n"+'\n'.join(f"{r['name']} × {r['qty']} — {money(r['price']*r['qty'])}" for r in o['lines'])+f"\nПолучение: {'доставка' if o['delivery']=='delivery' else 'самовывоз'}\nИтого: {money(o['total'])}"
