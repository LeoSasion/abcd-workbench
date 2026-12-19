// Only choose columns already present in this specific table. Never join or infer amounts.
export function reviewPresets(columns: string[]) {
  const available = new Set(columns);
  const pick = (...fields: string[]) => fields.filter(name => available.has(name));
  const orders = pick('订单编号', '订单号', '订单ID', '订单id', '主订单编号', '主订单号', '子订单编号', '子订单号');
  const items = pick('商品名称', '商品编号', '商品ID', '商品id', '商品数量', '购买数量', '数量');
  const paid = pick('支付金额', '实付金额', '实付款', '订单金额', '退款金额');
  const status = pick('订单状态', '支付状态', '售后状态', '退款状态');
  const dates = pick('下单时间', '订单提交时间', '付款时间', '支付时间');
  const settlementIds = pick('结算单号', '结算编号', '交易单号', '流水号', '结算日期', '结算时间', '核对日期');
  const settlement = pick('结算金额', '实际结算金额', '实收金额', '实际服务费收入', '服务费', '手续费');
  const presets: { name: string; columns: string[] }[] = [];
  if (orders.length && (paid.length || status.length || items.length)) {
    presets.push({ name: '订单核对', columns: [...orders, ...status, ...items, ...paid, ...dates] });
  }
  if (settlement.length && (orders.length || settlementIds.length)) {
    presets.push({ name: '结算核对', columns: [...settlementIds, ...orders, ...pick('结算状态'), ...paid, ...settlement, ...pick('预估服务费收入', '服务费率')] });
  }
  return presets;
}
