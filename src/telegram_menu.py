"""Telegram menus for managing the URL configuration file."""
import logging
import os
import re
import secrets
import stat
import tempfile


class TelegramMenu:
    PAGE_SIZE = 8

    def __init__(self, path, file_lock, request, supported_url, url_key, recording_directory=None):
        self.path = path
        self.file_lock = file_lock
        self.request = request
        self.supported_url = supported_url
        self.url_key = url_key
        self.recording_directory = recording_directory
        self.chat_id = None
        self.message_id = None
        self.entries = {}
        self.page = 0
        self.pending_key = None
        self.selected_token = None
        self.mode = 'list'

    def _parse_entry(self, line):
        content = line.rstrip('\r\n').strip()
        disabled = content.startswith('#')
        content = content.lstrip('#').strip()
        fields = re.split('[,，]', content)
        for index, field in enumerate(fields):
            url = field.strip()
            if not url.startswith(('http://', 'https://')):
                url = 'https://' + url
            if any(char.isspace() for char in url) or not self.supported_url(url):
                continue
            name = ''
            if index + 1 < len(fields):
                name = re.sub(r'^主播\s*[:：]\s*', '', fields[index + 1].strip())
            return {'key': self.url_key(url), 'url': url, 'name': name or url, 'disabled': disabled}
        return None

    def _read(self):
        with self.file_lock:
            try:
                with open(self.path, encoding='utf-8-sig', newline='') as file:
                    return [entry for line in file if (entry := self._parse_entry(line))]
            except FileNotFoundError:
                return []

    def _write_entry(self, key, operation, name=None):
        """Re-read and modify only one matching URL; never guess between duplicates."""
        with self.file_lock:
            with open(self.path, encoding='utf-8-sig', newline='') as file:
                lines = file.readlines()
            matches = [(index, entry) for index, line in enumerate(lines)
                       if (entry := self._parse_entry(line)) and entry['key'] == key]
            if len(matches) != 1:
                return False
            index, entry = matches[0]
            if operation == 'delete':
                del lines[index]
            elif operation == 'stop':
                if not entry['disabled']:
                    indent = len(lines[index]) - len(lines[index].lstrip())
                    lines[index] = lines[index][:indent] + '#' + lines[index][indent:]
                else:
                    return True
            elif operation == 'resume':
                if entry['disabled']:
                    lines[index] = re.sub(r'^([ \t]*)#+', r'\1', lines[index], count=1)
                else:
                    return True
            elif operation == 'rename':
                original = lines[index]
                ending = '\r\n' if original.endswith('\r\n') else '\n' if original.endswith('\n') else '\r' if original.endswith('\r') else ''
                parts = re.split('([,，])', original[:-len(ending)] if ending else original)
                url_index = next(i for i in range(0, len(parts), 2)
                                 if (parsed := self._parse_entry(parts[i])) and parsed['key'] == key)
                if url_index + 2 < len(parts):
                    parts[url_index + 2] = '主播: ' + name
                else:
                    parts.extend([',', '主播: ' + name])
                lines[index] = ''.join(parts) + ending
            else:
                raise ValueError('Unknown operation')
            directory = os.path.dirname(os.path.abspath(self.path))
            mode = stat.S_IMODE(os.stat(self.path).st_mode)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile('w', encoding='utf-8-sig', newline='', dir=directory,
                                                 prefix='.url-config-', delete=False) as file:
                    temporary = file.name
                    file.writelines(lines)
                os.chmod(temporary, mode)
                os.replace(temporary, self.path)
            finally:
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)
            return True

    def _render_list(self):
        entries = self._read()
        pages = max(1, (len(entries) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page = min(max(0, self.page), pages - 1)
        self.entries = {}
        self.selected_token = None
        self.mode = 'list'
        buttons = []
        for entry in entries[self.page * self.PAGE_SIZE:(self.page + 1) * self.PAGE_SIZE]:
            token = secrets.token_hex(8)
            self.entries[token] = entry['key']
            state = '（停止监控）' if entry['disabled'] else ''
            label = entry['name'][:40] + ('…' if len(entry['name']) > 40 else '')
            buttons.append([{'text': label + state, 'callback_data': 'v:' + token}])
        navigation = []
        if self.page:
            navigation.append({'text': '上一页', 'callback_data': f'p:{self.page - 1}'})
        if self.page + 1 < pages:
            navigation.append({'text': '下一页', 'callback_data': f'p:{self.page + 1}'})
        if navigation:
            buttons.append(navigation)
        text = f'直播间列表（{self.page + 1}/{pages}）' if entries else '暂无直播间。'
        return text, {'inline_keyboard': buttons}

    def show(self, token, chat_id, *, edit=False):
        text, markup = self._render_list()
        if edit:
            self.request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': self.message_id,
                                                    'text': text, 'reply_markup': markup}, timeout=15)
        else:
            result = self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': text,
                                                        'reply_markup': markup}, timeout=15)
            self.chat_id = chat_id
            self.message_id = result['message_id']

    def _edit(self, token, chat_id, text, buttons):
        self.request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': self.message_id,
                                                'text': text, 'reply_markup': {'inline_keyboard': buttons}}, timeout=15)

    def _return_to_list(self, token, chat_id):
        old_id = self.message_id
        self.pending_key = None
        self.entries = {}
        self.message_id = None
        try:
            self.request(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_id}, timeout=15)
        except Exception:
            logging.warning('Telegram 无法删除上一条菜单消息')
        self.show(token, chat_id)

    def command(self, token, chat_id):
        self.pending_key = None
        self.page = 0
        self.show(token, chat_id)

    def callback(self, callback, token, chat_id):
        callback_id = callback.get('id')
        try:
            if callback_id:
                self.request(token, 'answerCallbackQuery', {'callback_query_id': callback_id}, timeout=15)
        except Exception:
            logging.warning('Telegram 按钮确认失败')
        message = callback.get('message') or {}
        chat = message.get('chat') or {}
        sender = callback.get('from') or {}
        if (str(chat.get('id')) != chat_id or chat.get('type') != 'private' or
                str(sender.get('id')) != chat_id or self.chat_id != chat_id or
                message.get('message_id') != self.message_id):
            return
        data = callback.get('data') or ''
        action, separator, value = data.partition(':')
        if not separator:
            return
        if action in ('p', 'b'):
            if not value.isdecimal():
                return
            self.pending_key = None
            self.page = int(value)
            self.show(token, chat_id, edit=True)
            return
        key = self.entries.get(value)
        if not key:
            return
        if action == 'v':
            if self.mode != 'list':
                return
            matches = [entry for entry in self._read() if entry['key'] == key]
            if len(matches) != 1:
                self.show(token, chat_id, edit=True)
                return
            entry = matches[0]
            monitor_action = ('继续监控直播间', 'r:') if entry['disabled'] else ('停止监控直播间', 's:')
            buttons = [[{'text': '修改直播间备注', 'callback_data': 'n:' + value}],
                       [{'text': monitor_action[0], 'callback_data': monitor_action[1] + value}],
                       [{'text': '删除直播间', 'callback_data': 'd:' + value}],
                       [{'text': 'IA上传设置', 'callback_data': 'i:' + value}],
                       [{'text': '返回列表', 'callback_data': f'b:{self.page}'}]]
            text = f"{entry['name']}\n{entry['url']}"
            if len(text.encode('utf-8')) > 3800:
                text = text.encode('utf-8')[:3790].decode('utf-8', errors='ignore') + '…'
            self._edit(token, chat_id, text, buttons)
            self.selected_token = value
            self.mode = 'detail'
        elif action in ('i', 'x', 'c', 'q') and value == self.selected_token:
            if action == 'q' and self.mode == 'ia':
                self.mode = 'list'
                self.callback({'message': message, 'from': sender, 'data': 'v:' + value}, token, chat_id)
                return
            if (action == 'i' and self.mode != 'detail') or (action in ('x', 'c') and self.mode != 'ia') or action == 'q':
                return
            matches = [entry for entry in self._read() if entry['key'] == key]
            if len(matches) != 1:
                self.show(token, chat_id, edit=True)
                return
            directory = self.recording_directory(matches[0]) if self.recording_directory else None
            if not directory:
                self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': '无法确定主播录制目录，请等待主播信息识别完成，并开启按作者区分保存文件夹。'}, timeout=15)
                return
            try:
                if action in ('x', 'c'):
                    os.makedirs(directory, exist_ok=True)
                    marker = os.path.join(directory, '.iaignore' if action == 'x' else '.iaatoclean')
                    if os.path.exists(marker):
                        os.remove(marker)
                    else:
                        with open(marker, 'x'):
                            pass
                ignored = os.path.exists(os.path.join(directory, '.iaignore'))
                clean = os.path.exists(os.path.join(directory, '.iaatoclean'))
            except OSError:
                logging.exception('Telegram 修改 IA 上传设置失败')
                self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': '修改 IA 上传设置失败，请检查录制目录权限。'}, timeout=15)
                return
            buttons = [[{'text': '启用IA自动上传' if ignored else '禁用IA自动上传', 'callback_data': 'x:' + value}],
                       [{'text': '禁用IA上传完毕后删除本地文件' if clean else '启用IA上传完毕后删除本地文件', 'callback_data': 'c:' + value}],
                       [{'text': '返回', 'callback_data': 'q:' + value}]]
            self._edit(token, chat_id, 'IA上传设置', buttons)
            self.mode = 'ia'
        elif action == 'n' and self.mode == 'detail' and value == self.selected_token:
            self._edit(token, chat_id, '请发送新的直播间备注。',
                       [[{'text': '取消', 'callback_data': f'b:{self.page}'}]])
            self.pending_key = key
            self.mode = 'rename'
        elif action in ('s', 'r', 'd') and self.mode == 'detail' and value == self.selected_token:
            try:
                operation = {'s': 'stop', 'r': 'resume', 'd': 'delete'}[action]
                success = self._write_entry(key, operation)
            except (OSError, ValueError):
                logging.exception('Telegram 修改直播间列表失败')
                self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': '修改失败，请检查配置文件是否存在及权限。'}, timeout=15)
                return
            if not success:
                self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': '直播间已变更或存在重复链接，请刷新列表。'}, timeout=15)
            self._return_to_list(token, chat_id)

    def rename(self, text, token, chat_id):
        if self.pending_key is None or self.chat_id != chat_id:
            return False
        name = text.strip()
        if not name or len(name) > 100 or re.search(r'[,，\r\n\x00-\x1f]', name) or name.startswith('/'):
            self.request(token, 'sendMessage', {'chat_id': chat_id,
                         'text': '备注不能为空，不能包含逗号或换行，且不能超过100个字符。'}, timeout=15)
            return True
        try:
            success = self._write_entry(self.pending_key, 'rename', name)
        except (OSError, ValueError):
            logging.exception('Telegram 修改直播间备注失败')
            self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': '修改失败，请检查配置文件是否存在及权限。'}, timeout=15)
            return True
        if not success:
            self.request(token, 'sendMessage', {'chat_id': chat_id, 'text': '直播间已变更或存在重复链接，请刷新列表。'}, timeout=15)
        self._return_to_list(token, chat_id)
        return True
