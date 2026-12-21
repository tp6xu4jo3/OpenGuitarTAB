"""OpenGuitarTAB 視窗版入口（打包成 EXE 的主程式）。

不開瀏覽器、沒有伺服器視窗：程式自己的 WebView2 視窗顯示介面，
本機服務只在這個程式內部運作，並以本次啟動的金鑰限制只有這個視窗能使用；
關閉視窗即結束程式並清除本次的暫存檔。
線上區（公共／我的樂譜庫）開啟 openguitartab.vercel.app：網站放在第二個視窗，切換時只互換顯示
（大小、位置與最大化狀態同步），兩邊的頁面都不會重新載入。
"""
import ctypes
import os
import secrets
import socket
import sys
import json
import threading
import time
import traceback

import appenv

TITLE = 'OpenGuitarTAB'
MUTEX_NAME = 'Local\\OpenGuitarTAB-AI-desktop'
ERROR_ALREADY_EXISTS = 183


def message_box(text, title=TITLE, flags=0x10):
    ctypes.windll.user32.MessageBoxW(None, text, title, flags)


def single_instance():
    """已經開著就把原本的視窗叫到前面，不再開第二個。"""
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() != ERROR_ALREADY_EXISTS:
        return handle
    window = ctypes.windll.user32.FindWindowW(None, TITLE)
    if window:
        ctypes.windll.user32.ShowWindow(window, 9)  # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(window)
    sys.exit(0)


def redirect_logs():
    # 視窗程式沒有主控台，輸出寫到記錄檔，方便排查問題
    folder = appenv.RUNTIME / 'logs'
    folder.mkdir(parents=True, exist_ok=True)
    stream = open(folder / 'app.log', 'w', encoding='utf-8', buffering=1)
    sys.stdout = sys.stderr = stream
    return folder / 'app.log'


