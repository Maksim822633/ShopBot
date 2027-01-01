import tempfile,unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from core import DB,ShopError,PRODUCTS,cart_fingerprint
from bot import Bot
class Fake:
    def __init__(self):self.messages=[];self.answers=[]
    def send(self,*v):self.messages.append(v)
    def answer(self,*v):self.answers.append(v)
class ShopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.now=1000
        self.db=DB(Path(self.temp.name)/'test.sqlite',999,clock=lambda:self.now)
    def tearDown(self):self.temp.cleanup()
    def stock(self,id):return next(p['stock'] for p in self.db.catalog() if p['id']==id)
    def order(self,chat=123,id=9,key='x',method='pickup'):
        self.db.adjust(chat,id,1);return self.db.checkout(chat,method,key)[0]
    def test_catalog_categories(self):
        self.assertEqual(len(self.db.catalog()),6)
        self.assertEqual(len(self.db.catalog('Аудио')),2)
    def test_cart_quantities_and_limits(self):
        for i in range(PRODUCTS[9]['stock']):self.db.adjust(123,9,1)
        with self.assertRaises(ShopError):self.db.adjust(123,9,1)
        self.db.adjust(123,9,-1);self.assertEqual(self.db.cart(123)[0]['qty'],9)
    def test_cart_isolated(self):
        self.db.adjust(123,9,1);self.assertEqual(self.db.cart(456),[])
    def test_cart_callback_idempotent(self):
        self.db.adjust(123,9,1,'123:query');self.db.adjust(123,9,1,'123:query')
        self.assertEqual(self.db.cart(123)[0]['qty'],1)
    def test_checkout_totals_and_idempotent(self):
        self.db.adjust(123,9,1);self.db.adjust(123,6,1);before=self.stock(9)
        o,ok=self.db.checkout(123,'delivery','x');self.assertTrue(ok)
        self.assertEqual(o['total'],5990+8990+490);self.assertEqual(self.stock(9),before-1)
        self.assertEqual(self.db.cart(123),[]);self.assertEqual(self.db.checkout(123,'delivery','x'),(o,False))
    def test_empty_and_bad_delivery(self):
        for method in ('pickup','unknown'):
            with self.assertRaises(ShopError):self.db.checkout(123,method,'x')
    def test_stale_review_rejected(self):
        self.db.adjust(123,9,1);review=cart_fingerprint([(9,1)])
        self.db.adjust(123,9,1)
        with self.assertRaises(ShopError):self.db.checkout(123,'pickup','x',review)
        self.assertEqual(self.stock(9),10);self.assertEqual(self.db.cart(123)[0]['qty'],2)
    def test_concurrent_last_item(self):
        for _ in range(self.stock(5)-1):self.db.stock_adjust(999,5,-1)
        for actor in (1,2):self.db.adjust(actor,5,1)
        def run(actor):
            try:return self.db.checkout(actor,'pickup','x')[1]
            except ShopError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(run,(1,2)))
        self.assertEqual(sum(r),1);self.assertEqual(self.stock(5),0)
    def test_stock_conflict_rollback(self):
        self.db.adjust(123,6,1);self.db.adjust(123,9,1)
        for _ in range(self.stock(6)):self.db.stock_adjust(999,6,-1)
        with self.assertRaises(ShopError):self.db.checkout(123,'pickup','x')
        self.assertEqual(self.stock(9),10);self.assertEqual(len(self.db.cart(123)),2)
    def test_cancel_restores_once(self):
        o=self.order();self.db.change(123,o['id'],'new','cancelled')
        self.assertEqual(self.stock(9),10)
        with self.assertRaises(ShopError):self.db.change(123,o['id'],'new','cancelled')
        self.assertEqual(self.stock(9),10)
    def test_permissions(self):
        o=self.order()
        with self.assertRaises(ShopError):self.db.change(456,o['id'],'new','cancelled')
        with self.assertRaises(ShopError):self.db.change(123,o['id'],'new','processing',True)
        with self.assertRaises(ShopError):self.db.stock_adjust(123,9,1)
        with self.assertRaises(ShopError):self.db.orders(123,True)
    def test_lifecycle_and_no_skip(self):
        o=self.order();i=o['id']
        with self.assertRaises(ShopError):self.db.change(999,i,'new','done',True)
        for a,b in [('new','processing'),('processing','ready'),('ready','done')]:self.db.change(999,i,a,b,True)
        with self.assertRaises(ShopError):self.db.change(999,i,'done','cancelled',True)
        self.assertEqual(self.stock(9),9)
    def test_persistence(self):
        self.order();self.db.set_offset(23);new=DB(self.db.path,999)
        self.assertEqual(new.offset(),23);self.assertEqual(new.orders(123)[0]['status'],'new')
    def test_outbox_retry(self):
        self.order();e=self.db.pending()[0];self.db.delivered(e['id'],False,retry=60);self.assertEqual(self.db.pending(),[])
        self.now+=61;self.assertEqual(len(self.db.pending()),1);self.db.delivered(e['id'],True);self.assertEqual(self.db.pending(),[])
    def test_mock_callbacks(self):
        self.db.adjust(123,9,1);fake=Fake();bot=Bot(self.db,fake);sig=cart_fingerprint([(9,1)])
        q={'id':'same','data':f'place:pickup:{sig}','from':{'id':123},'message':{'chat':{'id':123,'type':'private'},'message_id':7}}
        bot.handle({'callback_query':q});bot.handle({'callback_query':q})
        self.assertEqual(len(self.db.orders(123)),1);self.assertIn('Заказ принят',fake.messages[0][1]);self.assertIn('уже оформлен',fake.messages[1][1])
    def test_group_ignored(self):
        fake=Fake();Bot(self.db,fake).handle({'message':{'chat':{'id':123,'type':'group'},'from':{'id':123},'text':'/start'}});self.assertFalse(fake.messages)
if __name__=='__main__':unittest.main()
