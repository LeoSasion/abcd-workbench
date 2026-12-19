// All UI scenarios, including preference round trips, target a disposable local service.
export function fixtureUrl(value = process.env.UI_AUDIT_URL || process.argv[2]) {
  const match = /^http:\/\/127\.0\.0\.1:([1-6]\d{4})\/?$/.exec(value || '');
  if (!match || Number(match[1]) > 65535) {
    throw Error('Set UI_AUDIT_URL to the verified synthetic server at http://127.0.0.1:<five digit port>');
  }
  return 'http://127.0.0.1:' + match[1] + '/';
}
