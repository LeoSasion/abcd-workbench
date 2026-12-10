// Playwright runs this factory in the current document and keeps the methods in a JSHandle.
function createPageColorTools() {
  function parseColor(value) {
    const raw = String(value || '').trim();
    const rgbMatch = raw.match(/rgba?\(([^)]+)\)/i);
    const srgbMatch = raw.match(/color\(srgb\s+([^)]+)\)/i);
    if (!rgbMatch && !srgbMatch) return null;
    const parts = rgbMatch
      ? rgbMatch[1].split(',').map((part) => part.trim())
      : srgbMatch[1].replace('/', ' ').split(/\s+/).filter(Boolean);
    const [r, g, b] = parts.slice(0, 3).map((part) => {
      const number = Number(part);
      return srgbMatch ? number * 255 : number;
    });
    const a = parts[3] === undefined ? 1 : Number(parts[3]);
    if (![r, g, b, a].every(Number.isFinite)) return null;
    return { r, g, b, a };
  }

  function luminance(color) {
    const channel = (value) => {
      const normalized = value / 255;
      return normalized <= 0.04045 ? normalized / 12.92 : ((normalized + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b);
  }

  function contrastRatio(foreground, background) {
    const foregroundLuminance = luminance(foreground);
    const backgroundLuminance = luminance(background);
    const lighter = Math.max(foregroundLuminance, backgroundLuminance);
    const darker = Math.min(foregroundLuminance, backgroundLuminance);
    return (lighter + 0.05) / (darker + 0.05);
  }

  const blend = (foreground, background) => ({
    r: foreground.r * foreground.a + background.r * (1 - foreground.a),
    g: foreground.g * foreground.a + background.g * (1 - foreground.a),
    b: foreground.b * foreground.a + background.b * (1 - foreground.a),
    a: 1,
  });

  const effectiveBackground = (element) => {
    let background = { r: 255, g: 255, b: 255, a: 1 };
    const chain = [];
    for (let current = element; current; current = current.parentElement) chain.unshift(current);
    for (const current of chain) {
      const color = parseColor(window.getComputedStyle(current).backgroundColor);
      if (color && color.a > 0) background = blend(color, background);
    }
    return background;
  };

  const paintedTextColor = (style) => style.webkitTextFillColor || style.color;

  function sampleStaticContrast(element, isVisible) {
    const primaryLabel = element.matches('.table-action-button.primary')
      ? element.querySelector(':scope > span:not(.semi-icon):not([aria-hidden="true"])')
      : null;
    const textElement = primaryLabel && isVisible(primaryLabel) ? primaryLabel : element;
    const style = window.getComputedStyle(textElement);
    const color = paintedTextColor(style);
    const foreground = parseColor(color);
    if (!foreground || foreground.a <= 0) return null;
    const fontSize = Number.parseFloat(style.fontSize || '0');
    if (!Number.isFinite(fontSize) || fontSize < 10) return null;
    const background = effectiveBackground(textElement);
    const ratio = contrastRatio(blend(foreground, background), background);
    const fontWeight = Number.parseFloat(style.fontWeight || '400');
    const threshold = fontSize >= 24 || (fontWeight >= 700 && fontSize >= 14 * 96 / 72) ? 3 : 4.5;
    return { color, background, ratio, threshold };
  }

  function sampleHoverContrast(textElement, controlElement) {
    const style = window.getComputedStyle(textElement);
    const fillColor = paintedTextColor(style);
    const color = fillColor === 'rgba(0, 0, 0, 0)' ? style.color : fillColor;
    const sampledBackground = effectiveBackground(controlElement);
    const background = { r: Math.round(sampledBackground.r), g: Math.round(sampledBackground.g), b: Math.round(sampledBackground.b) };
    const foreground = parseColor(color);
    return {
      color,
      background,
      backgroundLuminance: luminance(background),
      foregroundAlpha: foreground?.a ?? 0,
      ratio: foreground ? contrastRatio(foreground, background) : null,
    };
  }

  return { sampleStaticContrast, sampleHoverContrast };
}

export async function withPageColorTools(page, inspect) {
  const colors = await page.evaluateHandle(createPageColorTools);
  try {
    return await inspect(colors);
  } finally {
    await colors.dispose();
  }
}
