import { Injectable, signal } from '@angular/core';

/** Kitchen display actions a bump bar (or any keyboard / keypad) can trigger. */
export type BumpAction =
  | 'next' | 'prev' | 'itemDown' | 'itemUp' | 'bump' | 'toggleItem' | 'start' | 'recall' | 'rush' | 'reprint'
  | 'pageDown' | 'pageUp' | 'switchView' | 'expo' | 'help';

export interface BumpActionInfo { action: BumpAction; label: string; expo: string; }

/** In display order for the settings and help screens. `expo` says what the key does on the Expo view. */
export const BUMP_ACTIONS: BumpActionInfo[] = [
  { action: 'bump', label: 'Bump the selected ticket (Done)', expo: 'Hand over the selected order (Picked up / Served)' },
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
  { action: 'expo', label: 'Switch between this station and Expo', expo: 'Switch back to the station view' },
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
  expo: ['KeyE'],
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

/** Which key does what on this screen. Saved in this browser, so each kitchen screen can match the
 *  bump bar plugged into it. */
@Injectable({ providedIn: 'root' })
export class BumpBarKeys {
  readonly keys = signal<Record<BumpAction, string[]>>(this.read());

  actionFor(id: string): BumpAction | null {
    const map = this.keys();
    for (const a of Object.keys(map) as BumpAction[]) if (map[a].includes(id)) return a;
    return null;
  }

  /** Give `id` to `action`, taking it away from any other action. */
  assign(action: BumpAction, id: string) {
    const next = { ...this.keys() };
    for (const a of Object.keys(next) as BumpAction[]) next[a] = next[a].filter((k) => k !== id);
    next[action] = [...next[action], id];
    this.save(next);
  }
  remove(action: BumpAction, id: string) { this.save({ ...this.keys(), [action]: this.keys()[action].filter((k) => k !== id) }); }
  reset() { this.save(structuredClone(DEFAULT_KEYS)); }

  private save(map: Record<BumpAction, string[]>) {
    this.keys.set(map);
    localStorage.setItem(STORE, JSON.stringify(map));
  }
  private read(): Record<BumpAction, string[]> {
    const base = structuredClone(DEFAULT_KEYS);
    try {
      const saved = JSON.parse(localStorage.getItem(STORE) ?? 'null') as Partial<Record<BumpAction, unknown>> | null;
      if (saved) {
        for (const a of Object.keys(base) as BumpAction[]) {
          const v = saved[a];
          if (Array.isArray(v)) base[a] = v.filter((k): k is string => typeof k === 'string');
        }
      }
    } catch { /* fall back to the defaults */ }
    return base;
  }
}