def listen(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(('127.0.0.1', port))
    sock.listen(64)
    return sock


# 在網站（線上區）頁面加上回到本機的按鈕
BACK_TO_LOCAL = r"""
(() => {
  if (document.getElementById('ogtDesktopNav')) return;
  const items = [['本地樂譜庫', '/#/catalog', '<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>'],
                 ['AI編譜', '/studio', '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16m6-16v16M8 5v8h2V5m4 0v8h2V5"/>']];
  const nav = document.querySelector('.primary-nav');
  if (nav) {
    // 與網站側欄相同樣式的「本地區」
    const group = document.createElement('div');
    group.id = 'ogtDesktopNav';
    group.style.cssText = 'display:grid;gap:4px;margin-top:10px;padding-top:10px;border-top:1px solid rgba(255,255,255,.09)';
    group.innerHTML = '<h2 class="shared-nav-heading">本地區</h2>';
    for (const [label, path, icon] of items) {
      const link = document.createElement('a');
      link.className = 'nav-button';
      link.href = '%LOCAL%' + path;
      link.onclick = event => { if (window.pywebview?.api?.switch_to) { event.preventDefault(); window.pywebview.api.switch_to('local', path); } };
      link.title = label;
      link.style.textDecoration = 'none';
      link.innerHTML = '<span class="nav-icon" aria-hidden="true"><svg viewBox="0 0 24 24">' + icon + '</svg></span><span class="nav-label"></span>';
      link.querySelector('.nav-label').textContent = label;
      group.append(link);
    }
    nav.append(group);
    return;
  }
  const bar = document.createElement('div');
  bar.id = 'ogtDesktopNav';
  bar.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;display:flex;gap:6px;padding:6px;border-radius:999px;background:#151515ee;box-shadow:0 6px 24px #0008;font:600 13px system-ui,"Microsoft JhengHei",sans-serif';
  for (const [label, path] of items) {
    const link = document.createElement('a');
    link.textContent = label;
    link.href = '%LOCAL%' + path;
    link.onclick = event => { if (window.pywebview?.api?.switch_to) { event.preventDefault(); window.pywebview.api.switch_to('local', path); } };
    link.style.cssText = 'text-decoration:none;padding:7px 14px;border-radius:999px;background:#1ed760;color:#06140b';
    bar.append(link);
  }
  document.body.append(bar);
})();
"""


# 在線上區視窗（網站頁面）裡執行：用網站自己的 API 與登入 cookie。
UPLOAD_SCRIPT = r"""
(async () => {
  const api = (action, options = {}) => fetch('/api?action=' + action, { credentials: 'same-origin', cache: 'no-store', ...options });
  const session = await api('session').then(r => r.json()).catch(() => null);
  const user = session && session.user;
  if (!user) return { error: 'LOGIN' };
  const song = __SONG__;
  if (!song) return { user: { username: user.username, displayName: user.displayName || '' } };
  const author = user.displayName || user.username;
  song.author = author;
  const save = body => api('save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ song: body }) });
  let response = await save(song);
  if (!response.ok && song._driveFileId) {
    // 線上那份已被刪除或不屬於這個帳號：改為新增
    delete song._driveFileId;
    response = await save(song);
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) return { error: 'LOGIN' };
  if (!response.ok) return { error: data.error || ('API_' + response.status) };
  try { if (typeof window.loadUserLibrary === 'function') window.loadUserLibrary(); } catch (e) {}
  return { ok: true, fileId: (data.song && data.song._driveFileId) || '', author };
})()
"""


def mirror(source, target):
    """把 target 視窗放到 source 的位置與大小後顯示，再隱藏 source（看起來像同一個視窗換頁）。"""
    from System import Action
    from System.Windows.Forms import FormWindowState
    src, dst = source.native, target.native

    def apply():
        state = src.WindowState
        dst.WindowState = FormWindowState.Normal
        dst.Bounds = src.RestoreBounds if state != FormWindowState.Normal else src.Bounds
        dst.WindowState = FormWindowState.Maximized if state == FormWindowState.Maximized else FormWindowState.Normal
        dst.Show()
        dst.Activate()
        src.Hide()
    dst.Invoke(Action(apply))


class Api:
    """提供給頁面的 window.pywebview.api。"""

    def __init__(self, base):
        self._base = base
        self._main = None      # 本地區視窗
        self._online = None    # 線上區視窗（第一次切換時建立）
        self._closing = False

    def switch_to(self, target, path=''):
        """在本地區與線上區之間切換，不重新載入頁面。"""
        import webview
        path = str(path or '')
        if target == 'online':
            route = path if path.startswith('#/') else '#/catalog'
            if self._online is None:
                main = self._main.native
                maximized = str(main.WindowState) == 'Maximized'
                bounds = main.RestoreBounds if maximized else main.Bounds
                self._online = webview.create_window(f'{TITLE} · 線上區', appenv.WEBSITE_URL + '/' + route, js_api=self,
                                                    x=bounds.X, y=bounds.Y, width=bounds.Width, height=bounds.Height,
                                                    maximized=maximized, min_size=(900, 600), background_color='#121212')
                watch_website(self._online, self._base)
                self._online.events.closing += self.close_all
                self._online.events.shown.wait(20)
                self._main.hide()
            else:
                # 網站是單頁程式，只換 # 路由，不重新載入
                self._online.evaluate_js(f'if (location.hash !== {route!r}) location.hash = {route!r};')
                mirror(self._main, self._online)
            return True
        if target == 'local' and self._online is not None:
            if path.startswith('/'):
                current = self._main.get_current_url() or ''
                wanted = self._base + path
                if path == '/studio' and '/studio' not in current or path != '/studio' and '/studio' in current:
                    self._main.load_url(wanted)
                elif path.startswith('/#'):
                    self._main.evaluate_js(f'if (location.hash !== {path[1:]!r}) location.hash = {path[1:]!r};')
            mirror(self._online, self._main)
            return True
        return False

    def _ensure_online(self):
        """線上區視窗還沒開過時，先在背景（隱藏）建立並等網站載入。"""
        import webview
        if self._online is None:
            main = self._main.native
            maximized = str(main.WindowState) == 'Maximized'
            bounds = main.RestoreBounds if maximized else main.Bounds
            self._online = webview.create_window(f'{TITLE} · 線上區', appenv.WEBSITE_URL + '/#/library', js_api=self,
                                                x=bounds.X, y=bounds.Y, width=bounds.Width, height=bounds.Height,
                                                maximized=maximized, hidden=True, min_size=(900, 600),
                                                background_color='#121212')
            watch_website(self._online, self._base)
            self._online.events.closing += self.close_all
            self._online.events.loaded.wait(30)
        return self._online

    def upload_online(self, song_json=''):
        """把曲譜存到線上「我的樂譜庫」。song_json 為空字串時只檢查登入狀態。

        請求由線上區視窗（網站本身、帶著使用者的登入 cookie）送出；本機程式不碰任何金鑰或 token。
        """
        try:
            window = self._ensure_online()
        except Exception as error:
            return {'error': f'無法開啟線上區：{error}'}
        song = 'null'
        if song_json:
            try:
                song = json.dumps(json.loads(song_json), ensure_ascii=False)
            except ValueError:
                return {'error': '曲譜資料格式錯誤'}
        script = UPLOAD_SCRIPT.replace('__SONG__', song)
        done, box = threading.Event(), {}

        def finished(result):
            box['result'] = result
            done.set()
        try:
            window.evaluate_js(script, finished)
        except Exception as error:
            return {'error': str(error)}
        if not done.wait(90):
            return {'error': '線上區沒有回應，請確認網路連線'}
        result = box.get('result')
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                result = {'error': result}
        return result if isinstance(result, dict) else {'error': '上傳失敗'}

    def close_all(self):
        """關閉任一視窗即結束程式：先確認 AI 下載，再關閉另一個（隱藏中的）視窗。"""
        if self._closing:
            return True
        from piano import ai_runtime
        if ai_runtime.installing() and not self._main.create_confirmation_dialog(
                '正在下載AI模組', 'AI模組還在下載中。現在關閉會中斷下載，已下載的部分會保留，下次可以繼續。\n\n確定要關閉嗎？'):
            return False
        self._closing = True
        ai_runtime.cancel()
        def destroy(window):
            try:
                window.destroy()
            except Exception:
                pass  # 視窗已經在關閉中
        for window in (self._online, self._main):
            if window is not None:
                threading.Thread(target=destroy, args=(window,), daemon=True).start()
        return True

    def open_window(self, path, title=''):
        import webview
        if not str(path).startswith('/'):
            return False
        window = webview.create_window(f'{TITLE} · {title}' if title else TITLE, self._base + path,
                                       js_api=self, width=1280, height=860, min_size=(900, 600))
        watch_website(window, self._base)
        return True


def watch_website(window, base):
    def loaded():
        try:
            url = window.get_current_url() or ''
        except Exception:
            return
        if url.startswith(appenv.WEBSITE_URL):
            window.evaluate_js(BACK_TO_LOCAL.replace('%LOCAL%', base))
    window.events.loaded += loaded


def main():
    mutex = single_instance()
    log_path = redirect_logs() if appenv.FROZEN else None
    try:
        import uvicorn
        import webview
        import app as server_app

        token = os.getenv('OGT_TEST_TOKEN') or secrets.token_urlsafe(32)
        server_app.app.state.desktop_token = token
        sock = listen(int(os.getenv('OGT_TEST_PORT', '0')))
        port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        server_app.remove_stale_sessions(4180)
        server = uvicorn.Server(uvicorn.Config(server_app.app, log_level='warning', timeout_graceful_shutdown=5,
                                               log_config=None))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        for _ in range(200):
            if server.started:
                break
            time.sleep(.05)
        if not server.started:
            raise RuntimeError('本機服務無法啟動')

        webview.settings['ALLOW_DOWNLOADS'] = True
        if os.getenv('OGT_DEBUG_PORT'):
            webview.settings['REMOTE_DEBUGGING_PORT'] = int(os.environ['OGT_DEBUG_PORT'])
        api = Api(base)
        window = webview.create_window(TITLE, f'{base}/?ogt={token}', js_api=api, width=1440, height=920,
                                       min_size=(900, 600), background_color='#121212')
        api._main = window
        watch_website(window, base)
        window.events.closing += api.close_all
        storage = appenv.RUNTIME / 'webview'
        storage.mkdir(parents=True, exist_ok=True)
        icon = appenv.RESOURCES / 'OpenGuitarTABicon.ico'
        webview.start(gui='edgechromium', private_mode=False, storage_path=str(storage),
                      icon=str(icon) if icon.is_file() else None)

        # 視窗關閉：停止轉譜工作與本機服務，清除暫存
        server.should_exit = True
        thread.join(timeout=15)
    except SystemExit:
        raise
    except Exception:
        detail = traceback.format_exc()
        print(detail, flush=True)
        where = f'\n\n詳細記錄：{log_path}' if log_path else ''
        message_box(f'OpenGuitarTAB 無法啟動。\n\n{detail.strip().splitlines()[-1]}{where}')
        sys.exit(1)
    finally:
        ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == '__main__':
    main()
