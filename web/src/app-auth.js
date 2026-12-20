(() => {
  const state = { user: null, ready: false, pendingRoute: null };
  const loginModal = document.getElementById('loginModal');
  const loginForm = document.getElementById('loginForm');
  const loginUsername = document.getElementById('loginUsername');
  const loginPassword = document.getElementById('loginPassword');
  const loginError = document.getElementById('loginError');
  const loginCancel = document.getElementById('loginCancel');
  const googleLoginSection = document.getElementById('googleLoginSection');
  const googleLoginButton = document.getElementById('googleLoginButton');
  const sidebarSession = document.getElementById('sidebarSession');

  function roleLabel(user) {
    if (user?.localTest) return 'GitHub Test';
    return user?.role === 'admin' ? '管理員' : '測試帳號';
  }

  function loginErrorMessage(error) {
    if (error?.message === 'INVALID_CREDENTIALS') return '帳號或密碼錯誤';
    if (error?.message === 'VERCEL_SECURITY_CHALLENGE') {
      return 'Vercel 安全檢查暫時阻擋登入，請稍後再試或檢查 Firewall / Attack Mode。';
    }
    if (error?.status === 429) return '登入服務暫時受到流量限制，請稍後再試。';
    return '登入失敗，請確認後端設定。';
  }

  function updateSessionUi() {
    if (!sidebarSession) return;
    sidebarSession.innerHTML = '';
    sidebarSession.hidden = !state.user;
    if (!state.user) return;
    const identity = document.createElement('span');
    identity.className = 'sidebar-session-name';
    identity.textContent = state.user.displayName || state.user.username;
    if (state.user.isOwner) identity.title = '擁有者 / 管理員';
    const action = document.createElement('button');
    action.type = 'button';
    action.className = 'sidebar-logout-button';
    if (state.user.localTest) {
      action.textContent = '重設測試資料';
      action.addEventListener('click', resetTestData);
    } else {
      action.textContent = '登出';
      action.addEventListener('click', logoutSession);
    }
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'sidebar-logout-button sidebar-profile-button';
    edit.textContent = '編輯';
    edit.onclick = openProfileDialog;
    if (state.user.avatar) {
      const image = document.createElement('img');
      image.className = 'sidebar-profile-avatar';
      image.src = state.user.avatar;
      image.alt = '';
      image.onerror = () => image.remove();
      sidebarSession.append(image);
    }
    sidebarSession.append(identity, edit, action);
  }

  async function encodeAvatar(file) {
    if (!file || !/^image\/(jpeg|png|webp)$/.test(file.type) || file.size > 10 * 1024 * 1024) throw new Error('INVALID_AVATAR');
    const bitmap = await createImageBitmap(file);
    try {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 160;
      const context = canvas.getContext('2d');
      const size = Math.min(bitmap.width, bitmap.height);
      context.fillStyle = '#fff';
      context.fillRect(0, 0, 160, 160);
      context.drawImage(bitmap, (bitmap.width - size) / 2, (bitmap.height - size) / 2, size, size, 0, 0, 160, 160);
      return canvas.toDataURL('image/jpeg', 0.85);
    } finally { bitmap.close(); }
  }

  function openProfileDialog() {
    if (state.user?.provider !== 'google' || typeof dataSource.updateProfile !== 'function') {
      window.showToast?.('請使用Google帳號登入後編輯個人資料。');
      return;
    }
    const dialog = document.createElement('dialog');
    dialog.className = 'login-dialog profile-dialog';
    dialog.innerHTML = `<form class="login-form"><h2>編輯個人資料</h2><img class="profile-avatar-preview" alt="頭像預覽"><label>公開暱稱<input name="displayName" maxlength="80" required></label><label>上傳頭像<input name="avatar" type="file" accept="image/jpeg,image/png,image/webp"></label><button type="button" class="profile-remove-avatar">移除頭像</button><p class="login-error" role="alert"></p><button type="submit" class="login-submit-button">儲存</button><button type="button" class="login-cancel-button">取消</button></form>`;
    const form = dialog.querySelector('form');
    const preview = dialog.querySelector('img');
    const error = dialog.querySelector('.login-error');
    const save = form.querySelector('[type=submit]');
    const input = form.elements.avatar;
    form.elements.displayName.value = state.user.displayName || state.user.username;
    let avatar;
    let generation = 0;
    const showPreview = value => { preview.hidden = !value; if (value) preview.src = value; else preview.removeAttribute('src'); };
    showPreview(state.user.avatar);
    input.onchange = async () => {
      if (!input.files[0]) return;
      const current = ++generation;
      save.disabled = true;
      error.textContent = '';
      try {
        const data = await encodeAvatar(input.files[0]);
        if (generation === current) { avatar = data; showPreview(data); }
      } catch { if (generation === current) error.textContent = '請選擇10MB以內的JPG、PNG或WebP圖片。'; }
      finally { if (generation === current) save.disabled = false; }
    };
    dialog.querySelector('.profile-remove-avatar').onclick = () => { generation++; avatar = ''; input.value = ''; showPreview(''); save.disabled = false; };
    dialog.querySelector('.login-cancel-button').onclick = () => dialog.close();
    dialog.addEventListener('close', () => dialog.remove());
    form.onsubmit = async event => {
      event.preventDefault();
      const name = form.elements.displayName.value.trim();
      if (!name || save.disabled) return;
      save.disabled = true;
      try {
        const result = await dataSource.updateProfile(name, avatar);
        state.user = result.user;
        updateSessionUi();
        dialog.close();
        window.dispatchEvent(new CustomEvent('opentab:auth-changed', { detail: { user: state.user, profileChanged: true } }));
      } catch { error.textContent = '個人資料更新失敗，請再試一次。'; save.disabled = false; }
    };
    document.body.append(dialog);
    dialog.showModal();
  }

  function openLoginModal(route = null) {
    if (dataSource.isLocalTest || state.user?.localTest) return;
    if (route) state.pendingRoute = route;
    loginError.textContent = '';
    loginPassword.value = '';
    loginModal.classList.add('open');
    loginModal.setAttribute('aria-hidden', 'false');
    requestAnimationFrame(() => (googleEnabled ? googleLoginButton : loginUsername).focus());
  }

  function closeLoginModal() {
    loginModal.classList.remove('open');
    loginModal.setAttribute('aria-hidden', 'true');
    loginError.textContent = '';
  }

  async function initializeAuth() {
    try {
      const result = await dataSource.session();
      state.user = result.user || null;
      if (!dataSource.isLocalTest && typeof result.googleOAuthEnabled === 'boolean') {
        googleEnabled = result.googleOAuthEnabled;
        googleLoginSection.hidden = !googleEnabled;
        loginForm.hidden = !result.legacyLoginEnabled;
        loginForm.style.display = result.legacyLoginEnabled ? '' : 'none';
        const separator = googleLoginSection.querySelector('.login-separator');
        if (separator) separator.hidden = !result.legacyLoginEnabled;
      }
      if (new URLSearchParams(location.search).has('google_error')) {
        history.replaceState(null, '', location.pathname + location.hash);
        openLoginModal();
        loginError.textContent = 'Google登入失敗，請重試或確認Drive授權。';
      }
    } catch (error) {
      console.error(error);
      state.user = null;
    }
    state.ready = true;
    updateSessionUi();
    return state.user;
  }

  async function submitLogin(event) {
    event.preventDefault();
    loginError.textContent = '';
    const submit = loginForm.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      const result = await dataSource.login(loginUsername.value.trim(), loginPassword.value);
      state.user = result.user;
      updateSessionUi();
      closeLoginModal();
      const pendingRoute = state.pendingRoute;
      state.pendingRoute = null;
      window.dispatchEvent(new CustomEvent('opentab:auth-changed', { detail: { user: state.user, pendingRoute } }));
    } catch (error) {
      console.error(error);
      loginError.textContent = loginErrorMessage(error);
      loginPassword.select();
    } finally {
      submit.disabled = false;
    }
  }

  async function logoutSession() {
    try { await dataSource.logout(); } catch (error) { console.error(error); }
    state.user = null;
    state.pendingRoute = null;
    updateSessionUi();
    window.dispatchEvent(new CustomEvent('opentab:auth-changed', { detail: { user: null, pendingRoute: '#/catalog' } }));
  }

  async function resetTestData() {
    if (!dataSource.isLocalTest || !dataSource.capabilities?.reset) return;
    await dataSource.reset();
    window.dispatchEvent(new CustomEvent('opentab:test-data-reset'));
  }

  loginForm.addEventListener('submit', submitLogin);
  loginCancel.addEventListener('click', closeLoginModal);
  loginModal.addEventListener('click', event => { if (event.target === loginModal) closeLoginModal(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && loginModal.classList.contains('open')) closeLoginModal(); });
  let googleEnabled = !dataSource.isLocalTest && Boolean(window.APP_CONFIG?.googleOAuthEnabled);
  if (googleLoginSection) googleLoginSection.hidden = !googleEnabled;
  if (googleLoginButton) {
    googleLoginButton.addEventListener('click', () => {
      if (!googleEnabled) return;
      window.location.assign('/api?action=google-start');
    });
  }

  window.authState = state;
  window.initializeAuth = initializeAuth;
  window.openLoginModal = openLoginModal;
  window.closeLoginModal = closeLoginModal;
  window.updateSessionUi = updateSessionUi;
})();
