import { Component, type ErrorInfo, type ReactNode } from 'react';
import Button from './Button';
import { IconPlus, IconRefresh } from '@douyinfe/semi-icons';

type WorkspaceLoadBoundaryProps = {
  children: ReactNode;
  label: string;
  resetKey: string;
};

type WorkspaceLoadBoundaryState = {
  error: Error | null;
};

export class WorkspaceLoadBoundary extends Component<WorkspaceLoadBoundaryProps, WorkspaceLoadBoundaryState> {
  state: WorkspaceLoadBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): WorkspaceLoadBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`Failed to load ${this.props.label}`, error, info.componentStack);
  }

  componentDidUpdate(previousProps: WorkspaceLoadBoundaryProps) {
    if (this.state.error && previousProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  render() {
    if (this.state.error) {
      return (
        <section className="workspace-load-state error" role="alert">
          <strong>{this.props.label}暂时无法打开</strong>
          <span>页面资源加载失败，请重新加载后继续。</span>
          <Button theme="solid" icon={<IconRefresh />} onClick={() => window.location.reload()}>重新加载</Button>
        </section>
      );
    }
    return this.props.children;
  }
}

export function WorkspaceLoading({ label }: { label: string }) {
  return (
    <section className="workspace-load-state" role="status" aria-live="polite" aria-busy="true">
      <strong>正在打开{label}</strong>
    </section>
  );
}

export function WorkspaceEmpty({ title, description, actionLabel, onAction }: {
  title: string;
  description: string;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return <section className="workspace-load-state workspace-empty"><strong>{title}</strong><span>{description}</span>{actionLabel && onAction && <Button theme="solid" icon={<IconPlus />} onClick={onAction}>{actionLabel}</Button>}</section>;
}
