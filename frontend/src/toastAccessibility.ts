const TOAST_TYPE_LABELS: Record<string, string> = {
  warning: '警告',
  error: '错误',
  success: '成功',
  info: '提示',
};

function improveToast(toast: HTMLElement) {
  const type = Object.keys(TOAST_TYPE_LABELS).find((item) => toast.classList.contains(`semi-toast-${item}`)) ?? 'info';
  const message = toast.querySelector<HTMLElement>('.semi-toast-content-text')?.innerText.trim() || '通知';
  toast.setAttribute('aria-label', `${TOAST_TYPE_LABELS[type]}：${message}`);
  const closeButton = toast.querySelector<HTMLButtonElement>('.semi-toast-close-button button');
  if (closeButton) {
    closeButton.setAttribute('aria-label', '关闭通知');
    closeButton.title = '关闭通知';
  }
}

function improveToastsWithin(root: ParentNode) {
  if (root instanceof HTMLElement && root.classList.contains('semi-toast')) improveToast(root);
  root.querySelectorAll<HTMLElement>('.semi-toast').forEach(improveToast);
}

export function installToastAccessibility() {
  let toastRoot: HTMLElement | null = null;
  let toastObserver: MutationObserver | null = null;
  const observeToastRoot = () => {
    const nextRoot = document.querySelector<HTMLElement>('.semi-toast-wrapper');
    if (!nextRoot || nextRoot === toastRoot) return;
    toastObserver?.disconnect();
    toastRoot = nextRoot;
    improveToastsWithin(nextRoot);
    toastObserver = new MutationObserver((records) => {
      records.forEach((record) => {
        if (record.type === 'characterData') {
          const toast = record.target.parentElement?.closest<HTMLElement>('.semi-toast');
          if (toast) improveToast(toast);
          return;
        }
        record.addedNodes.forEach((node) => {
          if (node instanceof HTMLElement) improveToastsWithin(node);
        });
      });
    });
    toastObserver.observe(nextRoot, { childList: true, subtree: true, characterData: true });
  };
  observeToastRoot();
  const rootObserver = new MutationObserver(() => {
    if (toastRoot && !toastRoot.isConnected) {
      toastObserver?.disconnect();
      toastObserver = null;
      toastRoot = null;
    }
    observeToastRoot();
  });
  // Toast.config mounts the wrapper inside the viewport live root rather than
  // directly under body, so discovery must include nested portal containers.
  rootObserver.observe(document.body, { childList: true, subtree: true });
  return () => {
    rootObserver.disconnect();
    toastObserver?.disconnect();
  };
}
