"""Receive recording links from the configured Telegram private chat."""
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

from .supported_urls import PLATFORM_HOSTS
from .telegram_menu import TelegramMenu

URL_PATTERN = re.compile(r'https?://[^\s<>"\',，。！？、；：）】》]+', re.IGNORECASE)
TRAILING_PUNCTUATION = '.,!?;:)]}，。！？、；：）】》'


def extract_urls(message):
    """Extract visible URLs and Telegram text-link targets."""
    text = message.get('text') or message.get('caption') or ''
    urls = [match.group().rstrip(TRAILING_PUNCTUATION) for match in URL_PATTERN.finditer(text)]
    for entity in message.get('entities', []) + message.get('caption_entities', []):
        if entity.get('type') == 'text_link' and entity.get('url'):
            urls.append(entity['url'])
    return list(dict.fromkeys(urls))


def supported_url(url):
    """Apply the same host and direct-stream rules used by URL_config.ini."""
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or '').lower()
        if parsed.scheme.lower() not in ('http', 'https') or not host or parsed.username or parsed.password:
            return False
        if parsed.port is not None or any(c in url for c in ',，\r\n'):
            return False
        shopee = host.startswith('live.shopee.') or host.endswith('.shp.ee')
        return host in PLATFORM_HOSTS or shopee or any(ext in url.lower() for ext in ('.flv', '.m3u8'))
    except ValueError:
        return False


def url_key(url):
    """Match the recorder's normalization of URLs already in the list."""
    value = url if '://' in url else 'https://' + url
    parsed = urllib.parse.urlsplit(value)
    host = (parsed.hostname or '').lower()
    query = parsed.query
    if host in {'live.douyin.com', 'live.bilibili.com', 'www.huajiao.com', 'www.zhihu.com',
                'www.huya.com', 'chzzk.naver.com', 'www.liveme.com', 'www.haixiutv.com',
                'v.6.cn', 'm.6.cn', 'www.lehaitv.com'}:
        query = ''
    return urllib.parse.urlunsplit(('', host, parsed.path, query, ''))


def normalize_douyin_url(url):
    if not re.match(r'^https?://v\.douyin\.com/', url, re.I):
        return url
    try:
        import asyncio
        from .room import resolve_douyin_short_url
        return asyncio.run(resolve_douyin_short_url(url)) or url
    except Exception:
        logging.warning('抖音短链接解析失败，保留原链接')
        return url


def append_urls(path, lock, urls, normalize_short_links=False):
    """Append supported links without disturbing existing content or disabled entries."""
    if normalize_short_links:
        urls = [normalize_douyin_url(url) for url in urls]
    added, existing, unsupported = [], [], []
    with lock:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, 'a+', encoding='utf-8-sig', newline='') as file:
            file.seek(0)
            content = file.read()
            known = set()
            for line in content.splitlines():
                for field in re.split('[,，]', line.lstrip('#')):
                    candidate = field.strip()
                    if candidate.startswith(('http://', 'https://')) or re.match(r'^[\w-]+\.[\w.-]+/', candidate):
                        try:
                            known.add(url_key(candidate))
                        except ValueError:
                            continue
            for url in urls:
                if not supported_url(url):
                    unsupported.append(url)
                elif url_key(url) in known:
                    existing.append(url)
                else:
                    added.append(url)
                    known.add(url_key(url))
            if added:
                file.seek(0, os.SEEK_END)
                if content and not content.endswith(('\n', '\r')):
                    file.write('\n')
                file.write(''.join(url + '\n' for url in added))
    return added, existing, unsupported


