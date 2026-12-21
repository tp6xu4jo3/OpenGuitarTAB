"""Required song and arrangement names, shared by export and project files."""
import unicodedata
import re


def export_filename(document, extension):
    def clean(value):
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .') or 'OpenGuitarTAB'
    name=document.get('name') or document.get('title') or 'OpenGuitarTAB'
    label=((document.get('artist') or '').strip() or '未填作者') if extension=='ogtab' else document.get('arrangementName') or name
    return f"{clean(name)}-{clean(label)}.{extension}"


def required_name(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 300:
        raise ValueError(f'{label}必填，且不可超過300字。')
    return unicodedata.normalize('NFC', value.strip())


def ensure(document):
    name = required_name(document.get('name', document.get('title')), '曲名')
    arrangement = required_name(document.get('arrangementName', name), '譜名')
    document.update(name=name, title=name, arrangementName=arrangement)
    document.pop('workId', None)
    document.pop('arrangementId', None)
    return document
