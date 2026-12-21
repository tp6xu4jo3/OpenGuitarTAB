"""分頁存活追蹤：所有開著的頁面都關閉後，自動關閉本機伺服器。

每個頁面定時回報（heartbeat），關閉時送出離開通知。最後一個頁面離開後再等一小段時間，
讓重新整理、樂譜庫與 AI 編譜之間切換時的新頁面來得及報到；若仍沒有頁面就關閉。
背景分頁的計時器可能被瀏覽器降到每分鐘一次，所以超過 STALE 秒沒回報才視為已關閉。
電腦睡眠喚醒後先重新計時，避免一醒來就誤判所有分頁都已關閉。
"""
from threading import Lock, Thread
import time

GRACE = 10        # 最後一個頁面離開後，等待新頁面報到的秒數
STALE = 150       # 超過這麼久沒有回報，視為頁面已關閉
TICK = 2


class Presence:
    def __init__(self, on_idle):
        self.on_idle = on_idle
        self.clients = {}       # client id -> 最後回報時間
        self.empty_since = None  # 曾有頁面、目前沒有頁面的起始時間
        self.lock = Lock()
        self.thread = None

    def beat(self, client):
        with self.lock:
            self.clients[str(client)[:64]] = time.monotonic()
            self.empty_since = None

    def leave(self, client):
        with self.lock:
            self.clients.pop(str(client)[:64], None)
            if not self.clients:
                self.empty_since = time.monotonic()

    def start(self):
        if self.thread is None:
            self.thread = Thread(target=self.watch, name='presence-watchdog', daemon=True)
            self.thread.start()

    def watch(self):
        last = time.monotonic()
        while True:
            time.sleep(TICK)
            now = time.monotonic()
            with self.lock:
                if now - last > TICK + 20:  # 電腦剛從睡眠喚醒：重新計時
                    self.clients = {key: now for key in self.clients}
                    if self.empty_since is not None:
                        self.empty_since = now
                last = now
                for key, seen in list(self.clients.items()):
                    if now - seen > STALE:
                        del self.clients[key]
                        if not self.clients:
                            self.empty_since = now - GRACE  # 已逾時，不必再等
                idle = not self.clients and self.empty_since is not None and now - self.empty_since >= GRACE
            if idle:
                self.on_idle()
                return
