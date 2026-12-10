import { isWorkspaceTableModule } from './workspaceNavigation';
import type { DashboardDataPayload } from './types';

const FALLBACK_PROMPTS = [
  '检查最近一次数据导入结果',
  '推荐适合当前数据的仪表盘组件',
  '检查当前数据质量和系统配置',
  '根据当前字段建议可复用指标',
  '检查当前数据源之间可建立哪些关系',
];

function addUnique(target: string[], value: string) {
  if (value && !target.includes(value)) target.push(value);
}

export function buildAgentAskExamples(payload: DashboardDataPayload): string[] {
  const examples: string[] = [];
  const tables = payload.config.navigation.filter(isWorkspaceTableModule);
  const semantics = payload.config.fieldSemantics ?? [];
  tables.slice(0, 3).forEach((table) => {
    const tableSemantics = semantics.filter((item) => item.tableKey === table.tableKey);
    const columns = payload.tableColumns[table.tableKey] ?? [];
    const timeField = tableSemantics.find((item) => item.role === 'time')?.field;
    const measureField = tableSemantics.find((item) => item.role === 'measure')?.field;
    const dimensionField = tableSemantics.find((item) => item.role === 'dimension' || item.role === 'status')?.field;
    if (timeField && measureField) {
      addUnique(examples, `分析${table.name}按${timeField}的${measureField}趋势`);
    }
    if (dimensionField && measureField) {
      addUnique(examples, `按${dimensionField}汇总${table.name}的${measureField}并生成条形图`);
    } else if (dimensionField) {
      addUnique(examples, `统计${table.name}中${dimensionField}的分布`);
    } else if (columns.length) {
      addUnique(examples, `检查${table.name}的数据质量并统计记录数`);
    }
  });
  if (tables.length >= 2) {
    addUnique(examples, `检查${tables[0].name}与${tables[1].name}有哪些可关联字段`);
  }
  FALLBACK_PROMPTS.forEach((prompt) => addUnique(examples, prompt));
  return examples;
}

export function pickAgentAskExamples(candidates: string[], count = 4): string[] {
  const shuffled = [...candidates];
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(Math.random() * (index + 1));
    [shuffled[index], shuffled[swapIndex]] = [shuffled[swapIndex], shuffled[index]];
  }
  return shuffled.slice(0, count);
}
