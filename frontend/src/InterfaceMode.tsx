import { createContext, useContext, useEffect, useLayoutEffect, useState, type ReactNode } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconApps } from '@douyinfe/semi-icons';

export function readInterfaceMode(url: string) {
  return new URL(url).searchParams.get('ui') === 'studio' ? 'studio' : 'classic';
}
type Mode = ReturnType<typeof readInterfaceMode>;
const InterfaceContext = createContext<{ mode: Mode; choose: (mode: Mode) => void }>({
  mode: 'classic', choose: () => undefined,
});

export const useStudio = () => useContext(InterfaceContext).mode === 'studio';

// The URL belongs to one tab. No shared setting or second workspace session is needed.
export function InterfaceProvider({ children, dirty }: { children: ReactNode; dirty: boolean }) {
  const [mode, setMode] = useState<Mode>(() => readInterfaceMode(window.location.href));
  useLayoutEffect(() => {
    const root = document.documentElement;
    root.dataset.biUi = mode;
    if (mode === 'studio') {
      void import('./studio/skin').catch(() => Toast.error('新版样式加载失败，可在更多中切回经典版'));
    }
    return () => { delete root.dataset.biUi; };
  }, [mode]);
  useEffect(() => {
    const sync = () => setMode(readInterfaceMode(window.location.href));
    window.addEventListener('popstate', sync);
    return () => window.removeEventListener('popstate', sync);
  }, []);
  function choose(next: Mode) {
    if (next === mode) return;
    const url = new URL(window.location.href);
    url.searchParams.set('ui', next);
    window.history.replaceState(window.history.state, '', url);
    setMode(next);
    if (dirty) Toast.warning('当前仪表盘草稿已保留，请记得保存改动');
  }
  return <InterfaceContext.Provider value={{ mode, choose }}>{children}</InterfaceContext.Provider>;
}

export function InterfaceSwitch({ menu = false }: { menu?: boolean }) {
  const { mode, choose } = useContext(InterfaceContext);
  const studio = mode === 'studio';
  const switchLabel = studio ? '切换到 Classic 经典版' : '切换到 Studio 新版';
  if (menu) return <button type="button" className="topbar-more-item interface-switch" aria-label={switchLabel} onClick={() => choose(studio ? 'classic' : 'studio')}>
    <IconApps aria-hidden="true" /><span>{switchLabel}</span>
  </button>;
  return <div className="interface-choice" role="group" aria-label="界面版本">
    <strong>界面版本 <small>仅当前标签页</small></strong>
    <button type="button" aria-pressed={!studio} onClick={() => choose('classic')}>Classic 经典版</button>
    <button type="button" aria-pressed={studio} onClick={() => choose('studio')}>Studio 新版</button>
  </div>;
}
