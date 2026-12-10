import { homedir } from 'node:os';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const bundledNodeModules = path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules');
function newestPnpmPlaywrightPath() {
  try {
    const pnpmDir = path.join(bundledNodeModules, '.pnpm');
    const directoryName = fs.readdirSync(pnpmDir)
      .filter((name) => /^playwright@\d/i.test(name))
      .sort((a, b) => b.localeCompare(a, undefined, { numeric: true }))
      .at(0);
    return directoryName ? path.join(pnpmDir, directoryName, 'node_modules', 'playwright') : '';
  } catch {
    return '';
  }
}
const playwrightCandidates = [
  process.env.PLAYWRIGHT_PACKAGE,
  newestPnpmPlaywrightPath(),
  path.join(bundledNodeModules, 'playwright'),
  path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules', '.pnpm', 'playwright@1.60.0', 'node_modules', 'playwright'),
  'playwright',
].filter(Boolean);

function loadPlaywright() {
  const errors = [];
  for (const candidate of playwrightCandidates) {
    try {
      return require(candidate);
    } catch (error) {
      errors.push(`${candidate}: ${error.message}`);
    }
  }
  throw new Error(`Cannot load Playwright. Tried: ${errors.join(' | ')}`);
}

const { chromium } = loadPlaywright();

const port = Number(process.env.DOUYIN_BRIDGE_PORT || 18765);
const chromePath = process.env.CHROME_EXECUTABLE_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const profileDir = process.env.DOUYIN_BRIDGE_PROFILE || path.resolve('tmp', 'douyin-auth-profile');
const defaultKeyword = process.env.DOUYIN_BRIDGE_KEYWORD || '';
const workspaceScope = String(process.env.DOUYIN_BRIDGE_WORKSPACE_SCOPE || '').trim();
const bridgeToken = String(process.env.DOUYIN_BRIDGE_INSTANCE_TOKEN || '').trim();
const desktopUserAgent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36';
const desktopLoginUrl = 'https://www.douyin.com/';

let context = null;
let page = null;
let starting = null;
let lastMessage = '未启动';
let lastUpdatedAt = '';
let lastQrDataUrl = '';
let lastQrMeta = {};
let lastVerificationDebug = null;
let browserVisible = false;
let riskSmsAutoRequestKey = '';
let riskSmsAutoRequestAt = 0;

const riskSmsRequestTexts = [
  '接收短信验证码',
  '接收手机验证码',
  '发送短信验证',
  '短信验证',
  '获取验证码',
  '发送验证码',
];

function json(res, status, payload) {
  const body = Buffer.from(JSON.stringify(payload), 'utf8');
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': String(body.length),
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

function now() {
  return new Date().toISOString();
}

async function readBody(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  if (!chunks.length) return {};
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    return {};
  }
}

async function isAuthenticated() {
  if (!context) return false;
  try {
    const cookies = await context.cookies('https://www.douyin.com');
    return cookies.some((cookie) => ['sessionid', 'sid_guard', 'sid_tt', 'sessionid_ss'].includes(cookie.name) && cookie.value);
  } catch {
    context = null;
    page = null;
    browserVisible = false;
    lastMessage = '后台浏览器已关闭';
    lastUpdatedAt = now();
    return false;
  }
}

async function cookieHeader() {
  if (!context) return '';
  try {
    const cookies = await context.cookies('https://www.douyin.com');
    return cookies
      .filter((cookie) => cookie.name && cookie.value)
      .map((cookie) => `${cookie.name}=${cookie.value}`)
      .join('; ');
  } catch {
    context = null;
    page = null;
    browserVisible = false;
    lastMessage = '后台浏览器已关闭';
    lastUpdatedAt = now();
    return '';
  }
}

async function clickFirstVisibleText(texts) {
  if (!page) return;
  for (const text of texts) {
    try {
      const locator = page.getByText(text, { exact: false });
      const count = Math.min(await locator.count(), 8);
      for (let index = 0; index < count; index += 1) {
        const item = locator.nth(index);
        const visible = await item.isVisible().catch(() => false);
        if (!visible) continue;
        await item.click({ timeout: 1000 });
        await page.waitForTimeout(800);
        return true;
      }
    } catch {
      // Continue with the next candidate text.
    }
  }
  return false;
}

async function clickFirstVisibleControlText(texts) {
  if (!page) return false;
  for (const text of texts) {
    const locators = [
      page.getByRole('button', { name: text, exact: false }),
      page.locator('button, [role="button"], a, input[type="button"], input[type="submit"]').filter({ hasText: text }),
    ];
    for (const locator of locators) {
      try {
        const count = Math.min(await locator.count(), 8);
        for (let index = 0; index < count; index += 1) {
          const item = locator.nth(index);
          const visible = await item.isVisible().catch(() => false);
          const enabled = await item.isEnabled().catch(() => true);
          if (!visible || !enabled) continue;
          await item.click({ timeout: 1500 });
          await page.waitForTimeout(800);
          return true;
        }
      } catch {
        // Continue with the next locator or text.
      }
    }
  }
  return false;
}

function normalizeIdentifier(value) {
  return String(value || '').replace(/\s+/g, '').trim();
}

function identifierMatches(value, target) {
  const candidate = normalizeIdentifier(value);
  const expected = normalizeIdentifier(target);
  if (!candidate || !expected) return false;
  if (candidate === expected) return true;
  const candidateDigits = candidate.replace(/\D+/g, '');
  const expectedDigits = expected.replace(/\D+/g, '');
  return Boolean(candidateDigits && expectedDigits && candidateDigits === expectedDigits);
}

async function clickLoginEntrypoint() {
  if (!page) return;
  await clickFirstVisibleText(['登录', '立即登录']);
  await page.waitForTimeout(800);
  await switchToQrLogin();
}

async function switchToQrLogin() {
  if (!page) return false;
  await clickFirstVisibleText(['登录', '立即登录']);
  await page.waitForTimeout(500);
  return clickFirstVisibleText(['扫码登录', '二维码登录', '抖音扫码登录', '扫码', '二维码']);
}

async function startBrowser(keyword = defaultKeyword) {
  if (context && page) {
    lastMessage = '后台浏览器已启动';
    lastUpdatedAt = now();
    return;
  }
  if (starting) return starting;
  starting = (async () => {
    fs.mkdirSync(profileDir, { recursive: true });
    context = await chromium.launchPersistentContext(profileDir, {
      headless: false,
      executablePath: chromePath,
      viewport: { width: 1366, height: 900 },
      userAgent: desktopUserAgent,
      locale: 'zh-CN',
      args: [
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-blink-features=AutomationControlled',
      ],
    });
    page = context.pages()[0] || await context.newPage();
    riskSmsAutoRequestKey = '';
    riskSmsAutoRequestAt = 0;
    page.setDefaultTimeout(3000);
    await page.goto(desktopLoginUrl, {
      waitUntil: 'domcontentloaded',
      timeout: 20000,
    }).catch(() => {});
    await page.waitForTimeout(1500);
    browserVisible = true;
    if (!(await isAuthenticated())) {
      await clickLoginEntrypoint();
    }
    lastMessage = '等待扫码登录';
    lastUpdatedAt = now();
  })();
  try {
    await starting;
  } finally {
    starting = null;
  }
}

