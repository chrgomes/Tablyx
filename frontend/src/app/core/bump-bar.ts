import { Injectable, computed, signal } from '@angular/core';

/** Kitchen display actions a bump bar (or any keyboard / keypad) can trigger. */
export type BumpAction =
  | 'next' | 'prev' | 'itemDown' | 'itemUp' | 'bump' | 'toggleItem' | 'start' | 'recall' | 'rush' | 'reprint'
  | 'pageDown' | 'pageUp' | 'switchView' | 'switchPane' | 'help';

export interface BumpActionInfo { action: BumpAction; label: string; expo: string; takeout?: string; }

/** In display order for the settings and help screens. `expo` says what the key does on the Expo view, `takeout` on the
 *  Takeout view where it differs from Expo. */
export const BUMP_ACTIONS: BumpActionInfo[] = [
  { action: 'bump', label: 'Bump the selected ticket (Done)', expo: 'Hand over the selected order (Picked up / Served)',
    takeout: 'Hand over the selected order (Picked up / To driver)' },
  { action: 'next', label: 'Next ticket', expo: 'Next order' },
  { action: 'prev', label: 'Previous ticket', expo: 'Previous order' },
  { action: 'itemDown', label: 'Next item on the ticket', expo: 'Next station on the order' },
  { action: 'itemUp', label: 'Previous item on the ticket', expo: 'Previous station on the order' },
  { action: 'toggleItem', label: 'Mark the selected item ready / not ready', expo: 'Mark the selected station done' },
  { action: 'start', label: 'Start cooking the selected ticket', expo: '—' },
  { action: 'recall', label: 'Recall the last bumped ticket', expo: 'Undo the last hand-off' },
  { action: 'rush', label: 'Rush / un-rush the selected ticket', expo: 'Rush / un-rush the selected order' },
  { action: 'reprint', label: 'Reprint the selected ticket', expo: '—' },
  { action: 'pageDown', label: 'Scroll down a page', expo: 'Scroll down a page' },
  { action: 'pageUp', label: 'Scroll up a page', expo: 'Scroll up a page' },
  { action: 'switchView', label: 'Switch between open and recall lists', expo: 'Switch between open and handed-over lists' },
  { action: 'switchPane', label: 'Split screen: move control to the next station', expo: '—',
    takeout: 'Split screen: move control to the next lane' },
  { action: 'help', label: 'Show the key help', expo: 'Show the key help' },
];

/** Starting layout: arrows and Enter on a normal keyboard, plus the numeric keypad that most
 *  10/20-key bump bars and cheap USB keypads send. Digits 1–9 always jump to the Nth ticket. */
export const DEFAULT_KEYS: Record<BumpAction, string[]> = {
  bump: ['Enter', 'NumpadEnter'],
  next: ['ArrowRight', 'Tab'],
  prev: ['ArrowLeft', 'Shift+Tab'],
  itemDown: ['ArrowDown'],
  itemUp: ['ArrowUp'],
  toggleItem: ['Space', 'NumpadDecimal'],
  start: ['KeyS', 'Numpad0'],
  recall: ['KeyR', 'NumpadSubtract'],
  rush: ['KeyU', 'NumpadMultiply'],
  reprint: ['KeyP', 'NumpadDivide'],
  pageDown: ['PageDown', 'NumpadAdd'],
  pageUp: ['PageUp'],
  switchView: ['KeyV'],
  switchPane: ['KeyX'],
  help: ['F1', 'Shift+Slash'],
};

const STORE = 'kds.keys.v1';
const MODIFIERS = new Set(['ShiftLeft', 'ShiftRight', 'ControlLeft', 'ControlRight', 'AltLeft', 'AltRight', 'MetaLeft', 'MetaRight']);

/** A stable name for a key press: physical key code plus modifiers ("Shift+Tab", "NumpadEnter").
 *  Physical codes do not change with the keyboard language, which matters for bump bars. */
export function keyId(e: KeyboardEvent): string | null {
  const code = e.code || e.key;
  if (!code || MODIFIERS.has(code) || e.key === 'Unidentified' && !e.code) return null;
  return `${e.ctrlKey ? 'Ctrl+' : ''}${e.altKey ? 'Alt+' : ''}${e.metaKey ? 'Meta+' : ''}${e.shiftKey ? 'Shift+' : ''}${code}`;
}

/** Short label for a key id: "Shift+Tab", "Enter (keypad)", "S", "5". */
export function keyLabel(id: string): string {
  const parts = id.split('+');
  const code = parts.pop()!;
  const name = code.startsWith('Key') ? code.slice(3)
    : code.startsWith('Digit') ? code.slice(5)
    : code.startsWith('Numpad') ? `${({ Enter: 'Enter', Add: '+', Subtract: '−', Multiply: '×', Divide: '÷', Decimal: '.' } as Record<string, string>)[code.slice(6)] ?? code.slice(6)} (keypad)`
    : ({ ArrowLeft: '←', ArrowRight: '→', ArrowUp: '↑', ArrowDown: '↓', Space: 'Space', Slash: '/' } as Record<string, string>)[code] ?? code;
  return [...parts, name].join('+');
}