class TelegramReceiver:
    def __init__(self, path, file_lock, status_snapshot=None, recording_directory=None):
        self.path = path
        self.file_lock = file_lock
        self.status_snapshot = status_snapshot
        self.lock = threading.Lock()
        self.settings = (False, '', '')
        self.normalize_short_links = False
        self.started = False
        self.menu = TelegramMenu(path, file_lock, lambda *args, **kwargs: self._request(*args, **kwargs),
                                 supported_url, url_key, recording_directory)

    def configure(self, enabled, token, chat_id):
        with self.lock:
            settings = (enabled, token, chat_id)
            if settings != self.settings and enabled and (not token or not chat_id.isdecimal() or int(chat_id) == 0):
                logging.warning('Telegram 接收直播链接需要 Bot 令牌和个人聊天 ID')
            self.settings = settings
            if enabled and not self.started:
                self.started = True
                threading.Thread(target=self._run, daemon=True, name='telegram-receiver').start()

    def set_normalize_short_links(self, enabled):
        with self.lock:
            self.normalize_short_links = enabled

    def _current(self):
        with self.lock:
            return self.settings

    @staticmethod
    def _request(token, method, params, timeout=25):
        data = json.dumps(params).encode('utf-8')
        request = urllib.request.Request(
            f'https://api.telegram.org/bot{token}/{method}', data=data,
            headers={'Content-Type': 'application/json'},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
        if not payload.get('ok'):
            raise ValueError('Telegram API request failed')
        return payload.get('result')

    def _handle(self, update, token, chat_id):
        if update.get('callback_query'):
            self.menu.callback(update['callback_query'], token, chat_id)
            return
        message = update.get('message') or {}
        chat = message.get('chat') or {}
        sender = message.get('from') or {}
        # Private chat and sender must both match, even if a group ID was configured.
        if chat.get('type') != 'private' or str(chat.get('id')) != chat_id or str(sender.get('id')) != chat_id:
            return
        if (message.get('text') or '').strip() == '/list':
            self.menu.command(token, chat_id)
            return
        if (message.get('text') or '').strip() == '/status':
            if self.status_snapshot is None:
                text = '录制状态暂不可用。'
            else:
                tasks = self.status_snapshot()
                recording = [task for task in tasks if task.get('state') == 'recording']
                transcoding = [task for task in tasks if task.get('state') == 'transcoding']
                lines = [f'正在录制：{len(recording)} 个', f'正在转码：{len(transcoding)} 个']
                for title, group in (('录制中', recording), ('转码中', transcoding)):
                    for task in group:
                        try:
                            started_at = datetime.fromisoformat(task['started_at']).strftime('%Y-%m-%d %H:%M:%S')
                        except (KeyError, TypeError, ValueError):
                            started_at = '未知'
                        detail = f"\n{title}：{task.get('name') or '未知'}\n开始时间：{started_at}\n文件：{task.get('output', '未知')}"
                        if len(('\n'.join(lines) + detail).encode('utf-8')) > 3800:
                            lines.append('\n任务较多，其余未显示。')
                            break
                        lines.append(detail)
                text = '\n'.join(lines)
            try:
                self._request(token, 'sendMessage', {'chat_id': chat_id, 'text': text}, timeout=15)
            except Exception:
                logging.warning('Telegram 录制状态发送失败')
            return
        urls = extract_urls(message)
        if not urls:
            if message.get('text'):
                self.menu.rename(message['text'], token, chat_id)
            return
        with self.lock:
            normalize_short_links = self.normalize_short_links
        added, existing, unsupported = append_urls(
            self.path, self.file_lock, urls, normalize_short_links)
        parts = []
        if added:
            parts.append('已添加直播链接：\n' + '\n'.join(added))
        if existing:
            parts.append('链接已存在（含已注释的链接）：\n' + '\n'.join(existing))
        if unsupported:
            parts.append('不支持的链接：\n' + '\n'.join(unsupported))
        if parts:
            try:
                self._request(token, 'sendMessage', {'chat_id': chat_id, 'text': '\n\n'.join(parts)}, timeout=15)
            except Exception:
                logging.warning('Telegram 链接处理结果发送失败')

    def _run(self):
        active = None
        offset = None
        while True:
            settings = self._current()
            enabled, token, chat_id = settings
            if not enabled or not token or not chat_id.isdecimal() or int(chat_id) == 0:
                active = None
                time.sleep(3)
                continue
            try:
                if settings != active:
                    # Drop updates queued before activation, so old messages cannot be replayed.
                    updates = self._request(token, 'getUpdates', {'offset': -1, 'timeout': 0}) or []
                    if self._current() != settings:
                        continue
                    offset = updates[-1]['update_id'] + 1 if updates else None
                    active = settings
                params = {'timeout': 20, 'allowed_updates': ['message', 'callback_query']}
                if offset is not None:
                    params['offset'] = offset
                updates = self._request(token, 'getUpdates', params) or []
                for update in updates:
                    if self._current() != settings:
                        break
                    self._handle(update, token, chat_id)
                    offset = update['update_id'] + 1
            except Exception:
                # Avoid logging request URLs, which contain the bot token.
                logging.warning('Telegram 接收失败，请检查网络、Bot 配置及是否有其他程序在接收消息')
                time.sleep(5)
