import { Capabilities, DeviceCategory } from './models';

export const APP_VERSION = '0.1.0';

/** Best-effort capability report for device registration. Browsers cannot accept card payments
 *  over NFC (Web NFC reads NDEF tags only), so payment capabilities are reported only by the
 *  native shell that embeds the Stripe Terminal SDK (Phase 2). */
export function detectCapabilities(): Capabilities {
  const ua = navigator.userAgent;
  const touch = navigator.maxTouchPoints > 1;
  let os: string | null = null, osVersion: string | null = null;
  let m: RegExpMatchArray | null;
  if ((m = ua.match(/iPhone OS (\d+[_\d]*)/))) { os = 'iOS'; osVersion = m[1].replace(/_/g, '.'); }
  else if ((m = ua.match(/iPad.*OS (\d+[_\d]*)/))) { os = 'iPadOS'; osVersion = m[1].replace(/_/g, '.'); }
  else if (/Macintosh/.test(ua) && touch) { os = 'iPadOS'; }
  else if ((m = ua.match(/Android (\d+(\.\d+)*)/))) { os = 'Android'; osVersion = m[1]; }
  else if ((m = ua.match(/Windows NT (\d+\.\d+)/))) { os = 'Windows'; osVersion = m[1]; }
  else if ((m = ua.match(/Mac OS X (\d+[_\d]*)/))) { os = 'macOS'; osVersion = m[1].replace(/_/g, '.'); }
  else if (/CrOS/.test(ua)) { os = 'ChromeOS'; }
  else if (/Linux/.test(ua)) { os = 'Linux'; }

  let browser: string | null = null, browserVersion: string | null = null;
  for (const [name, re] of [['Edge', /Edg\/([\d.]+)/], ['Chrome', /Chrome\/([\d.]+)/], ['Firefox', /Firefox\/([\d.]+)/],
    ['Safari', /Version\/([\d.]+).*Safari/]] as const) {
    if ((m = ua.match(re))) { browser = name; browserVersion = m[1]; break; }
  }

  const shortSide = Math.min(screen.width, screen.height);
  let category: DeviceCategory = 'unknown';
  if (os === 'iOS' || (os === 'Android' && shortSide < 600)) category = 'phone';
  else if (os === 'iPadOS' || os === 'Android' || (os === 'Windows' && touch)) category = 'tablet';
  else if (os === 'Windows' || os === 'macOS' || os === 'Linux' || os === 'ChromeOS') category = 'desktop';

  return {
    category, os_name: os, os_version: osVersion, browser_name: browser, browser_version: browserVersion,
    app_version: APP_VERSION, user_agent: ua.slice(0, 500), is_native_shell: false,
    nfc_available: false, payment_sdk_available: false, reader_compatible: false, printer_compatible: false,
  };
}
