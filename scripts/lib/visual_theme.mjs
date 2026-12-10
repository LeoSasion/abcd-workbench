function matchesScope(value, scope) {
  return value?.userWorkspaceKey === scope.userWorkspaceKey && value?.workspaceKey === scope.workspaceKey;
}

async function loadLegacyTheme(page, theme, bootstrapUrl, scope, openDashboard) {
  const matchesBootstrap = (url) => url.origin === bootstrapUrl.origin && url.pathname === bootstrapUrl.pathname;
  let failure;
  async function projectTheme(route) {
    const request = route.request();
    if (request.method() !== 'GET') return route.continue();
    let response;
    let projection;
    try {
      const headers = request.headers();
      if (!matchesScope({
        userWorkspaceKey: headers['x-bi-user-workspace-key'], workspaceKey: headers['x-bi-workspace-key'],
      }, scope)) throw new Error('Legacy theme bootstrap request is outside the audit workspace.');
      response = await route.fetch({ maxRedirects: 0 });
      if (!response.ok()) throw new Error(`Cannot load legacy theme bootstrap: HTTP ${response.status()}`);
      const payload = await response.json();
      const { config, workspace } = payload?.dashboardData ?? {};
      const settings = config?.preferenceSettings;
      const dashboardScope = workspace ? { userWorkspaceKey: workspace.userWorkspaceKey, workspaceKey: workspace.key } : settings?.context;
      if (payload?.userWorkspaceRegistry?.activeUserWorkspaceKey !== scope.userWorkspaceKey
        || !matchesScope({
          userWorkspaceKey: payload?.workspaceRegistry?.activeUserWorkspaceKey,
          workspaceKey: payload?.workspaceRegistry?.activeWorkspaceKey,
        }, scope)
        || !matchesScope(dashboardScope, scope)
        || (settings?.context && !matchesScope(settings.context, scope))) {
        throw new Error('Legacy theme bootstrap response is outside the audit workspace.');
      }
      if (!config?.themePalettes?.some((palette) => palette.themeKey === theme.themeKey)) {
        throw new Error(`Theme ${theme.themeKey} is missing from the legacy workspace palette list.`);
      }
      config.preferences = { ...config.preferences, themeKey: theme.themeKey };
      if (settings) settings.effective = { ...settings.effective, themeKey: theme.themeKey };
      const responseHeaders = response.headers();
      delete responseHeaders['content-length'];
      delete responseHeaders['content-encoding'];
      projection = { headers: responseHeaders, json: payload };
    } catch (error) {
      failure = error;
    }
    if (response) return route.fulfill({ response, ...projection });
    return route.abort();
  }
  await page.route(matchesBootstrap, projectTheme);
  try {
    await openDashboard();
    if (failure) throw failure;
  } catch (error) {
    throw failure ?? error;
  } finally {
    await page.unroute(matchesBootstrap, projectTheme);
  }
}

export async function applyVisualTheme(page, theme, { baseUrl, scope, openDashboard }) {
  const applied = await page.evaluate((palette) => {
    if (typeof window.applyAbcdThemePalette !== 'function') return false;
    window.applyAbcdThemePalette(palette);
    return true;
  }, theme);
  if (!applied) await loadLegacyTheme(page, theme, new URL('/api/app-bootstrap', baseUrl), scope, openDashboard);
  const { key, rootMode, bodyMode } = await page.evaluate(() => ({
    key: document.documentElement.dataset.biThemeKey,
    rootMode: document.documentElement.dataset.biThemeMode,
    bodyMode: document.body.getAttribute('theme-mode'),
  }));
  const mode = theme.mode === 'dark' ? 'dark' : 'light';
  if (key !== theme.themeKey || rootMode !== mode || bodyMode !== mode) {
    throw new Error(`Theme ${theme.themeKey} was not applied by the dashboard (theme ${key || 'unset'}, root ${rootMode || 'unset'}, body ${bodyMode || 'unset'}).`);
  }
}
