export function assert(condition, message) {
  if (!condition) throw new Error(message);
}

export function assertFiniteBudgets(budgets) {
  const invalid = Object.keys(budgets).filter((name) => !Number.isFinite(budgets[name]));
  assert(invalid.length === 0, `Budget limits must be finite numbers (${invalid.join(', ')}).`);
}

export function createPatternRequirement(findings) {
  return (source, pattern, rule, detail = rule) => {
    if (pattern.test(source)) return;
    if (findings) {
      findings.push({ rule, detail });
      return;
    }
    throw new Error(detail);
  };
}

export function createPatternForbidder(findings) {
  return (source, pattern, rule, detail = rule) => {
    if (!pattern.test(source)) return;
    findings.push({ rule, detail });
  };
}
