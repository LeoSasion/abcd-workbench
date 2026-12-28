import { display } from './apparelResults';
import { ruleFields, type RuleInputs, type trackingFigures } from './reviewTracking';

export function RuleFields({ inputs, errors, disabled, days, onChange }: {
  inputs: RuleInputs; errors: RuleInputs; disabled: boolean; days: number; onChange: (next: RuleInputs) => void;
}) {
  return <section aria-label="目标与预警" className="apparel-dates">
    <div className="apparel-heading">
      <strong>目标与预警</strong>
      <small>选填，留空停用。按来源表币种和数量单位计算，{days === 7 ? '本期目标为日目标 × 7' : '本期目标为日目标'}。</small>
    </div>
    <div className="apparel-inputs review-rules">
      {ruleFields.map(([key, label, percent]) =>
        <label key={key}>
          {label + (percent ? '（%）' : '')}
          <input inputMode="decimal" autoComplete="off" placeholder={percent ? '0.01 至 100' : '未设置'}
            value={inputs[key] ?? ''} disabled={disabled} aria-invalid={!!errors[key]}
            aria-describedby={errors[key] ? key + '-error' : undefined}
            onChange={e => onChange({ ...inputs, [key]: e.target.value })} />
          {errors[key] && <small id={key + '-error'} role="alert">{errors[key]}</small>}
        </label>)}
    </div>
    <small>降幅达到阈值时预警。只比较两期每天均有交易、前期净值为正的对象，店铺按编号匹配。</small>
  </section>;
}

export function ReviewTrackingPanel({ data }: { data: ReturnType<typeof trackingFigures> }) {
  if (!data) return null;
  const { targets, alerts, shops, days, unit } = data;
  return <section className="review-tracking" aria-label="目标达成与经营预警">
    {!!targets.length && <>
      <div className="apparel-heading"><strong>目标达成</strong><small>本期目标按日目标 × {days} 天计算</small></div>
      <div className="apparel-breakdown">
        <table aria-label="目标达成"><thead><tr><th>指标</th><th>本期目标</th><th>实际值</th><th>达成率</th><th>目标差额</th></tr></thead>
          <tbody>{targets.map(row => <tr key={row.metric}>
            <th scope="row">{row.label} <small>{row.units}</small></th>
            <td>{display(row.goal)}</td><td>{display(row.actual)}</td>
            <td>{row.attainment != null && <progress aria-label={row.label + '达成率'} max={100}
              value={Math.max(0, Math.min(100, row.attainment))} aria-valuetext={row.progress} />}
              <strong>{row.progress}</strong></td>
            <td>{row.status}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </>}
    {!!alerts.length && <div className="apparel-heading">
      <strong>经营预警</strong><small>两期各需 {days} 天交易记录，前期净值须为正。单店分别核对。</small>
    </div>}
    {alerts.map(({ text, hit }) => <p key={text} className={hit ? 'apparel-alert' : undefined}>{text}</p>)}
    {!!shops.length && <>
      <div className="apparel-breakdown">
        <table aria-label="需核对的店铺"><thead><tr>
          <th>店铺净销量 <small>{unit}</small></th><th>前期</th><th>本期</th><th>减少量</th><th>降幅</th><th>销售量变化</th><th>退货量变化</th>
        </tr></thead><tbody>
          {shops.slice(0, 5).map(row => <tr key={row.id}>
            <th scope="row">{row.label}</th><td>{display(row.previous)}</td><td>{display(row.actual)}</td>
            <td>{display(row.loss)}</td><td>{display(row.dropPct)}%</td>
            <td>{row.sold}</td><td>{row.returned}</td>
          </tr>)}
        </tbody></table>
      </div>
      <small>{shops.length > 5 && '显示净销量减少最多的 5 家，完整清单见 CSV。'}销售量和退货量变化均为本期减前期。请核对销售出库、退货和数据完整性。</small>
    </>}
  </section>;
}
