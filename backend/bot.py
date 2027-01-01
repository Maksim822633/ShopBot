"""ShopBot Telegram adapter. Local test/demonstration; no payments."""
import os,sys,time
from core import DB,ShopError,PRODUCTS,STATUS,NEXT,SHIPPING,summary,money,cart_fingerprint
from telegram_api import Telegram,APIError,btn,rows
CATEGORIES=list(dict.fromkeys(p['cat'] for p in PRODUCTS.values()))
class Bot:
    def __init__(self,db,api):self.db=db;self.api=api
    def home(self,chat):
        m=[[btn('Каталог','catalog')],[btn('Корзина','cart'),btn('Мои заказы','orders')]]
        if chat==self.db.admin_id:m.append([btn('Панель продавца','admin')])
        self.api.send(chat,'ShopBot — магазин техники. Выберите раздел. Товары и цены демонстрационные, оплата не проводится.',m)
    def catalog(self,chat,index=None):
        cat=CATEGORIES[index] if index is not None and 0<=index<len(CATEGORIES) else None
        ps=self.db.catalog(cat)
        hdr=[[btn(c,f'cat:{i}') for i,c in enumerate(CATEGORIES[:2])],[btn(c,f'cat:{i}') for i,c in enumerate(CATEGORIES[2:],2)]]
        self.api.send(chat,'Каталог · '+(cat or 'все товары'),hdr+[[btn('Все товары','catalog')]])
        for p in ps:
            self.api.send(chat,f"{p['name']} · {money(p['price'])}\n{p['short']}\nВ наличии: {p['stock']}",[[btn('В корзину',f"add:{p['id']}")]] if p['stock'] else None)
        self.api.send(chat,'Выберите действие.',[[btn('Корзина','cart'),btn('Меню','home')]])
    def cart(self,chat):
        items=self.db.cart(chat)
        if not items:self.api.send(chat,'Корзина пуста.',[[btn('Каталог','catalog')]]);return
        for p in items:
            self.api.send(chat,f"{p['name']} × {p['qty']} · {money(p['price']*p['qty'])}",[[btn('−',f"minus:{p['id']}"),btn('+',f"add:{p['id']}")]])
        total=sum(p['price']*p['qty'] for p in items)
        self.api.send(chat,'Товары: '+money(total),[[btn('Оформить заказ','checkout')],[btn('Каталог','catalog')]])
    def checkout(self,chat):
        items=self.db.cart(chat)
        if not items:raise ShopError('Корзина пуста.')
        self.api.send(chat,'Выберите способ получения. Демо без оплаты.',[[btn('Самовывоз · 0 ₽','preview:pickup')],[btn('Доставка · 490 ₽','preview:delivery')],[btn('Назад','cart')]])
    def preview(self,chat,method):
        items=self.db.cart(chat)
        if method not in SHIPPING or not items:raise ShopError('Корзина пуста или способ недоступен.')
        if any(p['qty']>p['stock'] for p in items):raise ShopError('Остатки изменились, проверьте корзину.')
        total=sum(p['price']*p['qty'] for p in items)+SHIPPING[method]
        signature=cart_fingerprint([(p['id'],p['qty']) for p in items])
        self.api.send(chat,'Итого: '+money(total)+'\nПодтвердите тестовый заказ. Деньги не списываются.',[[btn('Подтвердить',f'place:{method}:{signature}')],[btn('Назад','cart')]])
    def orders(self,chat,admin=False):
        items=self.db.orders(chat,admin)
        if not items:self.api.send(chat,'Заказов пока нет.',[[btn('Меню','home')]]);return
        for o in items:
            actions=[]
            if admin and o['status'] in NEXT:actions=[[btn({'new':'Принять','processing':'Собран','ready':'Выдан'}[o['status']],f"next:{o['id']}:{o['status']}"),btn('Отменить',f"cancelq:{o['id']}:{o['status']}")]]
            elif not admin and o['status']=='new':actions=[[btn('Отменить',f"ownq:{o['id']}")]]
            self.api.send(chat,summary(o),actions)
        self.api.send(chat,'Выберите действие.',[[btn('Меню','home')]])
    def admin(self,chat):
        self.db.admin(chat);self.api.send(chat,'Панель продавца',[[btn('Заказы','adminorders')],[btn('Остатки','stock')],[btn('Меню','home')]])
    def stock(self,chat):
        self.db.admin(chat)
        for p in self.db.catalog():
            self.api.send(chat,f"{p['name']} — доступно {p['stock']}",[[btn('−',f"stockminus:{p['id']}"),btn('+',f"stockadd:{p['id']}")]])
    def handle(self,update):
        m=update.get('message') or (update.get('callback_query',{}).get('message') or {})
        q=update.get('callback_query');actor=(q or m).get('from',{}).get('id');chat=m.get('chat',{})
        if not actor or actor!=chat.get('id') or chat.get('type')!='private':
            if q:self.api.answer(q['id'],'Личный чат с ботом.')
            return
        try:
            if not q:
                cmd=(m.get('text','').strip().split() or [''])[0].split('@')[0]
                if cmd=='/catalog':self.catalog(actor)
                elif cmd=='/cart':self.cart(actor)
                elif cmd=='/orders':self.orders(actor)
                elif cmd=='/admin':self.admin(actor)
                else:self.home(actor)
                return
            self.api.answer(q['id']);parts=q.get('data','').split(':');op=parts[0];key=f"{actor}:{q['id']}"
            if op=='home':self.home(actor)
            elif op=='catalog':self.catalog(actor)
            elif op=='cat' and len(parts)==2:self.catalog(actor,int(parts[1]))
            elif op in ('add','minus') and len(parts)==2:self.db.adjust(actor,int(parts[1]),1 if op=='add' else -1,key);self.cart(actor)
            elif op=='cart':self.cart(actor)
            elif op=='checkout':self.checkout(actor)
            elif op=='preview' and len(parts)==2:self.preview(actor,parts[1])
            elif op=='place' and len(parts)==3:
                o,new=self.db.checkout(actor,parts[1],f"{m.get('message_id')}:{q.get('data')}",parts[2])
                self.api.send(actor,('Заказ принят!\n' if new else 'Заказ уже оформлен.\n')+summary(o),[[btn('Мои заказы','orders')]])
            elif op=='orders':self.orders(actor)
            elif op=='admin':self.admin(actor)
            elif op=='adminorders':self.orders(actor,True)
            elif op=='stock':self.stock(actor)
            elif op in ('stockadd','stockminus') and len(parts)==2:self.db.stock_adjust(actor,int(parts[1]),1 if op=='stockadd' else -1,key);self.stock(actor)
            elif op=='next' and len(parts)==3 and parts[2] in NEXT:
                o=self.db.change(actor,int(parts[1]),parts[2],NEXT[parts[2]],True);self.api.send(actor,summary(o),[[btn('К заказам','adminorders')]])
            elif op=='cancelq' and len(parts)==3:
                self.db.admin(actor);self.api.send(actor,'Подтвердить отмену?',[[btn('Да, вернуть товар на склад',f'cancel:{parts[1]}:{parts[2]}'),btn('Нет','adminorders')]])
            elif op=='cancel' and len(parts)==3:
                o=self.db.change(actor,int(parts[1]),parts[2],'cancelled',True);self.api.send(actor,summary(o),[[btn('К заказам','adminorders')]])
            elif op=='ownq' and len(parts)==2:self.api.send(actor,'Отменить заказ?',[[btn('Да',f'own:{parts[1]}'),btn('Нет','orders')]])
            elif op=='own' and len(parts)==2:
                o=self.db.change(actor,int(parts[1]),'new','cancelled');self.api.send(actor,summary(o),[[btn('Мои заказы','orders')]])
            else:raise ShopError('Кнопка устарела. Начните заново.')
        except (ShopError,ValueError) as e:
            self.api.send(actor,str(e) if isinstance(e,ShopError) else 'Некорректная команда.',[[btn('Меню','home')]])
    def flush(self):
        for e in self.db.pending():
            try:self.api.send(e['chat'],e['text'])
            except APIError as err:self.db.delivered(e['id'],False,err.code in (400,403),err.retry_after)
            else:self.db.delivered(e['id'],True)
    def run(self):
        offset=self.db.offset();print('ShopBot запущен. Ctrl+C для остановки.')
        while True:
            try:
                self.flush()
                for u in self.api.call('getUpdates',offset=offset,timeout=20,allowed_updates=['message','callback_query']) or []:
                    try:self.handle(u)
                    except APIError as e:
                        if e.code not in (400,403):raise
                    offset=u['update_id']+1;self.db.set_offset(offset)
            except APIError as e:
                if e.code in (401,409):print('Проверьте токен или остановите другой экземпляр бота.');return
                time.sleep(max(5,min(120,e.retry_after or 5)))
def main():
    try:
        admin=int(os.getenv('ADMIN_ID','0'))
        if admin<=0:raise ValueError()
        api=Telegram(os.getenv('BOT_TOKEN',''))
    except ValueError:print('Задайте собственные BOT_TOKEN и ADMIN_ID.',file=sys.stderr);return 2
    try:Bot(DB(os.getenv('SHOP_DB','shop.sqlite3'),admin),api).run()
    except KeyboardInterrupt:print('ShopBot остановлен.')
    return 0
if __name__=='__main__':raise SystemExit(main())
