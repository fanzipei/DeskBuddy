"""Explicit text-note routing; untagged messages and attachments stay in the calendar."""
import re


def note_envelope(login, message):
    if (message.get('from_user_id') != login.get('ilink_user_id') or message.get('message_type') != 1
            or message.get('group_id') or message.get('delete_time_ms') or message.get('message_state') == 1):
        return None
    items=message.get('item_list',[])
    if not items or any(not isinstance(item,dict) or item.get('type')!=1 or
            not isinstance(item.get('text_item',{}).get('text'),str) for item in items):
        return None
    text='\n'.join(item['text_item']['text'] for item in items).strip()
    match=re.match(r'^(?:便签|小伴侣)(?:[：:]|\s+)|^/(?:便签|note)(?:[：:]|\s+)',text,re.IGNORECASE)
    if not match:return None
    # The note consumer needs no reply context, bot token or calendar session.
    proof={key:value for key,value in message.items() if key in ('message_id','client_id','seq',
        'from_user_id','message_type','message_state','create_time_ms','item_list')}
    return {'version':1,'owner':login['ilink_user_id'],'message':proof,'note_text':text[match.end():].strip()}
