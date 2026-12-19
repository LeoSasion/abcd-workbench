import { formatCompactNumber } from './dashboardModel';
import type { ImportConflictRule, ImportUniqueKeyProfile, ModuleImportMatch, ModuleImportPreview } from './types';

function sameStringList(left: string[] = [], right: string[] = []): boolean {
  if (left.length !== right.length) return false;
  return left.every((item, index) => item === right[index]);
}

export default function ImportMergePreview({
  selectedMatch, currentRulePreview, uniqueFields, conflictRule, targetTableKey,
}: {
  selectedMatch?: ModuleImportMatch;
  currentRulePreview: ModuleImportPreview['customRulePreview'];
  uniqueFields: string[];
  conflictRule: ImportConflictRule;
  targetTableKey: string;
}) {
  const selectedPolicyFields = selectedMatch?.policy?.uniqueFields ?? [];
  const selectedPolicyRule = selectedMatch?.policy?.conflictRule ?? 'overwrite';
  const selectedPolicyQuality = selectedMatch?.policyQuality ?? null;
  const selectedPolicyMergePlan = selectedMatch?.policyMergePlan ?? null;
  const canUseCurrentRulePreview = Boolean(
    currentRulePreview
    && currentRulePreview.tableKey === targetTableKey
    && currentRulePreview.conflictRule === conflictRule
    && sameStringList(uniqueFields, currentRulePreview.uniqueFields),
  );
  const canUsePolicyQuality = Boolean(
    selectedPolicyQuality
    && uniqueFields.length > 0
    && sameStringList(uniqueFields, selectedPolicyFields),
  );
  const canUsePolicyMergePlan = canUsePolicyQuality && selectedPolicyRule === conflictRule;
  const uniqueKeyQuality = (
    canUseCurrentRulePreview
      ? currentRulePreview?.quality ?? null
      : canUsePolicyQuality ? selectedPolicyQuality as ImportUniqueKeyProfile : null
  );
  const mergePlan = (
    canUseCurrentRulePreview && currentRulePreview?.mergePlan?.canEstimate
      ? currentRulePreview.mergePlan
      : canUsePolicyMergePlan && selectedPolicyMergePlan?.canEstimate ? selectedPolicyMergePlan : null
  );
  const hasExactRulePreview = Boolean(canUseCurrentRulePreview || canUsePolicyMergePlan);
  return (
    <div className="import-section">
      <div className="import-section-title">
        <strong>唯一键质量</strong>
        <span>
          {canUseCurrentRulePreview
            ? '按当前唯一键和冲突规则预估。'
            : canUsePolicyMergePlan
              ? '按目标表已保存的导入策略预估。'
              : canUsePolicyQuality
                ? '冲突规则已变化，建议重新预估。'
                : selectedPolicyQuality
                  ? '唯一键已变化，建议重新预估。'
                  : '目标表暂无唯一键质量数据。'}
        </span>
      </div>
      <div className="import-rule-preview-actions">
        <span>{hasExactRulePreview
          ? '当前页面显示的新增、覆盖、跳过数量与这组规则一致。'
          : '预演检测不会写入数据，只会按当前选择计算预计结果。'}</span>
      </div>
      {uniqueKeyQuality ? (
        <>
          <div className="import-key-quality">
            <article>
              <span>有效唯一键</span>
              <strong>{formatCompactNumber(uniqueKeyQuality.validKeyRows)}</strong>
              <em>/ {formatCompactNumber(uniqueKeyQuality.totalRows)} 行</em>
            </article>
            <article className={uniqueKeyQuality.duplicateRowsInFile ? 'warning' : ''}>
              <span>文件内重复</span>
              <strong>{formatCompactNumber(uniqueKeyQuality.duplicateRowsInFile)}</strong>
              <em>{formatCompactNumber(uniqueKeyQuality.duplicateKeyCount)} 组重复键</em>
            </article>
            <article className={uniqueKeyQuality.emptyKeyRows ? 'danger' : ''}>
              <span>整组为空</span>
              <strong>{formatCompactNumber(uniqueKeyQuality.emptyKeyRows)}</strong>
              <em>无法判断是否重复</em>
            </article>
            <article className={uniqueKeyQuality.partialEmptyKeyRows ? 'safe' : ''}>
              <span>部分空字段</span>
              <strong>{formatCompactNumber(uniqueKeyQuality.partialEmptyKeyRows)}</strong>
              <em>仍按组合键匹配</em>
            </article>
          </div>
          {uniqueKeyQuality.partialEmptyKeyRows > 0 && (
            <div className="import-warning">
              {formatCompactNumber(uniqueKeyQuality.partialEmptyKeyRows)} 行含部分空字段，仍参与组合键匹配；只有整组为空时无法判重。
            </div>
          )}
          {uniqueKeyQuality.duplicateRowsInFile > 0 && (
            <div className="import-warning danger">
              文件内有重复唯一键；覆盖时保留最后一行。
            </div>
          )}
          {uniqueKeyQuality.emptyKeyRows > 0 && (
            <div className="import-warning danger">
              {formatCompactNumber(uniqueKeyQuality.emptyKeyRows)} 行整组唯一键为空，无法判重，将作为新记录导入。
            </div>
          )}
          {mergePlan && (
            <div className={mergePlan.willAbort ? 'import-merge-plan danger' : 'import-merge-plan'}>
              <article>
                <span>预计新增</span>
                <strong>{formatCompactNumber(mergePlan.insertedRows)}</strong>
                <em>新记录</em>
              </article>
              <article>
                <span>{mergePlan.conflictRule === 'fillEmpty' ? '预计补齐' : '预计覆盖'}</span>
                <strong>{formatCompactNumber(mergePlan.conflictRule === 'fillEmpty' ? mergePlan.updatedRows : mergePlan.overwrittenRows)}</strong>
                <em>{mergePlan.conflictRule === 'fillEmpty' ? '补空值行' : '已有记录'}</em>
              </article>
              <article>
                <span>预计跳过</span>
                <strong>{formatCompactNumber(mergePlan.skippedRows)}</strong>
                <em>不写入</em>
              </article>
              <article>
                <span>导入后行数</span>
                <strong>{formatCompactNumber(mergePlan.afterRows)}</strong>
                <em>当前 {formatCompactNumber(mergePlan.beforeRows)} 行</em>
              </article>
              {mergePlan.willAbort && (
                <div className="import-warning danger">
                  当前规则遇重复即终止；预检已发现冲突，执行将取消。
                </div>
              )}
              {mergePlan.conflictRule === 'overwrite'
                && (mergePlan.existingConflictRows ?? 0) > mergePlan.overwrittenRows && (
                <div className="import-warning">
                  {formatCompactNumber(mergePlan.existingConflictRows ?? 0)} 条历史重复记录将由本次 {formatCompactNumber(mergePlan.overwrittenRows)} 行覆盖清理，导入后总行数可能下降。
                </div>
              )}
            </div>
          )}
        </>
      ) : (
        <div className="import-warning">
          当前选择的唯一键还没有预检摘要。可以继续导入，后端会按这组字段执行去重，并把检查结果写入导入任务日志。
        </div>
      )}
    </div>
  );
}