async function setBrowserVisibility(visible) {
  if (!context || !page) {
    if (visible) {
      await startBrowser();
      browserVisible = true;
      return true;
    }
    return false;
  }
  try {
    const session = await context.newCDPSession(page);
    const { windowId } = await session.send('Browser.getWindowForTarget').catch(() => ({ windowId: 0 }));
    if (!windowId) {
      if (visible) await page.bringToFront().catch(() => {});
      browserVisible = visible;
      return true;
    }
    if (visible) {
      await session.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'normal' } });
      await page.bringToFront().catch(() => {});
      browserVisible = true;
      lastMessage = '已显示电脑端抖音浏览器';
    } else {
      await session.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'minimized' } });
      browserVisible = false;
      lastMessage = '已隐藏电脑端抖音浏览器';
    }
    lastUpdatedAt = now();
    return true;
  } catch (error) {
    lastMessage = `切换浏览器显示状态失败：${error.message}`;
    lastUpdatedAt = now();
    return false;
  }
}

async function toggleBrowserVisibility() {
  if (!context || !page) {
    await startBrowser();
    await setBrowserVisibility(true);
    return;
  }
  await setBrowserVisibility(!browserVisible);
}

async function dataUrlFromPageResource(src) {
  if (!page || !src) return '';
  if (src.startsWith('data:image/')) return src;
  if (src.startsWith('blob:')) {
    return page.evaluate(async (blobUrl) => {
      const response = await fetch(blobUrl);
      const blob = await response.blob();
      return new Promise((resolve) => {
        const reader = new FileReader();
        reader.onloadend = () => resolve(String(reader.result || ''));
        reader.onerror = () => resolve('');
        reader.readAsDataURL(blob);
      });
    }, src).catch(() => '');
  }
  const absoluteUrl = new URL(src, page.url()).toString();
  const pageContextDataUrl = await page.evaluate(async (resourceUrl) => {
    try {
      const response = await fetch(resourceUrl, { credentials: 'include' });
      if (!response.ok) return '';
      const blob = await response.blob();
      return await new Promise((resolve) => {
        const reader = new FileReader();
        reader.onloadend = () => resolve(String(reader.result || ''));
        reader.onerror = () => resolve('');
        reader.readAsDataURL(blob);
      });
    } catch {
      return '';
    }
  }, absoluteUrl).catch(() => '');
  if (pageContextDataUrl) return pageContextDataUrl;
  const response = await fetch(absoluteUrl, {
    headers: {
      Referer: page.url(),
      'User-Agent': desktopUserAgent,
    },
  });
  if (!response.ok) return '';
  const contentType = response.headers.get('content-type') || 'image/png';
  const buffer = Buffer.from(await response.arrayBuffer());
  return `data:${contentType.split(';')[0]};base64,${buffer.toString('base64')}`;
}

async function imageLooksLikeQrDataUrl(dataUrl) {
  if (!page || !dataUrl || !dataUrl.startsWith('data:image/')) {
    return { ok: false, reason: 'not-image' };
  }
  return page.evaluate(async (imageDataUrl) => {
    function loadImage(src) {
      return new Promise((resolve) => {
        const image = new Image();
        image.onload = () => resolve(image);
        image.onerror = () => resolve(null);
        image.src = src;
      });
    }

    const image = await loadImage(imageDataUrl);
    if (!image || !image.naturalWidth || !image.naturalHeight) {
      return { ok: false, reason: 'decode-failed' };
    }
    const aspectRatio = Math.min(image.naturalWidth, image.naturalHeight) / Math.max(image.naturalWidth, image.naturalHeight);
    if (aspectRatio < 0.9) {
      return { ok: false, reason: 'not-square', aspectRatio };
    }

    const size = 96;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const context2d = canvas.getContext('2d', { willReadFrequently: true });
    if (!context2d) return { ok: false, reason: 'no-canvas' };
    context2d.fillStyle = '#fff';
    context2d.fillRect(0, 0, size, size);
    context2d.drawImage(image, 0, 0, size, size);
    const { data } = context2d.getImageData(0, 0, size, size);
    const luminance = [];
    let min = 255;
    let max = 0;
    for (let index = 0; index < data.length; index += 4) {
      const value = Math.round(data[index] * 0.299 + data[index + 1] * 0.587 + data[index + 2] * 0.114);
      luminance.push(value);
      if (value < min) min = value;
      if (value > max) max = value;
    }
    if (max - min < 70) {
      return { ok: false, reason: 'low-contrast', contrast: max - min };
    }
    const threshold = (min + max) / 2;
    const isDark = (x, y) => luminance[y * size + x] < threshold;
    let dark = 0;
    let transitions = 0;
    for (let y = 4; y < size - 4; y += 2) {
      let previous = isDark(4, y);
      for (let x = 6; x < size - 4; x += 2) {
        const current = isDark(x, y);
        if (current !== previous) transitions += 1;
        previous = current;
        if (current) dark += 1;
      }
    }
    for (let x = 4; x < size - 4; x += 2) {
      let previous = isDark(x, 4);
      for (let y = 6; y < size - 4; y += 2) {
        const current = isDark(x, y);
        if (current !== previous) transitions += 1;
        previous = current;
      }
    }
    const sampleCount = Math.ceil((size - 8) / 2) * Math.ceil((size - 8) / 2);
    const darkRatio = dark / sampleCount;
    if (darkRatio < 0.14 || darkRatio > 0.72) {
      return { ok: false, reason: 'dark-ratio', darkRatio };
    }
    if (transitions < 180) {
      return { ok: false, reason: 'low-transition', transitions };
    }
    function ringDarkRatio(cx, cy, inner, outer) {
      let hits = 0;
      let count = 0;
      for (let y = Math.max(0, Math.floor(cy - outer)); y <= Math.min(size - 1, Math.ceil(cy + outer)); y += 1) {
        for (let x = Math.max(0, Math.floor(cx - outer)); x <= Math.min(size - 1, Math.ceil(cx + outer)); x += 1) {
          const distance = Math.max(Math.abs(x - cx), Math.abs(y - cy));
          if (distance <= inner || distance > outer) continue;
          count += 1;
          if (isDark(x, y)) hits += 1;
        }
      }
      return count ? hits / count : 0;
    }
    function finderScoreAt(cx, cy, scale) {
      const center = ringDarkRatio(cx, cy, 0, scale * 0.2);
      const whiteRing = 1 - ringDarkRatio(cx, cy, scale * 0.2, scale * 0.43);
      const outerRing = ringDarkRatio(cx, cy, scale * 0.43, scale * 0.72);
      const quietEdge = 1 - ringDarkRatio(cx, cy, scale * 0.72, scale * 0.95);
      return center * 0.3 + whiteRing * 0.25 + outerRing * 0.35 + quietEdge * 0.1;
    }
    function maxFinderScore({ xMin, xMax, yMin, yMax }) {
      let best = 0;
      for (let cy = yMin; cy <= yMax; cy += 2) {
        for (let cx = xMin; cx <= xMax; cx += 2) {
          for (const scale of [16, 20, 24]) {
            best = Math.max(best, finderScoreAt(cx, cy, scale));
          }
        }
      }
      return best;
    }
    const finderScores = [
      maxFinderScore({ xMin: 9, xMax: 28, yMin: 9, yMax: 28 }),
      maxFinderScore({ xMin: 68, xMax: 87, yMin: 9, yMax: 28 }),
      maxFinderScore({ xMin: 9, xMax: 28, yMin: 68, yMax: 87 }),
    ];
    const finderHits = finderScores.filter((score) => score >= 0.58).length;
    if (finderHits < 2) {
      return {
        ok: false,
        reason: 'missing-finder-patterns',
        finderScores,
      };
    }
    return {
      ok: true,
      reason: '',
      aspectRatio,
      contrast: max - min,
      darkRatio,
      transitions,
      finderScores,
    };
  }, dataUrl).catch((error) => ({ ok: false, reason: error.message || 'visual-check-failed' }));
}

