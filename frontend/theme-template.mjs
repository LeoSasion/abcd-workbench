import palettes from '../config/theme_palettes.json' with { type: 'json' };
import preferences from '../config/user_preferences_defaults.json' with { type: 'json' };

const fallback = palettes.find(({ themeKey }) => themeKey === preferences.themeKey);
if (!fallback) throw new Error('The default workspace theme must be a built-in palette.');

const { themeKey, mode, tokens } = fallback;
if (!['light', 'dark'].includes(mode) || ![tokens.bg, tokens.text].every((color) => /^#[0-9a-f]{6}$/i.test(color))) {
  throw new Error('The default workspace theme requires a color scheme and hex foreground and background colors.');
}
export const initialTheme = { themeKey, mode, tokens };
const replacements = {
  BACKGROUND: tokens.bg,
  TEXT: tokens.text,
  MODE: mode,
  JSON: JSON.stringify(initialTheme).replaceAll('<', '\\u003c'),
};

export function renderInitialTheme(html) {
  return html.replace(/__ABCD_THEME_(BACKGROUND|TEXT|MODE|JSON)__/g, (_, name) => replacements[name]);
}
