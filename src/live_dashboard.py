"""Read-only terminal view of monitor and recording activity."""
import datetime
import os
import re
import threading


def terminal_text(value):
    return re.sub(r'[\x00-\x1f\x7f-\x9f]', ' ', str(value))


class LiveDashboard:
    def __init__(self, output, snapshot):
        self.output = output
        self.snapshot = snapshot
        self.lock = threading.Lock()
        self.changed = threading.Event()
        self.rooms = {}

    def update(self, index, name, state):
        with self.lock:
            row = (name, state)
            if self.rooms.get(index) != row:
                self.rooms[index] = row
                self.changed.set()

    def remove(self, index):
        with self.lock:
            if self.rooms.pop(index, None) is not None:
                self.changed.set()

    def run(self):
        while True:
            self.changed.clear()
            with self.lock:
                rooms = dict(self.rooms)
            tasks = self.snapshot()
            recordings = [task for task in tasks if task['state'] == 'recording']
            conversions = [task for task in tasks if task['state'] == 'transcoding']
            now = datetime.datetime.now().astimezone()
            lines = [f'直播录制器  {now:%H:%M:%S}',
                     f'监控 {len(rooms)}  |  录制 {len(recordings)}  |  转码 {len(conversions)}', '']
            active = {task['name']: task for task in recordings}
            for name, state in sorted(rooms.values(), key=lambda row: row[0] not in active):
                task = active.pop(name, None)
                lines.append(self.task_line(task, '录制中', now) if task else
                             f'{terminal_text(name)}  {state}')
            lines.extend(self.task_line(task, '录制中', now) for task in active.values())
            if conversions:
                lines.extend(('', '正在转码'))
                lines.extend(self.task_line(task, '转码中', now) for task in conversions)
            if not rooms and not tasks:
                lines.append('暂无监控任务')
            self.output.write('\033[2J\033[H' + '\n'.join(lines) + '\n')
            self.output.flush()
            self.changed.wait(1 if tasks else 5)

    @staticmethod
    def task_line(task, state, now):
        started = datetime.datetime.fromisoformat(task['started_at'])
        elapsed = max(0, int((now - started).total_seconds()))
        name = terminal_text(task['name'])
        filename = terminal_text(os.path.basename(task['output']))
        return f'{name}  {state}  {datetime.timedelta(seconds=elapsed)}  {filename}'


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
