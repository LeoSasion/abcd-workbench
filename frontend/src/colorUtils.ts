export type RgbColor = { r: number; g: number; b: number };

export function hexToRgb(hex: string): RgbColor | null {
  const match = hex.trim().match(/^#([0-9a-f]{6})$/i);
  if (!match) return null;
  const value = Number.parseInt(match[1], 16);
  return {
    r: (value >> 16) & 255,
    g: (value >> 8) & 255,
    b: value & 255,
  };
}

export function rgbToHex(color: RgbColor, options: { uppercase?: boolean } = {}): string {
  const clamp = (value: number) => Math.max(0, Math.min(255, Math.round(value)));
  const hex = `#${[clamp(color.r), clamp(color.g), clamp(color.b)]
    .map((value) => value.toString(16).padStart(2, '0'))
    .join('')}`;
  return options.uppercase ? hex.toUpperCase() : hex;
}

export function hexToRgba(hex: string, alpha: number): string {
  const normalized = hex.trim();
  if (!/^#[0-9a-f]{6}$/i.test(normalized)) return hex;
  const opacity = Math.max(0, Math.min(1, alpha));
  const alphaHex = Math.round(opacity * 255).toString(16).padStart(2, '0');
  return `${normalized}${alphaHex}`;
}
