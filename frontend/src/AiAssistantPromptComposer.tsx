import Button from './Button';
import { IconApps, IconDeleteStroked, IconEdit, IconListView } from '@douyinfe/semi-icons';

type AiAssistantPromptComposerProps = {
  prompt: string;
  expanded: boolean;
  keepSession: boolean;
  examples: string[];
  placeholder: string;
  busy: boolean;
  matchConfirming: boolean;
  actionLogCount: number;
  onPromptChange: (prompt: string) => void;
  onExpandedChange: (expanded: boolean) => void;
  onKeepSessionChange: (enabled: boolean) => void;
  onOpenHistory: () => void;
  onClear?: () => void;
  onSubmit: () => void;
};

export function AiAssistantPromptComposer({
  prompt,
  expanded,
  keepSession,
  examples,
  placeholder,
  busy,
  matchConfirming,
  actionLogCount,
  onPromptChange,
  onExpandedChange,
  onKeepSessionChange,
  onOpenHistory,
  onClear,
  onSubmit,
}: AiAssistantPromptComposerProps) {
  return (
    <div className="agent-prompt-card">
      <div className="agent-prompt-head">
        <div className="agent-prompt-title-row">
          <label htmlFor="agent-prompt-input"><strong>{expanded ? '输入你想分析的问题' : '当前问题'}</strong></label>
          <label className={`agent-session-toggle${keepSession ? ' active' : ''}`}>
            <input type="checkbox" checked={keepSession} onChange={(event) => onKeepSessionChange(event.currentTarget.checked)} />
            <span>会话保持</span>
            <em>{keepSession ? '开' : '关'}</em>
          </label>
        </div>
        {expanded && <span>支持数据分析、导入排查、仪表盘建议、跨表关系和系统体检。</span>}
      </div>
      {expanded ? (
        <>
          <textarea
            id="agent-prompt-input"
            className="agent-prompt-input"
            value={prompt}
            placeholder={placeholder}
            onChange={(event) => onPromptChange(event.currentTarget.value)}
            onKeyDown={(event) => {
              if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
                event.preventDefault();
                if (!busy && !matchConfirming) onSubmit();
              }
            }}
          />
          <div className="agent-example-row">
            {examples.map((example) => <button key={example} type="button" onClick={() => onPromptChange(example)}>{example}</button>)}
          </div>
        </>
      ) : (
        <div className="agent-prompt-summary">
          <span>{prompt}</span>
          <Button size="small" icon={<IconEdit />} onClick={() => onExpandedChange(true)}>编辑问题</Button>
        </div>
      )}
      <div className="agent-actions">
        <span>{expanded ? `${prompt.trim().length} / 2000 字` : '已提交'}</span>
        <div className="agent-action-buttons">
          <Button className="agent-history-open-button" icon={<IconListView />} onClick={onOpenHistory}>
            操作记录{actionLogCount ? ` ${actionLogCount}` : ''}
          </Button>
          <Button icon={<IconDeleteStroked />} disabled={!onClear} onClick={onClear}>清空会话</Button>
          {expanded && (
            <Button theme="solid" icon={<IconApps />} loading={busy} disabled={!prompt.trim() || busy || matchConfirming} onClick={onSubmit}>
              生成分析计划
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
