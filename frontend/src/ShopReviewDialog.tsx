import { Fragment, useMemo, useState } from 'react';
import { IconChevronDown, IconChevronRight, IconSearch, IconDownload } from '@douyinfe/semi-icons';
import Button from './Button';
import { AppDialogFrame } from './AppDialogFrame';
import type { ReviewReport } from './apparelApi';
import { display } from './apparelResults';
import { downloadCsv } from './fileDownload';
import { changeRate, shopCsv, shopGroups, shopRows, signedQty, type ShopRow } from './reviewShops';
import './styles-shop-review.css';

const pageSize = 10;
type Group = keyof ReturnType<typeof shopGroups>;
type Props = { report: ReviewReport; current: string; compare: string; onClose: () => void };

function Breakdown({ row }: { row: ShopRow }) {
  const { a, b, sold, returns, change } = row;
  const steps = [
    ['销售量变化', b.sold, a.sold, sold],
    ['退货影响', b.returned, a.returned, returns],
    ['净销量变化', b.net, a.net, change],
  ] as const;
  return <div className="shop-math">
    {steps.map(([label, previous, actual, delta]) => <div key={label}>
      <strong>{label}　{signedQty(delta)}</strong>
      <span>前期 {display(previous)}　→　本期 {display(actual)}</span>
    </div>)}
    <p>{row.currentDays != null && `交易天数　前期 ${row.priorDays} 天，本期 ${row.currentDays} 天。`}
      {row.reason && row.reason + '，不计降幅。'}
      {change == null ? '请核对该店铺两期的出库、售后记录及绑定表。'
        : sold == null || returns == null ? '缺少销售或退货明细，暂不能拆分变化。'
        : '退货影响为前期退货量减本期退货量，退货增加会抵减净销量。'}</p>
  </div>;
}

export default function ShopReviewDialog({ report, current, compare, onClose }: Props) {
  const [filter, setFilter] = useState<Group>('全部');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const [expanded, setExpanded] = useState<string | null>(null);
  const all = useMemo(() => shopRows(report), [report]);
  const groups = useMemo(() => shopGroups(all, search), [all, search]);
  const threshold = report.tracking?.shopAlerts?.threshold;
  const unit = report.definition.units.unit || '原表单位';
  const rows = groups[filter];
  const offset = page * pageSize;
  const scale = rows.reduce((n, r) => Math.max(n, Math.abs(r.change ?? 0)), 0);
  function go(index: number) {
    setExpanded(null);
    setPage(index);
  }
  function download() {
    const csv = shopCsv(report, rows);
    downloadCsv(csv.filename, csv.columns, csv.rows);
  }
  return <AppDialogFrame title="店铺净销量核对" ariaLabel="店铺净销量核对" eyebrow={current + '　对比 ' + compare}
    onClose={onClose} modalClassName="shop-review" actions={<>
      <Button onClick={onClose}>返回复盘</Button>
      <Button theme="solid" icon={<IconDownload />} onClick={download} disabled={!rows.length}>
        {'导出 ' + rows.length + ' 家店铺 CSV'}
      </Button>
    </>}>
    <div className="shop-tools">
      <div role="group" aria-label="核对范围">
        {(Object.keys(groups) as Group[]).map(key => key === '预警' && !threshold ? null
          : <button type="button" key={key} aria-pressed={filter === key}
            onClick={() => { setFilter(key); go(0); }}>{key} <b>{groups[key].length}</b></button>)}
      </div>
      <label><IconSearch aria-hidden="true" />
        <input type="search" aria-label="搜索店铺" placeholder="店铺名、曾用名或编号" value={search}
          onChange={e => { setSearch(e.target.value); go(0); }} />
      </label>
    </div>
    <div className="shop-context">
      <span>数量单位　{unit}　·　按净销量变化从低到高排列</span>
      <span>{threshold ? '净销量降幅 ≥ ' + display(threshold) + '% 时预警' : '本次未设置店铺降幅预警'}</span>
    </div>
    {rows.length ? <div className="shop-scroll" key={filter + ':' + page + ':' + search}>
      <table aria-label="店铺两期核对"><thead><tr>
        <th>店铺 / 编号</th><th>前期净销量</th><th>本期净销量</th><th aria-sort="ascending">净销量变化 ↑</th>
        <th>变化率</th><th>销售量变化</th><th>退货影响</th><th>预警判断</th>
      </tr></thead>
      <tbody>{rows.slice(offset, offset + pageSize).map((r, index) => {
        const open = expanded === r.id;
        const previous = r.b.name && r.b.name !== r.name && r.b.name !== r.id;
        const title = r.name === r.id ? r.id : r.name + ' · ' + r.id;
        return <Fragment key={r.id}>
          <tr className={open ? 'active' : ''}>
            <th scope="row"><button type="button" aria-label={'核对 ' + title} aria-expanded={open}
              aria-controls={open ? 'shop-details-' + index : undefined} onClick={() => setExpanded(open ? null : r.id)}>
              {open ? <IconChevronDown aria-hidden="true" /> : <IconChevronRight aria-hidden="true" />}
              <span>{r.name}{r.name !== r.id && <small>{r.id}</small>}{previous && <small>前期名　{r.b.name}</small>}</span>
            </button></th>
            <td>{display(r.b.net)}</td><td>{display(r.a.net)}</td>
            <td><div className="shop-delta">
              {r.change != null && scale > 0 && <span aria-hidden="true">
                <i className={r.change < 0 ? 'loss' : ''} style={{ width: Math.abs(r.change) / scale * 50 + '%' }} />
              </span>}
              <strong>{signedQty(r.change)}</strong>
            </div></td>
            <td>{changeRate(r, threshold)}</td><td>{signedQty(r.sold)}</td><td>{signedQty(r.returns)}</td>
            <td>{r.alerted ? <strong className="shop-alert">{r.status}</strong> : r.status}</td>
          </tr>
          {open && <tr><td colSpan={8} id={'shop-details-' + index}><Breakdown row={r} /></td></tr>}
        </Fragment>;
      })}</tbody></table>
    </div> : <div className="shop-empty" role="status">
      <strong>{all.length ? '没有符合条件的店铺' : '两期均未找到店铺记录'}</strong>
      {all.length ? <Button onClick={() => { setFilter('全部'); setSearch(''); go(0); }}>查看全部店铺</Button>
        : <span>请核对出库、售后和店铺库存表的日期与编号。</span>}
    </div>}
    <div className="shop-foot">
      <span>展开店铺核对变化。退货影响为前期减本期，缺失值显示为「—」。</span>
      <div>
        <span role="status">{rows.length ? (offset + 1) + '–' + Math.min(rows.length, offset + pageSize) + ' / ' : ''}{rows.length} 家</span>
        {rows.length > pageSize && <>
          <Button size="small" disabled={!page} onClick={() => go(page - 1)}>上一页</Button>
          <Button size="small" disabled={offset + pageSize >= rows.length} onClick={() => go(page + 1)}>下一页</Button>
        </>}
      </div>
    </div>
  </AppDialogFrame>;
}
