"""Telegram Bot API transport: own BotFather token required."""
import re,json,urllib.request,urllib.error
class APIError(Exception):
    def __init__(self,code=0,retry_after=None):
        super().__init__('Telegram API request failed.')
        self.code=code;self.retry_after=retry_after

class Telegram:
    def __init__(self,token):
        if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}',token):
            raise ValueError('Укажите корректный BOT_TOKEN.')
        self.base='https://api.telegram.org/bot'+token+'/'
    def call(self,method,**payload):
        req=urllib.request.Request(self.base+method, data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'},method='POST')
        try:
            with urllib.request.urlopen(req,timeout=int(payload.get('timeout',0))+15) as result:
                data=json.load(result)
        except urllib.error.HTTPError as e:
            try: data=json.load(e)
            except Exception: data={}
            raise APIError(int(data.get('error_code',e.code)),data.get('parameters',{}).get('retry_after')) from None
        except (OSError,ValueError):
            raise APIError() from None
        if not data.get('ok'):
            raise APIError(int(data.get('error_code',0)),data.get('parameters',{}).get('retry_after'))
        return data.get('result')
    def send(self,chat,text,rows=None):
        p={'chat_id':chat,'text':text}
        if rows:p['reply_markup']={'inline_keyboard':rows}
        return self.call('sendMessage',**p)
    def answer(self,id,text=None):
        p={'callback_query_id':id}
        if text:p['text']=text
        return self.call('answerCallbackQuery',**p)

def btn(text,data):return {'text':text,'callback_data':data}
def rows(items,n=2):return [items[i:i+n] for i in range(0,len(items),n)]

