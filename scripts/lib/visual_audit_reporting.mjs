import fs from 'node:fs/promises';
import path from 'node:path';

export function formatError(error) {
  if (error instanceof Error && error.message) return error.message;
  return String(error || 'Unknown error');
}

export async function captureFailureScreenshot(page, screenshot, projectRoot) {
  try {
    await page.screenshot({ path: screenshot, fullPage: false });
    return { screenshot: path.relative(projectRoot, screenshot) };
  } catch (error) {
    return { screenshot: null, screenshotError: formatError(error) };
  }
}

export async function closeVisualAuditResources(resources) {
  const issues = [];
  for (const [resource, target] of Object.entries(resources)) {
    try {
      await target?.close();
    } catch (error) {
      issues.push({ type: 'audit-cleanup-failure', resource, detail: formatError(error) });
    }
  }
  return issues;
}

export async function writeVisualAuditSummary(outputDir, baseUrl, fields, results) {
  const issueCount = results.reduce((sum, result) => sum + (result.issues?.length || 0), 0);
  const summary = {
    ok: issueCount === 0,
    baseUrl,
    checkedAt: new Date().toISOString(),
    ...fields,
    issueCount,
    results,
  };
  const json = JSON.stringify(summary, null, 2);
  await fs.writeFile(path.join(outputDir, 'summary.json'), json, 'utf8');
  console.log(json);
  process.exitCode = summary.ok ? 0 : 1;
}
