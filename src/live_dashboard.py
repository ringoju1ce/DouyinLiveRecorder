"""Read-only terminal view of monitor and recording activity."""
import datetime
import os
import re
import threading
import time
import unicodedata


def terminal_text(value):
    return re.sub(r'[\x00-\x1f\x7f-\x9f]', ' ', str(value))



def describe_check_error(error):
    """Return a concise, non-sensitive description for the status panel."""
    message = str(error).lower()
    if 'timeout' in message or 'timed out' in message or '超时' in message:
        return '请求超时'
    if 'risk control' in message or '风控' in message:
        return '接口可能触发风控'
    if 'connection' in message or 'network' in message or '网络' in message:
        return '网络连接异常'
    if 'api returned status code' in message:
        match = re.search(r'api returned status code\s+(\d+)', message)
        return f"接口返回错误码 {match.group(1)}" if match else '接口返回错误'
    if 'room details' in message:
        return '接口未返回直播间信息'
    if 'json' in message or isinstance(error, (KeyError, ValueError)):
        return '接口数据解析失败'
    return f'程序异常（{type(error).__name__}）'

def display_width(value):
    return sum(0 if unicodedata.combining(char) or unicodedata.category(char) in ('Cf', 'Mn', 'Me')
               else 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1
               for char in value)


def align_name(name, width):
    name = terminal_text(name)
    return name + ' ' * (width - display_width(name) + 2)


def monitor_columns(name):
    match = re.match(r'^(序号\d+)\s+(.*)$', terminal_text(name))
    return match.groups() if match else ('', terminal_text(name))


def format_monitor_rows(rooms, recordings, now):
    active = {task['name']: task for task in recordings}
    rows = []
    for name, state in sorted(rooms.values(), key=lambda row: row[0] not in active):
        task = active.pop(name, None)
        rows.append((name, '录制中' if task else state, task))
    rows.extend((task['name'], '录制中', task) for task in active.values())
    fields = [(monitor_columns(name), state, task) for name, state, task in rows]
    index_width = max((display_width(parts[0]) for parts, _, _ in fields), default=0)
    name_width = max((display_width(parts[1]) for parts, _, _ in fields), default=0)
    state_width = max((display_width(state) for _, state, _ in fields), default=0)
    lines = []
    for (index, name), state, task in fields:
        line = align_name(index, index_width) + align_name(name, name_width) + state
        if task:
            started = datetime.datetime.fromisoformat(task['started_at'])
            elapsed = max(0, int((now - started).total_seconds()))
            line = (align_name(index, index_width) + align_name(name, name_width)
                    + align_name(state, state_width) + str(datetime.timedelta(seconds=elapsed))
                    + '  ' + terminal_text(os.path.basename(task['output'])))
        lines.append(line)
    return lines


class LiveDashboard:
    def __init__(self, output, snapshot):
        self.output = output
        self.snapshot = snapshot
        self.lock = threading.Lock()
        self.rooms = {}

    def update(self, index, name, state):
        with self.lock:
            self.rooms[index] = (name, state)

    def remove(self, index):
        with self.lock:
            self.rooms.pop(index, None)

    def run(self):
        while True:
            with self.lock:
                rooms = dict(self.rooms)
            tasks = self.snapshot()
            recordings = [task for task in tasks if task['state'] == 'recording']
            conversions = [task for task in tasks if task['state'] == 'transcoding']
            now = datetime.datetime.now().astimezone()
            lines = ['直播录制器',
                     f'监控 {len(rooms)}  |  录制 {len(recordings)}  |  转码 {len(conversions)}', '']
            lines.extend(format_monitor_rows(rooms, recordings, now))
            if conversions:
                lines.extend(('', '正在转码'))
                lines.extend(self.task_line(task, '转码中', now) for task in conversions)
            if not rooms and not tasks:
                lines.append('暂无监控任务')
            self.output.write('\033[2J\033[H' + '\n'.join(lines) + '\n')
            self.output.flush()
            time.sleep(5)

    @staticmethod
    def task_line(task, state, now, name_width=0):
        started = datetime.datetime.fromisoformat(task['started_at'])
        elapsed = max(0, int((now - started).total_seconds()))
        name = terminal_text(task['name'])
        filename = terminal_text(os.path.basename(task['output']))
        return f'{align_name(name, name_width)}{state}  {datetime.timedelta(seconds=elapsed)}  {filename}'


class LogOutput:
    """Send ordinary console messages to the file logger while the panel is active."""
    def __init__(self, stream, log):
        self.stream = stream
        self.log = log
        self.local = threading.local()

    def write(self, text):
        pending = getattr(self.local, 'pending', '') + text
        *lines, self.local.pending = pending.split('\n')
        for line in lines:
            line = re.sub(r'\033\[[0-?]*[ -/]*[@-~]', '', line).strip()
            if line:
                self.log(line)
        return len(text)

    def flush(self):
        pass

    def __getattr__(self, name):
        return getattr(self.stream, name)