/** Number 1–9 for digit keys (top row or keypad) without modifiers, else null. */
export function digitOf(id: string): number | null {
  const m = /^(?:Digit|Numpad)([1-9])$/.exec(id);
  return m ? Number(m[1]) : null;
}

type KeyMap = Record<BumpAction, string[]>;
/** This screen's own layout, and when it was made (an "apply to all" made later replaces it). */
interface OwnLayout { keys: KeyMap; savedAt: number; }
export interface SharedLayout { keys: Record<string, string[]> | null; updatedAt: string | null; updatedBy: string | null; }

/** Which key does what on this kitchen screen. Every screen at a location follows the shared layout
 *  (set with "Apply this layout to all kitchen screens" or in the back office), or the built-in default
 *  when there is none. A screen can be given its own layout, kept in its browser, until the next
 *  "apply to all". */
@Injectable({ providedIn: 'root' })
export class BumpBarKeys {
  private own = signal<OwnLayout | null>(this.read());
  readonly shared = signal<SharedLayout>({ keys: null, updatedAt: null, updatedBy: null });
  /** Server clock minus this screen's clock (ms), so own-layout times compare with the server's. */
  clockSkew = 0;
  /** Where the layout in use comes from. */
  readonly source = computed<'own' | 'shared' | 'default'>(() => this.own() ? 'own' : this.shared().keys ? 'shared' : 'default');
  readonly keys = computed<KeyMap>(() => this.own()?.keys ?? normalize(this.shared().keys) ?? structuredClone(DEFAULT_KEYS));

  /** The location's layout, from the kitchen screen's config. A shared layout newer than this screen's
   *  own one replaces it: "apply to all" means all. */
  setShared(layout: SharedLayout) {
    this.shared.set(layout);
    const own = this.own();
    if (own && layout.updatedAt && new Date(layout.updatedAt).getTime() > own.savedAt) this.useShared();
  }

  actionFor(id: string): BumpAction | null {
    const map = this.keys();
    for (const a of Object.keys(map) as BumpAction[]) if (map[a].includes(id)) return a;
    return null;
  }

  /** Give `id` to `action` on this screen, taking it away from any other action. */
  assign(action: BumpAction, id: string) {
    const next = structuredClone(this.keys());
    for (const a of Object.keys(next) as BumpAction[]) next[a] = next[a].filter((k) => k !== id);
    next[action] = [...next[action], id];
    this.saveOwn(next);
  }
  remove(action: BumpAction, id: string) {
    const next = structuredClone(this.keys());
    next[action] = next[action].filter((k) => k !== id);
    this.saveOwn(next);
  }
  /** This screen only: the built-in default. */
  reset() { this.saveOwn(structuredClone(DEFAULT_KEYS)); }
  /** Drop this screen's own layout and follow the shared one (or the default). */
  useShared() { this.own.set(null); localStorage.removeItem(STORE); }

  private saveOwn(keys: KeyMap) {
    const own = { keys, savedAt: Date.now() + this.clockSkew };
    this.own.set(own);
    localStorage.setItem(STORE, JSON.stringify(own));
  }
  private read(): OwnLayout | null {
    try {
      const saved = JSON.parse(localStorage.getItem(STORE) ?? 'null') as { keys?: unknown; savedAt?: unknown } | null;
      if (!saved || typeof saved !== 'object') return null;
      // older format: the map itself, with no date
      const keys = normalize((saved.keys ?? saved) as Record<string, unknown>);
      return keys ? { keys, savedAt: typeof saved.savedAt === 'number' ? saved.savedAt : 0 } : null;
    } catch { return null; }
  }
}

/** A complete layout from stored data: unknown actions dropped, missing ones from the default. */
function normalize(data: Record<string, unknown> | null | undefined): KeyMap | null {
  if (!data || typeof data !== 'object') return null;
  const base = structuredClone(DEFAULT_KEYS);
  const missing: BumpAction[] = [];
  for (const a of Object.keys(base) as BumpAction[]) {
    const v = data[a];
    if (Array.isArray(v)) base[a] = v.filter((k): k is string => typeof k === 'string');
    else missing.push(a);
  }
  // an action added after the layout was saved gets its default keys, unless they are already in use
  const used = new Set(Object.entries(base).filter(([a]) => !missing.includes(a as BumpAction)).flatMap(([, ks]) => ks));
  for (const a of missing) base[a] = base[a].filter((k) => !used.has(k));
  return base;
}
