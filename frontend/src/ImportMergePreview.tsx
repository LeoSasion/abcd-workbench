import { formatCompactNumber } from './dashboardModel';
import ImportMergeReview, { ImportShopAdvice } from './ImportMergeReview';
import type { PersistentImportJob } from './importApi';
import type { ImportConflictRule, ImportShopCheck, ImportUniqueKeyProfile, ModuleImportMatch, ModuleImportPreview } from './types';

function sameStringList(left: string[] = [], right: string[] = []): boolean {
  if (left.length !== right.length) return false;
  return left.every((item, index) => item === right[index]);
}

export default function ImportMergePreview({
  selectedMatch, currentRulePreview, uniqueFields, conflictRule, targetTableKey, job, onSelectKeys, disabled,
}: {
  selectedMatch?: ModuleImportMatch;
  currentRulePreview: ModuleImportPreview['customRulePreview'];
  uniqueFields: string[];
  conflictRule: ImportConflictRule;
  targetTableKey: string;
  job?: PersistentImportJob;
  onSelectKeys?: (fields: string[]) => void;
  disabled?: boolean;
}) {
  const selectedPolicyFields = selectedMatch?.policy?.uniqueFields ?? [];
  const selectedPolicyRule = selectedMatch?.policy?.conflictRule ?? 'overwrite';
  const selectedPolicyQuality = selectedMatch?.policyQuality ?? null;
  const selectedPolicyMergePlan = selectedMatch?.policyMergePlan ?? null;
  const matchingJob = job?.action === 'merge' && job.tableKey === targetTableKey
    && job.conflictRule === conflictRule && sameStringList(uniqueFields, job.uniqueFields) ? job : undefined;
  const failed = matchingJob?.status === 'failed' && matchingJob.error?.details?.code === 'IMPORT_TARGET_KEY_AMBIGUOUS'
    ? matchingJob.error.details : undefined;
  const canUseCurrentRulePreview = Boolean(
    currentRulePreview && !failed
    && currentRulePreview.tableKey === targetTableKey
    && currentRulePreview.conflictRule === conflictRule
    && sameStringList(uniqueFields, currentRulePreview.uniqueFields),
  );
  const canUsePolicyQuality = Boolean(
    selectedPolicyQuality && !failed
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
  const review = canUseCurrentRulePreview ? currentRulePreview?.mergePlan?.review : undefined;
  const shopCheck = review?.shopCheck ?? (failed?.shopCheck as ImportShopCheck | undefined);
  return (
    <div className="import-section">
      {shopCheck?.blocked && <strong>目标表「{selectedMatch?.tableName || targetTableKey}」 · {uniqueFields.join(' ＋ ')} · {conflictRule === 'fillEmpty' ? '补空' : '覆盖'}</strong>}
      {shopCheck && <ImportShopAdvice check={shopCheck} disabled={disabled} onSelectKeys={onSelectKeys} />}
      {review?.shopIdentity && <span>
        店铺编号字段 {review.shopIdentity.identityFields.join('、')}，另有 {review.shopIdentity.labelFields.join('、')}。
        {review.shopIdentity.byId ? '本次按编号匹配，请核对同店标记或名称的变化。' : '请核对所选唯一键能否区分店铺。'}
      </span>}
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
      {mergePlan?.recoveryRequired && <span>将先创建恢复点，再更新已有记录。</span>}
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
              {conflictRule === 'abort' ? '文件内有重复唯一键，当前规则会终止整批导入。' : '文件内同一非空键只使用最后一行参与合并。'}
            </div>
          )}
          {uniqueKeyQuality.emptyKeyRows > 0 && (
            <div className="import-warning danger">
              {formatCompactNumber(uniqueKeyQuality.emptyKeyRows)} 行整组唯一键为空，无法判重。{!mergePlan?.willAbort && '导入时将作为新记录。'}
            </div>
          )}
          {mergePlan && (
            <div className={mergePlan.willAbort ? 'import-merge-plan danger' : 'import-merge-plan'}>
              <article>
                <span>预计新增</span>
                <strong>{formatCompactNumber(mergePlan.willAbort ? 0 : mergePlan.insertedRows)}</strong>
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
              {mergePlan.willAbort && !shopCheck?.blocked && (
                <div className="import-warning danger">
                  当前规则遇重复即终止；预检已发现冲突，执行将取消。
                </div>
              )}
              {!mergePlan.willAbort && mergePlan.conflictRule === 'overwrite'
                && (mergePlan.existingConflictRows ?? 0) > mergePlan.overwrittenRows && (
                <div className="import-warning">
                  {formatCompactNumber(mergePlan.existingConflictRows ?? 0)} 条历史重复记录将由本次 {formatCompactNumber(mergePlan.overwrittenRows)} 行覆盖清理，导入后总行数可能下降。
                </div>
              )}
            </div>
          )}
          {review && review.sampleRows.length > 0 && matchingJob?.status === 'preview-ready' && matchingJob.planDigest && (
              <ImportMergeReview key={matchingJob.jobKey + matchingJob.planDigest} job={matchingJob} count={review.sampleRows.length} />
            )}
        </>
      ) : (
        <div className="import-warning">
          {failed ? '目标表有重复唯一键，无法按当前规则合并。请调整唯一键后重新预演。'
            : '请先预演当前规则，核对唯一键、冲突数量和记录变化。'}
        </div>
      )}
    </div>
  );
}
