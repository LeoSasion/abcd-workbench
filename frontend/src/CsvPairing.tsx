import { useRef, useState, type ReactNode } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { TABLE_QUERY_EXPORT_LIMIT } from './useTableQueryResult';

// Read both standalone and packaged notes. Only the fixed header and version
// block are authoritative, never the filename, displayed totals or short tags.
async function read(file: File, detail: boolean) {
  if (!/\.txt$/i.test(file.name) || file.size > 524288) return;
  try {
    const lines = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()).split(/\r?\n/);
    const rows = /^源表 (\d+) 行 · 匹配 (\d+) 行$/.exec(lines[5]);
    const summary = (detail ? /^明细实交 (\d+) 行 · (?:全部匹配记录|未交 (\d+) 行)$/
      : /^透视实交 (\d+) 行 · (\d+) 个行组合( · 分组可能不全)?$/).exec(lines[6]);
    if (!rows || !summary || !lines[0].startsWith('ABCD 数据交接说明 · ')) return;
    const versions = lines.filter(line => /^(来源|范围|查询)版本/.test(line));
    if (versions.length !== 3 || !['来源','范围','查询'].every((label,i) =>
      versions[i].startsWith(label + '版本  ') && /^[a-f0-9]{64}$/.test(versions[i].slice(6)))) return;
    const total = +rows[1], matched = +rows[2], sent = +summary[1], other = +(summary[2] ?? 0);
    if (![total, matched, sent, other].every(Number.isSafeInteger) || matched > total || !sent) return;
    if (detail ? sent !== Math.min(matched, TABLE_QUERY_EXPORT_LIMIT) || sent + other !== matched
      : !other || other > matched || (sent !== other && sent !== other + 1)) return;
    return { total, matched, sent, source: versions[0], range: versions[1], limited: !!summary[3] };
  } catch { return; }
}

export default function CsvPairing({ close }: { close: () => void }) {
  const detail = useRef<HTMLInputElement>(null), pivots = useRef<HTMLInputElement>(null);
  const attempt = useRef(0);
  const [result, report] = useState<ReactNode>();
  async function check() {
    const id = ++attempt.current;
    const file = detail.current?.files?.[0], files = Array.from(pivots.current?.files ?? []);
    if (files.length > 20) return report('一次最多核对 20 份透视说明。');
    if (!file || !files.length) return report(null);
    report('正在核对…');
    const [base, ...notes] = await Promise.all([read(file, true), ...files.map(f => read(f, false))]);
    if (id !== attempt.current) return;
    if (!base) return report('明细证据不足，请重新选择原始明细说明。');
    const reasons = notes.map(item => !item ? '证据不足，请选择原始透视说明'
      : item.source !== base.source || item.total !== base.total ? '不匹配 · 来源不同'
      : item.range !== base.range ? '不匹配 · 统计范围不同，请核对账期和筛选'
      : item.matched !== base.matched ? '不匹配 · 匹配行数不同' : '');
    const count = reasons.filter(reason => !reason).length;
    report(<>
      <strong>{count ? '范围一致 ' + count + ' 份' : '未找到范围一致的透视说明'}</strong>
      <p>明细实交 {base.sent} / {base.matched} 行{base.sent < base.matched && ' · 明细截断，不能核对完整总计'}</p>
      {files.map((f,i) => <p key={i}><bdi>{f.name}</bdi><br />
        <b>{reasons[i] || '范围一致'}</b>{notes[i]?.limited && ' · 透视分组可能不全'}</p>)}
    </>);
  }
  return <AppDialogFrame ariaLabel="核对交接说明" eyebrow="本地只读" title="核对交接说明" onClose={close}
    actions={<Button onClick={close}>完成</Button>}>
    <small>选择导出的 TXT 或解压后的说明，每份不超过 512 KB。仅比对来源版本、范围版本和匹配行数。查询版本可不同，不核实 CSV 内容或金额。</small>
    <label className="app-modal-field"><span>明细说明</span>
      <input ref={detail} type="file" accept=".txt" onChange={check} /></label>
    <label className="app-modal-field"><span>透视说明（可多选）</span>
      <input ref={pivots} type="file" accept=".txt" multiple onChange={check} /></label>
    <div className="app-modal-meta" role="status" style={{overflowWrap: 'anywhere'}}>{result || '请同时选择明细和透视说明。'}</div>
  </AppDialogFrame>;
}