async function qrImagePayload() {
  if (!page) return { dataUrl: '', meta: {} };
  try {
    const candidates = await page.evaluate(() => {
      function visibleRect(node) {
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return {
          rect,
          visible: style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 40 && rect.height > 40,
          style,
        };
      }
      function elementPath(node) {
        const parts = [];
        let current = node;
        while (current && current.nodeType === Node.ELEMENT_NODE && parts.length < 5) {
          const tag = current.tagName.toLowerCase();
          const id = current.id ? `#${current.id}` : '';
          const classText = typeof current.className === 'string'
            ? current.className.trim().split(/\s+/).slice(0, 2).filter(Boolean).map((item) => `.${item}`).join('')
            : '';
          parts.unshift(`${tag}${id}${classText}`);
          current = current.parentElement;
        }
        return parts.join(' > ');
      }
      function nearbyText(node) {
        const parentText = node.closest('div, section, article, main, aside')?.innerText || '';
        return parentText.slice(0, 240);
      }
      function sourcePreview(src) {
        if (!src) return '';
        if (!src.startsWith('data:')) return src.slice(0, 360);
        return src.slice(0, 180);
      }
      function guidePenalty(src, text) {
        const probe = `${src || ''} ${text || ''}`.slice(0, 2000).toLowerCase();
        let score = 0;
        if (/data:image\/svg\+xml/i.test(probe)) score += 1;
        if (/gif|guide|guidance|tutorial|newbie|novice|animation|animate|示意|指引|教程|动图|新手/i.test(probe)) score += 3;
        return score;
      }
      const qrTextPattern = /扫码|二维码|抖音App扫码|打开抖音|scan|qr/i;
      const mediaNodes = Array.from(document.querySelectorAll('canvas, img, svg'));
      const candidates = mediaNodes
        .map((node) => {
          const { rect, visible } = visibleRect(node);
          const alt = node.getAttribute('alt') || '';
          const src = node.getAttribute('src') || '';
          const currentSrc = node.currentSrc || '';
          const text = nearbyText(node);
          const tagName = node.tagName.toLowerCase();
          const width = rect.width;
          const height = rect.height;
          const squareRatio = Math.min(width, height) / Math.max(width, height);
          const source = currentSrc || src;
          return {
            tagName,
            src: source,
            srcPreview: sourcePreview(source),
            sourceType: tagName === 'img' ? 'img-src' : tagName === 'canvas' ? 'canvas-data' : 'svg-inline',
            elementPath: elementPath(node),
            canvasDataUrl: tagName === 'canvas' ? (() => {
              try {
                return node.toDataURL('image/png');
              } catch {
                return '';
              }
            })() : '',
            svgText: tagName === 'svg' ? new XMLSerializer().serializeToString(node) : '',
            width,
            height,
            visible,
            squareScore: Math.abs(width - height),
            squareRatio,
            qrHint: /qr|二维码|code|scan|扫码/i.test(`${alt} ${src} ${currentSrc}`) || qrTextPattern.test(text),
            guidePenalty: guidePenalty(source, text),
          };
        });
      const backgroundNodes = Array.from(document.querySelectorAll('div, span, section'))
        .map((node) => {
          const { rect, visible, style } = visibleRect(node);
          const background = style.backgroundImage || '';
          const match = background.match(/url\(["']?([^"')]+)["']?\)/i);
          if (!match) return null;
          const text = nearbyText(node);
          const width = rect.width;
          const height = rect.height;
          const squareRatio = Math.min(width, height) / Math.max(width, height);
          return {
            tagName: node.tagName.toLowerCase(),
            src: match[1],
            srcPreview: sourcePreview(match[1]),
            sourceType: 'background-image',
            elementPath: elementPath(node),
            canvasDataUrl: '',
            svgText: '',
            width,
            height,
            visible,
            squareScore: Math.abs(width - height),
            squareRatio,
            qrHint: /qr|二维码|code|scan|扫码/i.test(match[1]) || qrTextPattern.test(text),
            guidePenalty: guidePenalty(match[1], text),
          };
        })
        .filter(Boolean);
      return [...candidates, ...backgroundNodes]
        .filter((item) => item.visible && item.squareRatio >= 0.88 && item.width >= 150 && item.height >= 150)
        .sort((a, b) => {
          const hintDelta = Number(b.qrHint) - Number(a.qrHint);
          if (hintDelta) return hintDelta;
          const guideDelta = (a.guidePenalty || 0) - (b.guidePenalty || 0);
          if (guideDelta) return guideDelta;
          const ratioDelta = b.squareRatio - a.squareRatio;
          if (Math.abs(ratioDelta) > 0.001) return ratioDelta;
          return (b.width * b.height) - (a.width * a.height);
        })
        .slice(0, 8);
    });
    if (!candidates.length) return { dataUrl: '', meta: {} };
    let rejected = null;
    for (const candidate of candidates) {
      const meta = {
        sourceType: candidate.sourceType || candidate.tagName || '',
        elementPath: candidate.elementPath || '',
        width: Math.round(candidate.width || 0),
        height: Math.round(candidate.height || 0),
      };
      let dataUrl = '';
      if (candidate.canvasDataUrl) {
        dataUrl = candidate.canvasDataUrl;
      } else if (candidate.svgText) {
        dataUrl = `data:image/svg+xml;base64,${Buffer.from(candidate.svgText, 'utf8').toString('base64')}`;
      } else if (candidate.src) {
        dataUrl = await dataUrlFromPageResource(candidate.src);
      }
      const visual = await imageLooksLikeQrDataUrl(dataUrl);
      if (visual.ok) return { dataUrl, meta: { ...meta, qrCheck: visual } };
      rejected = { ...meta, reason: visual.reason || 'unknown' };
    }
    if (rejected) {
      lastMessage = `未识别到真实二维码，已跳过疑似指引图或非二维码图片（${rejected.reason}）`;
      lastUpdatedAt = now();
    }
    return { dataUrl: '', meta: rejected || {} };
  } catch (error) {
    lastMessage = `二维码提取失败：${error.message}`;
    lastUpdatedAt = now();
    return { dataUrl: '', meta: {} };
  }
}

