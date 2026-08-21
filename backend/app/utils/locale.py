import json
import os
import threading
from contextlib import contextmanager
from flask import request, has_request_context

_thread_local = threading.local()

_locales_dir = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'locales')

# Load language registry
with open(os.path.join(_locales_dir, 'languages.json'), 'r', encoding='utf-8') as f:
    _languages = json.load(f)

# Load translation files
_translations = {}
for filename in os.listdir(_locales_dir):
    if filename.endswith('.json') and filename != 'languages.json':
        locale_name = filename[:-5]
        with open(os.path.join(_locales_dir, filename), 'r', encoding='utf-8') as f:
            _translations[locale_name] = json.load(f)


def normalize_locale(locale: str, default: str = 'zh') -> str:
    """将语言代码收敛到系统支持的值，避免脏数据扩散。"""
    return locale if locale in _translations else default


def set_locale(locale: str):
    """Set locale for current thread. Call at the start of background threads."""
    _thread_local.locale = normalize_locale(locale)


@contextmanager
def locale_context(locale: str):
    """在当前执行范围内临时指定内容语言，并在结束后恢复。"""
    had_previous = hasattr(_thread_local, 'override_locale')
    previous = getattr(_thread_local, 'override_locale', None)
    _thread_local.override_locale = normalize_locale(locale)
    try:
        yield
    finally:
        if had_previous:
            _thread_local.override_locale = previous
        elif hasattr(_thread_local, 'override_locale'):
            delattr(_thread_local, 'override_locale')


def get_locale() -> str:
    override_locale = getattr(_thread_local, 'override_locale', None)
    if override_locale:
        return normalize_locale(override_locale)
    if has_request_context():
        raw = request.headers.get('Accept-Language', 'zh')
        return normalize_locale(raw)
    return getattr(_thread_local, 'locale', 'zh')


def t(key: str, **kwargs) -> str:
    locale = get_locale()
    messages = _translations.get(locale, _translations.get('zh', {}))

    value = messages
    for part in key.split('.'):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            value = None
            break

    if value is None:
        value = _translations.get('zh', {})
        for part in key.split('.'):
            if isinstance(value, dict):
                value = value.get(part)
            else:
                value = None
                break

    if value is None:
        return key

    if kwargs:
        for k, v in kwargs.items():
            value = value.replace(f'{{{k}}}', str(v))

    return value


def get_language_instruction() -> str:
    locale = get_locale()
    lang_config = _languages.get(locale, _languages.get('zh', {}))
    return lang_config.get('llmInstruction', '请使用中文回答。')