async function waitForQrImagePayload(timeoutMs = 1200) {
  const deadline = Date.now() + Math.max(0, timeoutMs);
  do {
    const payload = await qrImagePayload();
    if (payload.dataUrl) return payload;
    if (Date.now() < deadline && page) await page.waitForTimeout(600);
  } while (Date.now() < deadline);
  return { dataUrl: '', meta: {} };
}

async function loginPageState() {
  if (!page) return {};
  try {
    return await page.evaluate(() => {
      const text = document.body?.innerText || '';
      const inputItems = Array.from(document.querySelectorAll('input'))
        .map((node) => {
          const rect = node.getBoundingClientRect();
          const style = window.getComputedStyle(node);
          return {
            visible: style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 20 && rect.height > 12,
            text: [
              node.getAttribute('placeholder') || '',
              node.getAttribute('aria-label') || '',
              node.getAttribute('name') || '',
              node.getAttribute('type') || '',
              node.getAttribute('autocomplete') || '',
            ].join(' '),
          };
        });
      const inputText = inputItems.map((item) => item.text).join(' ');
      const probe = `${text} ${inputText}`;
      const needsIdentityVerification = /身份验证|安全验证|账号安全|帐号安全|保障账号安全|保障帐号安全|本人操作|风控|接收短信验证码|接收手机验证码|验证登录密码|发送短信验证/i.test(probe);
      const smsInputVisible = inputItems.some((item) => item.visible && /验证码|短信|校验码|code|captcha/i.test(item.text));
      return {
        needsPhone: /手机号|手机号码|请输入手机|mobile|phone/i.test(probe),
        needsSms: /验证码|短信|校验码|code|captcha/i.test(probe),
        hasQr: !needsIdentityVerification && /扫码|二维码|抖音App扫码|打开抖音/i.test(text),
        needsIdentityVerification,
        smsInputVisible,
        canReceiveSms: /接收短信验证码|接收手机验证码|发送短信验证|短信验证|获取验证码|发送验证码/i.test(text),
        canResendSms: /重新发送|再次发送|重发|重新获取|重新发送验证码|获取验证码|发送验证码/i.test(text),
        canVerifyPassword: /验证登录密码|登录密码|密码验证/i.test(text),
      };
    });
  } catch {
    return {};
  }
}

async function statusPayload(qrWaitMs = 1200) {
  if (!context || !page) {
    return {
      workspaceScope,
      running: false,
      authenticated: false,
      cookie: '',
      cookieLength: 0,
      qrDataUrl: '',
      qrSource: '',
      qrElement: '',
      loginState: {},
    browserVisible: false,
    url: '',
    message: lastMessage,
    updatedAt: lastUpdatedAt,
    verificationDebug: null,
    };
  }
  const rawAuthenticated = await isAuthenticated();
  const cookie = rawAuthenticated ? await cookieHeader() : '';
  let loginState = await loginPageState();
  const authenticated = rawAuthenticated && !loginState.needsIdentityVerification;
  if (authenticated) {
    lastMessage = '已扫码登录';
    lastUpdatedAt = now();
  }
  if (!authenticated) {
    if (loginState.needsIdentityVerification) {
      lastQrDataUrl = '';
      lastQrMeta = {};
      if (loginState.canReceiveSms && !loginState.smsInputVisible) {
        const autoKey = page.url().split('#')[0];
        const canAutoRequest = autoKey !== riskSmsAutoRequestKey || Date.now() - riskSmsAutoRequestAt > 45000;
        if (canAutoRequest) {
          riskSmsAutoRequestKey = autoKey;
          riskSmsAutoRequestAt = Date.now();
          const clicked = await clickFirstVisibleText(riskSmsRequestTexts);
          if (clicked) {
            lastMessage = '已自动点击接收短信验证码，请查看手机短信并在系统内输入验证码';
            lastUpdatedAt = now();
            await page.waitForTimeout(1200);
            loginState = await loginPageState();
          }
        }
      }
      lastMessage = loginState.smsInputVisible
        ? (lastMessage.includes('自动点击') ? lastMessage : '抖音要求二次身份验证：请输入短信验证码并点击验证')
        : '抖音要求二次身份验证：请点击接收短信验证码';
      lastUpdatedAt = now();
    } else {
      const qrPayload = await waitForQrImagePayload(qrWaitMs);
      lastQrDataUrl = qrPayload.dataUrl || '';
      lastQrMeta = qrPayload.meta || {};
      if (lastQrDataUrl) {
        lastMessage = '已从电脑端抖音页面提取二维码图片资源';
        lastUpdatedAt = now();
      }
    }
  } else {
    lastQrDataUrl = '';
    lastQrMeta = {};
  }
  return {
    workspaceScope,
    running: true,
    authenticated,
    cookie,
    cookieLength: cookie.length,
    qrDataUrl: lastQrDataUrl,
    qrSource: String(lastQrMeta.sourceType || ''),
    qrElement: String(lastQrMeta.elementPath || ''),
    loginState,
    browserVisible,
    url: page.url(),
    message: lastMessage,
    updatedAt: lastUpdatedAt,
    verificationDebug: lastVerificationDebug,
  };
}

async function fillFirstVisibleInput(pattern, value) {
  if (!page) return false;
  const inputs = page.locator('input');
  const count = await inputs.count().catch(() => 0);
  for (let index = 0; index < count; index += 1) {
    const input = inputs.nth(index);
    const visible = await input.isVisible().catch(() => false);
    if (!visible) continue;
    const meta = await input.evaluate((node) => [
      node.getAttribute('placeholder') || '',
      node.getAttribute('aria-label') || '',
      node.getAttribute('name') || '',
      node.getAttribute('type') || '',
      node.getAttribute('autocomplete') || '',
    ].join(' ')).catch(() => '');
    if (!pattern.test(meta)) continue;
    await input.click({ timeout: 1200 }).catch(() => {});
    if (await forceFillInput(input, value)) return true;
  }
  return false;
}

async function forceFillInput(locator, value) {
  const text = String(value || '');
  await locator.scrollIntoViewIfNeeded({ timeout: 1200 }).catch(() => {});
  await locator.click({ timeout: 1500 }).catch(() => {});
  await locator.focus({ timeout: 1200 }).catch(() => {});
  await locator.press('Control+A', { timeout: 800 }).catch(() => {});
  await locator.press('Backspace', { timeout: 800 }).catch(() => {});
  await locator.fill('', { timeout: 1200 }).catch(() => {});
  await locator.pressSequentially(text, { delay: 70 }).catch(async () => {
    await locator.fill(text, { timeout: 2000 });
  });
  if (await waitForInputValue(locator, text, 1800)) return true;

  // Last resort for custom controlled inputs. Do not treat this as successful
  // unless the visible input keeps the value after the page has processed events.
  await locator.evaluate((node, nextValue) => {
    const input = node;
    const prototype = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const valueSetter = Object.getOwnPropertyDescriptor(prototype, 'value')?.set;
    input.focus();
    if (valueSetter) valueSetter.call(input, nextValue);
    else input.value = nextValue;
    input.dispatchEvent(new InputEvent('input', {
      bubbles: true,
      cancelable: true,
      data: nextValue,
      inputType: 'insertText',
    }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }, text).catch(() => {});
  return waitForInputValue(locator, text, 2200);
}

async function waitForInputValue(locator, expected, timeoutMs = 1600) {
  const deadline = Date.now() + timeoutMs;
  let lastState = null;
  while (Date.now() <= deadline) {
    const state = await inputState(locator);
    lastState = state;
    const exact = await locator.evaluate((node, expectedValue) => String(node.value || '').trim() === expectedValue, expected).catch(() => false);
    if (state.visible && !state.disabled && exact) return true;
    await page.waitForTimeout(220);
  }
  lastVerificationDebug = {
    ...(lastVerificationDebug || {}),
    lastInputAttempt: {
      expectedLength: String(expected || '').length,
      retainedLength: lastState?.valueLength ?? 0,
      visible: Boolean(lastState?.visible),
      disabled: Boolean(lastState?.disabled),
      placeholder: String(lastState?.placeholder || ''),
      id: String(lastState?.id || ''),
      name: String(lastState?.name || ''),
      inputMode: String(lastState?.inputMode || ''),
      type: String(lastState?.type || ''),
    },
  };
  return false;
}

async function inputState(input) {
  return input.evaluate((node) => {
    const rect = node.getBoundingClientRect();
    const style = window.getComputedStyle(node);
    const centerX = rect.left + rect.width / 2;
    const centerY = rect.top + rect.height / 2;
    const topElement = rect.width > 0 && rect.height > 0 && centerX >= 0 && centerY >= 0
      ? document.elementFromPoint(centerX, centerY)
      : null;
    const containerText = node.closest('label, div, section, article, form')?.innerText || '';
    return {
      visible: style.visibility !== 'hidden'
        && style.display !== 'none'
        && Number(style.opacity || 1) > 0
        && rect.width > 8
        && rect.height > 8
        && rect.bottom > 0
        && rect.right > 0
        && rect.top < window.innerHeight
        && rect.left < window.innerWidth,
      disabled: Boolean(node.disabled || node.readOnly || node.getAttribute('aria-disabled') === 'true'),
      topMatches: Boolean(topElement && (topElement === node || node.contains(topElement) || topElement.contains(node))),
      valueLength: String(node.value || '').trim().length,
      placeholder: node.getAttribute('placeholder') || '',
      ariaLabel: node.getAttribute('aria-label') || '',
      id: node.id || '',
      name: node.getAttribute('name') || '',
      className: String(node.className || '').slice(0, 120),
      maxLength: Number(node.getAttribute('maxlength') || 0),
      inputMode: node.getAttribute('inputmode') || '',
      type: node.getAttribute('type') || '',
      text: [
        node.getAttribute('placeholder') || '',
        node.getAttribute('aria-label') || '',
        node.getAttribute('name') || '',
        node.getAttribute('type') || '',
        node.getAttribute('autocomplete') || '',
        node.getAttribute('inputmode') || '',
        node.getAttribute('maxlength') || '',
        containerText.slice(0, 180),
      ].join(' '),
    };
  }).catch(() => ({
    visible: false,
    disabled: true,
    topMatches: false,
    valueLength: 0,
    placeholder: '',
    ariaLabel: '',
    id: '',
    name: '',
    className: '',
    maxLength: 0,
    inputMode: '',
    type: '',
    text: '',
  }));
}

async function inputMetadata(input) {
  return input.evaluate((node) => {
    const rect = node.getBoundingClientRect();
    const style = window.getComputedStyle(node);
    const containerText = node.closest('label, div, section, article, form')?.innerText || '';
    return {
      visible: style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 8 && rect.height > 8,
      disabled: Boolean(node.disabled || node.getAttribute('aria-disabled') === 'true'),
      text: [
        node.getAttribute('placeholder') || '',
        node.getAttribute('aria-label') || '',
        node.getAttribute('name') || '',
        node.getAttribute('type') || '',
        node.getAttribute('autocomplete') || '',
        node.getAttribute('inputmode') || '',
        node.getAttribute('maxlength') || '',
        containerText.slice(0, 160),
      ].join(' '),
      maxLength: Number(node.getAttribute('maxlength') || 0),
      type: node.getAttribute('type') || '',
      inputMode: node.getAttribute('inputmode') || '',
    };
  }).catch(() => ({
    visible: false,
    disabled: true,
    text: '',
    maxLength: 0,
    type: '',
    inputMode: '',
  }));
}

function bridgeSearchRoots() {
  if (!page) return [];
  const roots = [page];
  for (const frame of page.frames()) {
    if (frame !== page.mainFrame()) roots.push(frame);
  }
  return roots;
}

function scoreSmsInput(meta, expectedLength) {
  if (!meta.visible || meta.disabled) return -1;
  if (!meta.topMatches) return -1;
  if (/hidden|checkbox|radio|submit|button/i.test(meta.type)) return -1;
  const isPhoneOnly = /手机号|手机号码|请输入手机|mobile|phone/i.test(meta.text)
    && !/验证码|短信|校验码|one-time-code|captcha|button-input/i.test(meta.text);
  if (isPhoneOnly) return -1;
  const codeTextScore = /验证码|短信|校验码|code|captcha/i.test(meta.text) ? 45 : 0;
  const douyinScore = /button-input|input-lrnhMm/i.test(`${meta.id} ${meta.name} ${meta.className} ${meta.text}`) ? 35 : 0;
  const riskPanelScore = /接收短信验证码|短信已发送|重新发送|无法验证通过|选择其他验证方式|身份验证/i.test(meta.text) ? 20 : 0;
  const inputTypeScore = /tel|numeric|number|one-time-code/i.test(`${meta.inputMode} ${meta.type} ${meta.text}`) ? 15 : 0;
  const lengthScore = meta.maxLength === expectedLength ? 12 : 0;
  const topScore = meta.topMatches ? 8 : 0;
  const total = codeTextScore + douyinScore + riskPanelScore + inputTypeScore + lengthScore + topScore;
  return total > 0 ? total : -1;
}

async function fillSmsCodeInputInRoot(root, value) {
  const directInputs = root.locator('input#button-input, input[name="button-input"], input.input-lrnhMm, input[type="tel"][maxlength="6"], input[placeholder*="验证码"]');
  const directCount = Math.min(await directInputs.count().catch(() => 0), 8);
  const directCandidates = [];
  for (let index = 0; index < directCount; index += 1) {
    const input = directInputs.nth(index);
    const meta = await inputState(input);
    const score = scoreSmsInput(meta, value.length);
    if (score < 0) continue;
    directCandidates.push({ input, score });
  }
  for (const candidate of directCandidates.sort((a, b) => b.score - a.score)) {
    if (await forceFillInput(candidate.input, value)) return true;
  }

  const inputs = root.locator('input, textarea');
  const count = await inputs.count().catch(() => 0);
  const candidates = [];
  for (let index = 0; index < count; index += 1) {
    const input = inputs.nth(index);
    const meta = await inputState(input);
    const score = scoreSmsInput(meta, value.length);
    if (score >= 0) candidates.push({ input, meta, score });
  }

  const segmented = candidates.filter((candidate) => candidate.meta.maxLength <= 1 || candidate.meta.maxLength === 0);
  if (segmented.length >= 4 && segmented.length <= 8) {
    for (let index = 0; index < Math.min(value.length, segmented.length); index += 1) {
      const input = segmented[index].input;
      await input.click({ timeout: 1200 }).catch(() => {});
      if (!(await forceFillInput(input, value[index]))) return false;
    }
    return true;
  }

  for (const candidate of candidates.sort((a, b) => b.score - a.score)) {
    if (await forceFillInput(candidate.input, value)) return true;
  }

  const textboxes = root.getByRole('textbox');
  const textboxCount = Math.min(await textboxes.count().catch(() => 0), 8);
  for (let index = 0; index < textboxCount; index += 1) {
    const textbox = textboxes.nth(index);
    const visible = await textbox.isVisible().catch(() => false);
    const enabled = await textbox.isEnabled().catch(() => true);
    if (!visible || !enabled) continue;
    const meta = await inputState(textbox);
    if (scoreSmsInput(meta, value.length) < 0) continue;
    if (await forceFillInput(textbox, value)) return true;
  }

  return false;
}

async function fillSmsCodeInput(code) {
  if (!page) return false;
  const value = String(code || '').trim();
  if (!value) return false;
  lastVerificationDebug = null;
  for (const root of bridgeSearchRoots()) {
    if (await fillSmsCodeInputInRoot(root, value)) return true;
  }
  return false;
}

async function verificationDebugSnapshot() {
  if (!page) return null;
  const frames = [];
  for (const root of bridgeSearchRoots()) {
    const frameSnapshot = await root.evaluate(() => {
      const visibleRect = (node) => {
        const rect = node.getBoundingClientRect();
        const style = window.getComputedStyle(node);
        return {
          visible: style.visibility !== 'hidden'
            && style.display !== 'none'
            && Number(style.opacity || 1) > 0
            && rect.width > 8
            && rect.height > 8
            && rect.bottom > 0
            && rect.right > 0
            && rect.top < window.innerHeight
            && rect.left < window.innerWidth,
          width: Math.round(rect.width),
          height: Math.round(rect.height),
          top: Math.round(rect.top),
          left: Math.round(rect.left),
        };
      };
      const inputs = Array.from(document.querySelectorAll('input, textarea'))
        .map((node) => {
          const rect = visibleRect(node);
          const text = [
            node.getAttribute('placeholder') || '',
            node.getAttribute('aria-label') || '',
            node.getAttribute('name') || '',
            node.getAttribute('type') || '',
            node.getAttribute('inputmode') || '',
            node.getAttribute('maxlength') || '',
            node.closest('label, div, section, article, form')?.innerText?.slice(0, 120) || '',
          ].join(' ');
          return {
            visible: rect.visible,
            topMatches: (() => {
              const nodeRect = node.getBoundingClientRect();
              const centerX = nodeRect.left + nodeRect.width / 2;
              const centerY = nodeRect.top + nodeRect.height / 2;
              const topElement = nodeRect.width > 0 && nodeRect.height > 0 && centerX >= 0 && centerY >= 0
                ? document.elementFromPoint(centerX, centerY)
                : null;
              return Boolean(topElement && (topElement === node || node.contains(topElement) || topElement.contains(node)));
            })(),
            rect,
            id: node.id || '',
            name: node.getAttribute('name') || '',
            type: node.getAttribute('type') || '',
            inputMode: node.getAttribute('inputmode') || '',
            placeholder: node.getAttribute('placeholder') || '',
            maxLength: node.getAttribute('maxlength') || '',
            valueLength: String(node.value || '').trim().length,
            disabled: Boolean(node.disabled || node.readOnly || node.getAttribute('aria-disabled') === 'true'),
            looksRelevant: /验证码|短信|校验码|button-input|captcha|code|tel|numeric/i.test(text),
          };
        })
        .filter((item) => item.visible && item.looksRelevant)
        .slice(0, 8);
      const verifyControls = Array.from(document.querySelectorAll('button, div[role="button"], div[class*="btn"], div[class*="button"]'))
        .map((node) => {
          const rect = visibleRect(node);
          const text = String(node.innerText || node.textContent || '').trim().slice(0, 24);
          const classText = String(node.className || '');
          return {
            visible: rect.visible,
            rect,
            text,
            disabled: Boolean(node.disabled || node.getAttribute('aria-disabled') === 'true' || /disabled/i.test(classText)),
            classHint: classText.slice(0, 120),
          };
        })
        .filter((item) => item.visible && /验证|提交|确认|重新发送|接收短信|获取验证码/i.test(item.text))
        .slice(0, 12);
      return {
        url: window.location.href,
        bodyHint: String(document.body?.innerText || '').replace(/\s+/g, ' ').slice(0, 220),
        inputs,
        verifyControls,
        activeElement: {
          tag: document.activeElement?.tagName || '',
          id: document.activeElement?.id || '',
          name: document.activeElement?.getAttribute?.('name') || '',
          placeholder: document.activeElement?.getAttribute?.('placeholder') || '',
        },
      };
    }).catch((error) => ({
      error: error.message || String(error),
    }));
    frames.push(frameSnapshot);
  }
  return {
    capturedAt: now(),
    frames,
    lastInputAttempt: lastVerificationDebug?.lastInputAttempt || null,
  };
}

async function pageScreenshotDataUrl() {
  if (!page) return '';
  const buffer = await page.screenshot({
    type: 'png',
    fullPage: false,
  }).catch(() => null);
  return buffer ? `data:image/png;base64,${buffer.toString('base64')}` : '';
}

async function verificationDebugPayload(extra = {}) {
  lastVerificationDebug = await verificationDebugSnapshot();
  return {
    ...(await statusPayload(300)),
    ...extra,
    verificationDebug: lastVerificationDebug,
    screenshotDataUrl: await pageScreenshotDataUrl(),
  };
}

async function clickDouyinRiskVerifyButtonInRoot(root) {
  const selectors = [
    'div[class*="uc_verification_component_btn"]:has-text("验证")',
    'div[class*="primary"][class*="large"]:has-text("验证")',
    'div[class*="content"][class*="primary"]:has-text("验证")',
  ];
  for (const selector of selectors) {
    const locator = root.locator(selector);
    const count = Math.min(await locator.count().catch(() => 0), 6);
    for (let index = 0; index < count; index += 1) {
      const item = locator.nth(index);
      const visible = await item.isVisible().catch(() => false);
      if (!visible) continue;
      let disabled = true;
      for (let attempt = 0; attempt < 8; attempt += 1) {
        disabled = await item.evaluate((node) => {
          const classText = String(node.className || '');
          const ariaDisabled = node.getAttribute('aria-disabled') === 'true';
          return ariaDisabled || /disabled/i.test(classText);
        }).catch(() => false);
        if (!disabled) break;
        await page.waitForTimeout(400);
      }
      if (disabled) continue;
      await item.click({ timeout: 1500 });
      await page.waitForTimeout(800);
      return true;
    }
  }
  return false;
}

async function clickDouyinRiskVerifyButton() {
  if (!page) return false;
  for (const root of bridgeSearchRoots()) {
    if (await clickDouyinRiskVerifyButtonInRoot(root)) return true;
  }
  return false;
}

async function switchToPhoneLogin() {
  if (!page) return false;
  await clickFirstVisibleText(['登录', '立即登录']);
  await page.waitForTimeout(500);
  await clickFirstVisibleText(['手机号登录', '短信登录', '验证码登录', '其他方式登录', '其他登录方式', '手机登录']);
  await page.waitForTimeout(600);
  const state = await loginPageState();
  return Boolean(state.needsPhone || state.needsSms);
}

async function submitPhone(phone) {
  if (!context || !page) await startBrowser();
  await page.bringToFront().catch(() => {});
  await switchToPhoneLogin();
  const filled = await fillFirstVisibleInput(/手机号|手机号码|请输入手机|mobile|phone|tel/i, phone);
  if (!filled) {
    throw new Error('未找到手机号输入框，请先在官方抖音窗口切换到手机号/验证码登录');
  }
  await clickFirstVisibleText(['获取验证码', '发送验证码', '获取短信验证码', '下一步', '继续']);
  lastMessage = '已把手机号转发到官方抖音页面，请按页面要求获取或输入验证码';
  lastUpdatedAt = now();
}

async function submitSms(code) {
  if (!context || !page) await startBrowser();
  await page.bringToFront().catch(() => {});
  const filled = await fillSmsCodeInput(code);
  lastVerificationDebug = await verificationDebugSnapshot();
  if (!filled) {
    lastMessage = '未能确认验证码已写入抖音输入框';
    lastUpdatedAt = now();
    throw new Error('未能确认验证码已写入抖音输入框；脚本只会在官方抖音页面的可见验证码输入框中真实输入，请确认窗口停留在“接收短信验证码”页面');
  }
  const submitted = await clickDouyinRiskVerifyButton() || await clickFirstVisibleControlText([
    '提交验证码',
    '确认验证',
    '立即验证',
    '完成验证',
    '验证并登录',
    '验证登录',
    '提交验证',
    '验证',
    '确认',
    '确定',
    '提交',
    '下一步',
    '继续',
    '完成',
    '登录',
  ]);
  if (!submitted) {
    lastVerificationDebug = await verificationDebugSnapshot();
    const retainedLength = Math.max(
      0,
      ...((lastVerificationDebug?.frames || []).flatMap((frame) => (frame.inputs || []).map((input) => input.valueLength || 0))),
    );
    lastMessage = retainedLength > 0
      ? '验证码已写入抖音输入框，但验证按钮仍未激活'
      : '抖音验证码输入框没有保留验证码，可能被页面前端拦截或回滚';
    lastUpdatedAt = now();
    throw new Error(retainedLength > 0
      ? '验证码已写入抖音输入框，但验证按钮仍未激活或未找到；请确认验证码是否仍有效'
      : '验证码没有留在抖音输入框中；可能被抖音前端拦截或回滚，请重试或保持官方窗口在验证码输入页');
  }
  lastMessage = '已把验证码转发到官方抖音页面，等待登录结果';
  lastUpdatedAt = now();
}

async function requestRiskSmsCode() {
  if (!context || !page) await startBrowser();
  await page.bringToFront().catch(() => {});
  const clicked = await clickFirstVisibleText(riskSmsRequestTexts);
  if (!clicked) {
    throw new Error('未找到“接收短信验证码”入口，请确认抖音官方窗口停留在身份验证页面');
  }
  lastMessage = '已点击接收短信验证码，请查看手机短信并在系统内输入验证码';
  lastUpdatedAt = now();
  await page.waitForTimeout(1200);
}

async function resendRiskSmsCode() {
  if (!context || !page) await startBrowser();
  await page.bringToFront().catch(() => {});
  const clicked = await clickFirstVisibleText([
    '重新发送',
    '重新发送验证码',
    '重新获取',
    '再次发送',
    '重发',
    '获取验证码',
    '发送验证码',
  ]);
  if (!clicked) {
    throw new Error('未找到重新发送验证码入口，请确认抖音官方窗口已进入短信验证码页面');
  }
  lastMessage = '已请求重新发送验证码';
  lastUpdatedAt = now();
  await page.waitForTimeout(1200);
}

async function searchDouyinUserNickname(talentId) {
  const talentText = normalizeIdentifier(talentId);
  if (talentText.length < 4) {
    return {
      status: 'skipped',
      nickname: '',
      sourceUrl: '',
      message: '达人ID少于4个字符，已跳过抖音搜索',
    };
  }
  if (!context || !page) await startBrowser(talentText);
  const authenticated = await isAuthenticated();
  if (!authenticated) {
    throw new Error('抖音浏览器尚未登录，请先完成登录桥接');
  }
  await page.bringToFront().catch(() => {});
  const searchUrl = `https://www.douyin.com/search/${encodeURIComponent(talentText)}?type=user`;
  await page.goto(searchUrl, { waitUntil: 'domcontentloaded', timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(1800);
  await clickFirstVisibleText(['用户']);
  await page.waitForTimeout(2200);
  const challengeText = await page.evaluate(() => String(document.body?.innerText || '')).catch(() => '');
  if (/请拖动|拖拽|安全验证|验证码|选择所有|点击所有|提交|反馈|在.*中能看到/i.test(challengeText)) {
    return {
      status: 'blocked',
      nickname: '',
      sourceUrl: page.url(),
      message: '抖音要求图形安全验证，请在官方浏览器完成验证后再继续同步',
    };
  }
  const result = await page.evaluate((targetId) => {
    const normalize = (value) => String(value || '').replace(/\s+/g, '').trim();
    const matches = (value) => {
      const candidate = normalize(value);
      const target = normalize(targetId);
      if (!candidate || !target) return false;
      if (candidate === target) return true;
      const candidateDigits = candidate.replace(/\D+/g, '');
      const targetDigits = target.replace(/\D+/g, '');
      return Boolean(candidateDigits && targetDigits && candidateDigits === targetDigits);
    };
    const clean = (value) => String(value || '')
      .replace(/\s+/g, ' ')
      .replace(/关注|粉丝|获赞|作品|直播中|企业号|抖音号|ID[:：]?/g, ' ')
      .trim()
      .slice(0, 80);
    const visibleRect = (node) => {
      const rect = node.getBoundingClientRect();
      const style = window.getComputedStyle(node);
      return style.visibility !== 'hidden'
        && style.display !== 'none'
        && Number(style.opacity || 1) > 0
        && rect.width > 20
        && rect.height > 12
        && rect.bottom > 0
        && rect.right > 0
        && rect.top < window.innerHeight
        && rect.left < window.innerWidth;
    };
    const likelyCards = Array.from(document.querySelectorAll('a[href*="/user/"], div, section, article'))
      .filter((node) => visibleRect(node))
      .map((node) => {
        const text = String(node.innerText || node.textContent || '').trim();
        const href = node.tagName === 'A'
          ? node.getAttribute('href') || ''
          : (node.querySelector('a[href*="/user/"]')?.getAttribute('href') || '');
        return { node, text, href };
      })
      .filter((item) => item.text && item.text.length <= 900)
      .filter((item) => matches(item.text) || matches(item.href));
    const uniqueCards = [];
    const seen = new Set();
    for (const item of likelyCards) {
      const key = `${item.href}|${item.text.slice(0, 120)}`;
      if (seen.has(key)) continue;
      seen.add(key);
      uniqueCards.push(item);
    }
    for (const item of uniqueCards) {
      const lines = item.text.split(/\n+/).map((line) => line.trim()).filter(Boolean);
      const nicknameLine = lines.find((line) => (
        !matches(line)
        && !/粉丝|获赞|作品|关注|抖音号|ID[:：]?|用户|视频|直播|综合|搜索/.test(line)
        && line.length >= 1
        && line.length <= 40
      ));
      const nickname = clean(nicknameLine || lines[0] || '');
      if (nickname && !matches(nickname)) {
        return {
          status: 'success',
          nickname,
          sourceUrl: location.href,
          message: '',
          matchedText: item.text.slice(0, 220),
        };
      }
    }
    return {
      status: 'failed',
      nickname: '',
      sourceUrl: location.href,
      message: '未在抖音用户搜索结果中找到与该达人ID精确匹配的用户卡片',
      matchedText: uniqueCards.map((item) => item.text.slice(0, 160)).slice(0, 3).join(' | '),
    };
  }, talentText).catch((error) => ({
    status: 'failed',
    nickname: '',
    sourceUrl: page.url(),
    message: `搜索页解析失败：${error.message || error}`,
    matchedText: '',
  }));
  lastMessage = result.nickname
    ? `已通过抖音用户搜索匹配 ${talentText}`
    : `抖音用户搜索未匹配 ${talentText}`;
  lastUpdatedAt = now();
  return result;
}

async function stopBrowser() {
  if (context) await context.close().catch(() => {});
  context = null;
  page = null;
  browserVisible = false;
  lastMessage = '已停止';
  lastUpdatedAt = now();
  lastVerificationDebug = null;
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url || '/', `http://127.0.0.1:${port}`);
    const requestScope = String(req.headers['x-abcd-workspace-scope'] || '').trim();
    const requestToken = String(req.headers['x-abcd-bridge-token'] || '').trim();
    if (!workspaceScope || !bridgeToken || requestScope !== workspaceScope || requestToken !== bridgeToken) {
      json(res, 403, { error: '抖音桥接凭据无效或已绑定其他工作区' });
      return;
    }
    if (req.method === 'POST' && url.pathname === '/start') {
      const body = await readBody(req);
      await startBrowser(String(body.keyword || defaultKeyword));
      json(res, 200, await statusPayload(9000));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/phone') {
      const body = await readBody(req);
      const phone = String(body.phone || '').trim();
      if (!phone) {
        json(res, 400, { ...(await statusPayload(600)), error: '请输入手机号' });
        return;
      }
      await submitPhone(phone);
      json(res, 200, await statusPayload(2500));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/sms') {
      const body = await readBody(req);
      const code = String(body.code || '').trim();
      if (!code) {
        json(res, 400, { ...(await statusPayload(600)), error: '请输入验证码' });
        return;
      }
      await submitSms(code);
      json(res, 200, await statusPayload(2500));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/debug-verification') {
      if (!context || !page) {
        json(res, 409, { ...(await statusPayload(300)), error: '桥接浏览器未启动' });
        return;
      }
      json(res, 200, await verificationDebugPayload());
      return;
    }
    if (req.method === 'POST' && url.pathname === '/debug-fill-sms') {
      if (!context || !page) {
        json(res, 409, { ...(await statusPayload(300)), error: '桥接浏览器未启动' });
        return;
      }
      const body = await readBody(req);
      const code = String(body.code || '').trim();
      if (!code) {
        json(res, 400, { ...(await statusPayload(300)), error: '请输入验证码' });
        return;
      }
      const filled = await fillSmsCodeInput(code);
      await page.waitForTimeout(1000);
      json(res, 200, await verificationDebugPayload({ debugFillRetained: filled }));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/search-user') {
      const body = await readBody(req);
      const talentId = String(body.talentId || '').trim();
      if (!talentId) {
        json(res, 400, { ...(await statusPayload(300)), error: '请输入达人ID' });
        return;
      }
      const result = await searchDouyinUserNickname(talentId);
      json(res, 200, { ...(await statusPayload(600)), searchResult: result });
      return;
    }
    if (req.method === 'POST' && url.pathname === '/risk-sms-start') {
      await requestRiskSmsCode();
      json(res, 200, await statusPayload(2500));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/risk-sms-resend') {
      await resendRiskSmsCode();
      json(res, 200, await statusPayload(2500));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/qr') {
      await switchToQrLogin();
      json(res, 200, await statusPayload(9000));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/toggle-browser') {
      await toggleBrowserVisibility();
      json(res, 200, await statusPayload(1200));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/status') {
      json(res, 200, await statusPayload());
      return;
    }
    if (req.method === 'POST' && url.pathname === '/stop') {
      await stopBrowser();
      json(res, 200, await statusPayload());
      return;
    }
    if (req.method === 'POST' && url.pathname === '/shutdown') {
      await stopBrowser();
      json(res, 200, await statusPayload());
      setTimeout(() => server.close(() => process.exit(0)), 25);
      return;
    }
    json(res, 404, { error: 'Not found' });
  } catch (error) {
    json(res, 500, {
      ...(await statusPayload(300).catch(() => ({}))),
      error: error.message || String(error),
    });
  }
});

server.listen(port, '127.0.0.1', () => {
  lastMessage = '桥接服务已启动';
  lastUpdatedAt = now();
  console.log(JSON.stringify({ port, profileDir, chromePath, workspaceScope }));
});
